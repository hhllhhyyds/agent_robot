"""服务端语音适配：DeepSeek ASR / TTS 工具 API（可选，按量计费）。默认语音走手机浏览器。"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid


class SpeechError(RuntimeError):
    pass


def _tools_url(base_url: str, tool: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    return base + "/v1/tools/" + tool


class DeepSeekSpeech:
    """封装 DeepSeek 的独立语音接口。

    ASR: POST {base}/v1/tools/asr  (multipart/form-data, file=16bit PCM WAV / Ogg Opus, <=8MiB, <=120s)
         响应 {"text": "...", "duration_ms": ...}
    TTS: POST {base}/v1/tools/tts  (JSON {"text","voice_id","format"}) -> audio/wav 字节流
    """

    def __init__(self, api_key: str, base_url: str = "https://api.deepseek.com", timeout_s: float = 60.0):
        if not api_key:
            raise SpeechError("缺少 API key，无法使用 DeepSeek 语音接口")
        self.api_key = api_key
        self.base_url = base_url
        self.timeout_s = timeout_s

    def transcribe(self, wav_bytes: bytes, filename: str = "speech.wav") -> str:
        boundary = "----agentrobot" + uuid.uuid4().hex
        head = (
            "--%s\r\n"
            'Content-Disposition: form-data; name="file"; filename="%s"\r\n'
            "Content-Type: audio/wav\r\n\r\n" % (boundary, filename)
        ).encode("utf-8")
        tail = ("\r\n--%s--\r\n" % boundary).encode("utf-8")
        body = head + wav_bytes + tail
        req = urllib.request.Request(
            _tools_url(self.base_url, "asr"), data=body, method="POST",
            headers={
                "Content-Type": "multipart/form-data; boundary=" + boundary,
                "Authorization": "Bearer " + self.api_key,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:400]
            raise SpeechError("语音识别接口返回 HTTP %s：%s" % (exc.code, detail))
        except Exception as exc:
            raise SpeechError("语音识别调用失败：%s" % exc)
        try:
            return str(json.loads(raw).get("text", "")).strip()
        except ValueError:
            raise SpeechError("语音识别返回了非 JSON：%s" % raw[:200])

    def synthesize(self, text: str, voice_id: str = "stella", fmt: str = "wav") -> bytes:
        payload = {"text": text, "voice_id": voice_id, "format": fmt}
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            _tools_url(self.base_url, "tts"), data=data, method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.api_key,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:400]
            raise SpeechError("语音合成接口返回 HTTP %s：%s" % (exc.code, detail))
        except Exception as exc:
            raise SpeechError("语音合成调用失败：%s" % exc)


def build_speech(settings):
    """返回 (asr: DeepSeekSpeech|None, tts: DeepSeekSpeech|None)。None 表示用浏览器端语音。"""
    asr = None
    tts = None
    if settings.effective_asr_provider == "deepseek" or settings.effective_tts_provider == "deepseek":
        speech = DeepSeekSpeech(settings.llm_api_key, settings.llm_base_url, settings.llm_timeout_s)
        if settings.effective_asr_provider == "deepseek":
            asr = speech
        if settings.effective_tts_provider == "deepseek":
            tts = speech
    return asr, tts
