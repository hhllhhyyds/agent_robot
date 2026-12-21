"""适配器层测试：用本地假上游验证 DeepSeek/OpenAI 兼容请求的线格式（不联网、不花钱、不需要真 key）。

验证的是“我们发出的请求长什么样、响应怎么解析、错误怎么冒泡”，不能代替真实 API key 的联调。
"""
from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from brain.config import Settings  # noqa: E402
from brain.llm import LLMError, OpenAICompatibleLLM  # noqa: E402
from brain.server import BrainApp  # noqa: E402
from brain.speech import DeepSeekSpeech, SpeechError  # noqa: E402

FAKE_JPEG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
FAKE_WAV = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x80\x3e\x00\x00\x00\x7d\x00\x00\x02\x00\x10\x00data\x00\x00\x00\x00"
FAKE_AUDIO_OUT = b"RIFF\x24\x00\x00\x00WAVEfmt fake-tts-audio"


class FakeUpstream:
    """一个最小的 OpenAI 兼容 + DeepSeek tools 假上游，记录收到的请求。"""

    def __init__(self):
        self.requests = []
        self.fail_next = None  # 设为 (status, body) 让下一次请求失败
        self.force_empty = False  # 设为 True 让 chat/completions 返回空正文（模拟推理耗尽 max_tokens）
        upstream = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _reply(self, status, body: bytes, ctype="application/json"):
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b""
                upstream.requests.append({"path": self.path, "headers": dict(self.headers), "raw": raw})
                if upstream.fail_next is not None:
                    status, body = upstream.fail_next
                    upstream.fail_next = None
                    self._reply(status, body)
                    return
                if self.headers.get("Authorization") != "Bearer test-key":
                    self._reply(401, json.dumps({"error": {"message": "bad key"}}).encode())
                    return
                if self.path == "/chat/completions":
                    data = json.loads(raw.decode("utf-8"))
                    last = data["messages"][-1]["content"]
                    if upstream.force_empty:
                        body = json.dumps({"choices": [{"finish_reason": "length", "message": {"role": "assistant", "content": ""}}],
                                           "usage": {"completion_tokens_details": {"reasoning_tokens": 2048}}}).encode("utf-8")
                        self._reply(200, body)
                        return
                    if isinstance(last, list):
                        reply = "假上游：我看到了图片 content=%d" % len(last)
                    else:
                        reply = "假上游收到：" + str(last)[:40]
                    body = json.dumps({"choices": [{"message": {"role": "assistant", "content": reply}}]}).encode("utf-8")
                    self._reply(200, body)
                elif self.path == "/v1/tools/asr":
                    if b"RIFF" not in raw or b"WAVE" not in raw:
                        self._reply(400, b'{"error":{"message":"not wav"}}')
                        return
                    self._reply(200, json.dumps({"request_id": "r1", "text": "看看左边有什么", "duration_ms": 1200}).encode("utf-8"))
                elif self.path == "/v1/tools/tts":
                    data = json.loads(raw.decode("utf-8"))
                    if not data.get("text"):
                        self._reply(400, b'{"error":{"message":"empty"}}')
                        return
                    self._reply(200, FAKE_AUDIO_OUT, ctype="audio/wav")
                else:
                    self._reply(404, b'{"error":{"message":"not found"}}')

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        self.base_url = "http://127.0.0.1:%d" % self.port
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class ProviderWireTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.up = FakeUpstream()

    @classmethod
    def tearDownClass(cls):
        cls.up.close()

    def setUp(self):
        self.up.requests.clear()
        self.up.fail_next = None
        self.up.force_empty = False

    def make_llm(self, **kw):
        kw.setdefault("api_key", "test-key")
        kw.setdefault("base_url", self.up.base_url)
        kw.setdefault("model", "deepseek-flash")
        return OpenAICompatibleLLM(**kw)

    def test_chat_request_shape(self):
        llm = self.make_llm()
        reply = llm.chat([{"role": "system", "content": "sys"}, {"role": "user", "content": "你好"}])
        self.assertIn("假上游收到：你好", reply)
        self.assertEqual(len(self.up.requests), 1)
        req = self.up.requests[0]
        self.assertEqual(req["path"], "/chat/completions")
        self.assertEqual(req["headers"].get("Authorization"), "Bearer test-key")
        payload = json.loads(req["raw"].decode("utf-8"))
        self.assertEqual(payload["model"], "deepseek-flash")
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["max_tokens"], 2048)
        self.assertEqual(payload["messages"][-1]["content"], "你好")

    def test_describe_sends_image_block(self):
        llm = self.make_llm(vision_model="vision-test-model")
        reply = llm.describe(FAKE_JPEG_B64, "描述画面", "left")
        self.assertIn("假上游：我看到了图片", reply)
        payload = json.loads(self.up.requests[0]["raw"].decode("utf-8"))
        self.assertEqual(payload["model"], "vision-test-model")
        content = payload["messages"][-1]["content"]
        self.assertIsInstance(content, list)
        self.assertEqual(content[0]["type"], "text")
        self.assertIn("描述画面", content[0]["text"])
        self.assertEqual(content[1]["type"], "image_url")
        self.assertEqual(content[1]["image_url"]["url"], "data:image/jpeg;base64," + FAKE_JPEG_B64)
        self.assertEqual(content[1]["image_url"]["detail"], "low")

    def test_http_error_becomes_llm_error(self):
        self.up.fail_next = (500, b'{"error":{"message":"upstream boom"}}')
        llm = self.make_llm()
        with self.assertRaises(LLMError) as ctx:
            llm.chat([{"role": "user", "content": "hi"}])
        self.assertIn("500", str(ctx.exception))
        self.assertIn("upstream boom", str(ctx.exception))

    def test_bad_key_becomes_llm_error(self):
        llm = self.make_llm(api_key="wrong-key")
        with self.assertRaises(LLMError) as ctx:
            llm.chat([{"role": "user", "content": "hi"}])
        self.assertIn("401", str(ctx.exception))

    def test_empty_content_raises_llm_error_with_hint(self):
        self.up.force_empty = True
        llm = self.make_llm(max_tokens=1024)
        with self.assertRaises(LLMError) as ctx:
            llm.chat([{"role": "user", "content": "hi"}])
        msg = str(ctx.exception)
        self.assertIn("LLM_MAX_TOKENS", msg)
        self.assertIn("length", msg)
        payload = json.loads(self.up.requests[0]["raw"].decode("utf-8"))
        self.assertEqual(payload["max_tokens"], 1024)

    def test_asr_multipart_shape(self):
        speech = DeepSeekSpeech("test-key", self.up.base_url)
        text = speech.transcribe(FAKE_WAV)
        self.assertEqual(text, "看看左边有什么")
        req = self.up.requests[0]
        self.assertEqual(req["path"], "/v1/tools/asr")
        self.assertTrue(req["headers"].get("Content-Type", "").startswith("multipart/form-data; boundary="))
        self.assertIn(b'name="file"; filename="speech.wav"', req["raw"])
        self.assertIn(FAKE_WAV, req["raw"])

    def test_tts_request_and_binary_response(self):
        speech = DeepSeekSpeech("test-key", self.up.base_url)
        audio = speech.synthesize("你好，我是变形金刚", voice_id="tide")
        self.assertEqual(audio, FAKE_AUDIO_OUT)
        req = self.up.requests[0]
        self.assertEqual(req["path"], "/v1/tools/tts")
        payload = json.loads(req["raw"].decode("utf-8"))
        self.assertEqual(payload, {"text": "你好，我是变形金刚", "voice_id": "tide", "format": "wav"})

    def test_tts_error_becomes_speech_error(self):
        self.up.fail_next = (503, b'{"error":{"message":"busy"}}')
        speech = DeepSeekSpeech("test-key", self.up.base_url)
        with self.assertRaises(SpeechError) as ctx:
            speech.synthesize("hi")
        self.assertIn("503", str(ctx.exception))

    def test_brain_app_with_deepseek_upstream(self):
        """整条链路用假上游走 deepseek 分支：健康检查、带图问答、ASR、TTS。"""
        with tempfile.TemporaryDirectory() as td:
            settings = Settings(
                db_path=os.path.join(td, "m.sqlite3"),
                llm_provider="deepseek", llm_api_key="test-key", llm_base_url=self.up.base_url,
                llm_model="deepseek-flash", asr_provider="deepseek", tts_provider="deepseek",
                tts_voice="stella", robot_autoconnect=False,
            )
            app = BrainApp(settings)
            try:
                h = app.health()
                self.assertFalse(h["llm"]["mock"])
                self.assertEqual(h["llm"]["provider"], "deepseek")
                self.assertEqual(h["speech"]["asr"], "deepseek")
                self.assertEqual(h["speech"]["tts"], "deepseek")

                res = app.chat("看看你左边有什么？", FAKE_JPEG_B64, "left")
                self.assertIn("假上游：我看到了图片", res["description"])
                self.assertIn("假上游收到", res["reply"])
                # 两次 chat/completions：先视觉描述，再带描述回答
                chat_calls = [r for r in self.up.requests if r["path"] == "/chat/completions"]
                self.assertEqual(len(chat_calls), 2)
                second = json.loads(chat_calls[1]["raw"].decode("utf-8"))
                self.assertIn("[当前画面描述]", second["messages"][-1]["content"])

                r = app.transcribe(FAKE_WAV)
                self.assertEqual(r["text"], "看看左边有什么")
                audio, ctype = app.synthesize("你好")
                self.assertEqual(audio, FAKE_AUDIO_OUT)
                self.assertEqual(ctype, "audio/wav")

                kinds = [e["kind"] for e in app.memory.recent_events(50)]
                for expected in ("vision", "heard", "said", "tts_spoken"):
                    self.assertIn(expected, kinds)
            finally:
                app.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
