"""本地假上游：模拟 DeepSeek 的 OpenAI 兼容 /chat/completions 与 /v1/tools/asr、/v1/tools/tts。

⚠ 它不是真实模型，不产生任何智能、不联网、不花钱；只用于在没有 API key 时离线验证
  “deepseek 分支”的请求线格式与网页端语音链路（录音→ASR→对话→TTS 播放）。

用法：
    python3 tools/fake_upstream.py --port 8770
然后把大脑指向它（示例环境变量）：
    LLM_PROVIDER=deepseek LLM_API_KEY=fake-key LLM_BASE_URL=http://127.0.0.1:8770 \
    LLM_MODEL=deepseek-flash ASR_PROVIDER=deepseek TTS_PROVIDER=deepseek ./scripts/run_brain.sh
"""
from __future__ import annotations

import argparse
import json
import math
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict


def make_tone_wav(duration_s: float = 0.45, freq: float = 440.0, rate: int = 16000) -> bytes:
    """生成一小段正弦提示音 WAV（16k/16bit/单声道），让浏览器 <audio> 能真正播完触发 ended。"""
    n = max(1, int(duration_s * rate))
    frames = bytearray()
    fade = max(1, int(0.03 * rate))
    for i in range(n):
        env = min(1.0, i / fade, (n - i) / fade)
        v = int(12000 * env * math.sin(2 * math.pi * freq * i / rate))
        frames += struct.pack("<h", v)
    header = (b"RIFF" + struct.pack("<I", 36 + len(frames)) + b"WAVEfmt "
              + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
              + b"data" + struct.pack("<I", len(frames)))
    return header + bytes(frames)


ASR_TEXT = "给我看看你左边有什么"


def build_reply(payload: Dict[str, Any]) -> str:
    msgs = payload.get("messages") or []
    last = msgs[-1].get("content") if msgs else ""
    if isinstance(last, list):
        return "（假上游视觉）我看到了测试画面：一张桌子上放着几样东西。"
    text = str(last or "")
    marker = "[当前画面描述]"
    if marker in text:
        desc = text.split(marker, 1)[1].strip()
        return "（假上游）根据画面：" + desc
    return "（假上游）收到：" + text.strip().replace("\n", " ")[:60]


class FakeDeepSeekServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8770, log=print):
        self.host = host
        self.port = int(port)
        self.log = log
        self.requests: list = []
        self._lock = threading.Lock()
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                pass

            def _reply(self, status: int, body: bytes, ctype: str = "application/json"):
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def _json(self, status: int, obj: Dict[str, Any]):
                self._reply(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length) if length else b""
                auth = self.headers.get("Authorization", "")
                with server._lock:
                    server.requests.append({"path": self.path, "ts": time.time()})
                if not auth.startswith("Bearer ") or len(auth) <= len("Bearer "):
                    self._json(401, {"error": {"message": "missing bearer token"}})
                    return
                try:
                    if self.path == "/chat/completions":
                        payload = json.loads(raw.decode("utf-8"))
                        reply = build_reply(payload)
                        if server.log:
                            server.log("[fake-upstream] chat/completions model=%s -> %s" % (payload.get("model"), reply[:40]))
                        self._json(200, {"choices": [{"message": {"role": "assistant", "content": reply}}]})
                    elif self.path == "/v1/tools/asr":
                        if b"RIFF" not in raw or b"WAVE" not in raw:
                            self._json(400, {"error": {"message": "audio is not WAV"}})
                            return
                        if server.log:
                            server.log("[fake-upstream] asr %d bytes -> %s" % (len(raw), ASR_TEXT))
                        self._json(200, {"request_id": "fake-asr", "text": ASR_TEXT, "duration_ms": 1200})
                    elif self.path == "/v1/tools/tts":
                        payload = json.loads(raw.decode("utf-8"))
                        text = str(payload.get("text", ""))
                        audio = make_tone_wav(duration_s=min(1.0, max(0.25, 0.05 * len(text))))
                        if server.log:
                            server.log("[fake-upstream] tts %d chars -> %d bytes wav" % (len(text), len(audio)))
                        self._reply(200, audio, "audio/wav")
                    else:
                        self._json(404, {"error": {"message": "not found: " + self.path}})
                except (ValueError, UnicodeDecodeError) as exc:
                    self._json(400, {"error": {"message": "bad request: %s" % exc}})

        self.httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.base_url = "http://%s:%d" % (self.host, self.port)
        self._thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def start(self) -> "FakeDeepSeekServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def count(self, path: str) -> int:
        with self._lock:
            return sum(1 for r in self.requests if r["path"] == path)


def main() -> None:
    parser = argparse.ArgumentParser(description="DeepSeek 本地假上游（离线验证用，非真实模型）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    srv = FakeDeepSeekServer(host=args.host, port=args.port, log=None if args.quiet else print).start()
    print("[fake-upstream] listening on %s （假上游，不是真实模型；Ctrl+C 退出）" % srv.base_url, flush=True)
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("\n[fake-upstream] shutting down")
    finally:
        srv.stop()


if __name__ == "__main__":
    main()
