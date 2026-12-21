"""电脑端大脑：HTTP 服务 + 编排（看 / 听 / 说 / 屏幕状态 / 运动指令 / 记忆事件）。

启动：
    python3 -m brain
环境变量见 brain/config.py（全部可选，默认 mock 模型 + 本地模拟底盘端口 3333）。
"""
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import socket
import ssl
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple

from . import __version__
from .config import Settings
from .llm import LLMError, LLMProvider, build_llm
from .memory import Memory
from .robot import RobotError, RobotLink
from .speech import SpeechError, build_speech

VISION_PROMPT = "用一两句话客观描述你此刻看到的画面：有什么物体、它们大致在什么位置。不要猜测画面里没有的东西。"
MAX_BODY_BYTES = 16 * 1024 * 1024
MAX_IMAGE_B64_CHARS = 10 * 1024 * 1024
MAX_TTS_CHARS = 500
MAX_CHAT_CHARS = 2000

PERSONA = """你是“变形金刚”项目的具身智能体，目前处于第一阶段（具身感官与移动）。
你的大脑运行在电脑上，通过一台旧安卓手机看、听、说、在屏幕上显示表情，通过 ESP32 控制轮式底盘。
你清楚自己当前真实的能力边界：只依据真实画面与遥测回答，不编造没看到的东西。
回答简短、口语化、中文，一般不超过三句话。如果用户消息里带有 [当前画面描述]，那是你此刻看到的画面；
如果没有任何画面信息却被问到看见了什么，就诚实说你现在还没看到画面。"""


def now_str() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def normalize_image_b64(image: Any) -> str:
    """接受纯 base64 或 data URL，校验后返回纯 base64。"""
    if not isinstance(image, str) or not image.strip():
        raise ValueError("image 必须是非空的 base64 字符串或 data URL")
    s = image.strip()
    if s.startswith("data:"):
        if "," not in s:
            raise ValueError("无效的 data URL（缺少逗号分隔）")
        s = s.split(",", 1)[1]
    s = "".join(s.split())
    if len(s) > MAX_IMAGE_B64_CHARS:
        raise ValueError("图片过大（base64 超过 %d 字符）" % MAX_IMAGE_B64_CHARS)
    try:
        raw = base64.b64decode(s, validate=True)
    except Exception:
        raise ValueError("图片 base64 解码失败")
    if len(raw) < 16:
        raise ValueError("图片数据过短，疑似无效")
    return s


def normalize_view(view: Any) -> str:
    v = str(view or "front").strip().lower()
    return v if v in ("front", "left", "right", "back") else "front"


class BrainApp:
    def __init__(self, settings: Settings, llm: Optional[LLMProvider] = None,
                 robot: Optional[RobotLink] = None, memory: Optional[Memory] = None,
                 speech: Optional[Tuple[Any, Any]] = None):
        self.settings = settings
        self.memory = memory if memory is not None else Memory(settings.db_path)
        self.llm = llm if llm is not None else build_llm(settings)
        if speech is not None:
            self.asr, self.tts = speech
        else:
            self.asr, self.tts = build_speech(settings)
        self.robot = robot if robot is not None else RobotLink(
            host=settings.robot_host, port=settings.robot_port, memory=self.memory,
            autoconnect=settings.robot_autoconnect, max_linear=settings.max_linear,
            max_turn=settings.max_turn, max_duration_ms=settings.max_duration_ms,
            keepalive_ms=settings.keepalive_ms, default_duration_ms=settings.default_duration_ms,
        )
        self._llm_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self.last_reply = ""
        self.last_description = ""
        self.last_view = ""

    def start(self) -> "BrainApp":
        self.robot.start()
        return self

    def close(self) -> None:
        try:
            self.robot.close()
        finally:
            self.memory.close()

    # ---------- 提示词 ----------
    def _system_prompt(self) -> str:
        st = self.robot.status()
        lines = [PERSONA, "", "【身体状态】", "形态：只有脑子 + 第一批软件感官（硬件尚未连接时以下为最近遥测或未知）。"]
        if st.get("connected"):
            t = st.get("telemetry", {})
            parts = ["底盘在线"]
            if t.get("distance_cm") is not None:
                parts.append("前方距离约 %s cm" % t.get("distance_cm"))
            if t.get("battery") is not None:
                parts.append("电量约 %s%%" % t.get("battery"))
            parts.append("当前%s" % ("正在移动" if t.get("moving") else "静止"))
            lines.append("；".join(parts) + "。")
        else:
            lines.append("底盘当前离线。")
        return "\n".join(lines)

    # ---------- 看 ----------
    def _describe(self, image_b64: str, view: str, prompt: str = "") -> str:
        with self._llm_lock:
            desc = self.llm.describe(image_b64, prompt or VISION_PROMPT, view)
        self.memory.add_event("vision", desc, {"view": view, "provider": self.llm.name, "mock": self.llm.is_mock})
        with self._state_lock:
            self.last_description = desc
            self.last_view = view
        return desc

    def describe(self, image: Any, view: Any = "front", question: Any = "") -> Dict[str, Any]:
        image_b64 = normalize_image_b64(image)
        v = normalize_view(view)
        prompt = VISION_PROMPT
        if isinstance(question, str) and question.strip():
            prompt = prompt + " 另外请留意：" + question.strip()[:200]
        try:
            desc = self._describe(image_b64, v, prompt)
        except LLMError as exc:
            self.memory.add_event("llm_error", str(exc), {"where": "vision"})
            raise
        return {"ok": True, "description": desc, "view": v, "expression": "curious",
                "provider": self.llm.name, "mock": self.llm.is_mock}

    # ---------- 听 + 想 + 说 ----------
    def chat(self, text: Any = "", image: Any = "", view: Any = "front") -> Dict[str, Any]:
        text_s = text.strip() if isinstance(text, str) else ""
        if len(text_s) > MAX_CHAT_CHARS:
            raise ValueError("文本过长（上限 %d 字符）" % MAX_CHAT_CHARS)
        image_s = ""
        if isinstance(image, str) and image.strip():
            image_s = normalize_image_b64(image)
        if not text_s and not image_s:
            raise ValueError("text 和 image 至少提供一个")
        v = normalize_view(view)
        self.memory.add_event("heard", text_s or "（带着画面提问）", {"view": v} if image_s else {})
        try:
            description = self._describe(image_s, v) if image_s else ""
            user_text = text_s or "看看你看到了什么？"
            if description:
                user_text = user_text + "\n\n[当前画面描述] " + description
            messages = [
                {"role": "system", "content": self._system_prompt()},
                {"role": "user", "content": user_text},
            ]
            with self._llm_lock:
                reply = self.llm.chat(messages)
        except LLMError as exc:
            self.memory.add_event("llm_error", str(exc), {"where": "chat"})
            raise
        self.memory.add_event("said", reply, {"provider": self.llm.name, "mock": self.llm.is_mock})
        with self._state_lock:
            self.last_reply = reply
        return {"ok": True, "reply": reply, "description": description, "view": v,
                "expression": "neutral", "provider": self.llm.name, "mock": self.llm.is_mock}

    # ---------- 动 ----------
    def move(self, linear: Any = 0, angular: Any = 0, duration_ms: Any = None) -> Dict[str, Any]:
        res = self.robot.move(linear, angular, duration_ms)
        self.memory.add_event("motion", str(res.get("command", "")), {
            "linear": res.get("linear"), "angular": res.get("angular"),
            "duration_ms": res.get("duration_ms"), "clamped": res.get("clamped"),
        })
        return res

    def stop(self) -> Dict[str, Any]:
        res = self.robot.stop()
        self.memory.add_event("motion_stop", "STOP", {"sent": res.get("sent")})
        return res

    # ---------- 语音（服务端，可选） ----------
    def transcribe(self, audio_bytes: bytes) -> Dict[str, Any]:
        if self.asr is None:
            raise SpeechError("服务器端语音识别未启用（当前使用浏览器端语音识别）")
        if not audio_bytes:
            raise ValueError("缺少音频数据")
        if len(audio_bytes) > 8 * 1024 * 1024:
            raise ValueError("音频超过 8 MiB 上限")
        try:
            text = self.asr.transcribe(audio_bytes)
        except SpeechError as exc:
            self.memory.add_event("speech_error", str(exc), {"where": "asr"})
            raise
        self.memory.add_event("heard", text, {"source": "asr_deepseek"})
        return {"ok": True, "text": text}

    def synthesize(self, text: Any) -> Tuple[bytes, str]:
        if self.tts is None:
            raise SpeechError("服务器端语音合成未启用（当前使用浏览器端语音合成）")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text 不能为空")
        clean = text.strip()
        if len(clean) > MAX_TTS_CHARS:
            clean = clean[:MAX_TTS_CHARS]
        try:
            audio = self.tts.synthesize(clean, voice_id=self.settings.tts_voice)
        except SpeechError as exc:
            self.memory.add_event("speech_error", str(exc), {"where": "tts"})
            raise
        self.memory.add_event("tts_spoken", clean[:100], {"chars": len(clean)})
        return audio, "audio/wav"

    # ---------- 状态 ----------
    def health(self) -> Dict[str, Any]:
        s = self.settings
        return {
            "ok": True, "name": "agent_robot-brain", "version": __version__, "time": now_str(),
            "llm": {"provider": self.llm.name, "model": self.llm.model, "mock": self.llm.is_mock, "vision": True},
            "speech": {"asr": s.effective_asr_provider, "tts": s.effective_tts_provider, "voice": s.tts_voice},
            "robot": self.robot.status(),
            "memory": self.memory.stats(),
            "limits": {
                "max_linear": s.max_linear, "max_turn": s.max_turn,
                "max_duration_ms": s.max_duration_ms, "default_duration_ms": s.default_duration_ms,
            },
        }

    def state(self) -> Dict[str, Any]:
        with self._state_lock:
            return {
                "ok": True, "last_reply": self.last_reply, "last_description": self.last_description,
                "last_view": self.last_view, "robot": self.robot.status(),
                "memory": self.memory.stats(), "llm": {"provider": self.llm.name, "mock": self.llm.is_mock},
            }


class BrainHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    app: BrainApp  # 由 main()/测试注入
    ssl_context: Optional[ssl.SSLContext] = None
    _plain_http_lock = threading.Lock()
    _last_plain_http_warn: Optional[float] = None  # None=从未提示；不能用 0.0：某些环境 monotonic() 从 0 附近起步

    def _warn_plain_http(self, addr: str) -> None:
        """有人用 http:// 访问了 https 端口（旧标签页轮询、探活等）：限频提示，不再逐条刷屏。"""
        now = time.monotonic()
        with BrainHTTPServer._plain_http_lock:
            last = BrainHTTPServer._last_plain_http_warn
            if last is not None and now - last < 30.0:
                return
            BrainHTTPServer._last_plain_http_warn = now
        print(
            "[https] 收到明文 HTTP 请求（来自 %s）：这是 https 端口，请改用 https:// 打开；"
            "常见原因是浏览器还开着旧的 http:// 标签页。同类提示 30 秒内不再重复。" % addr,
            file=sys.stderr, flush=True,
        )

    def finish_request(self, request, client_address):
        """HTTPS 时在每个连接自己的工作线程里做 TLS 握手。

        不在 accept 线程里 wrap 监听套接字：浏览器会做预连接/重连，某条连接握手缓慢或失败（如自签证书被拒）
        时不能阻塞其它请求（否则页面会一直卡在“连接中…”）。单条失败只丢这条连接。
        """
        ctx = self.ssl_context
        if ctx is not None:
            try:
                request = ctx.wrap_socket(request, server_side=True)
            except (ssl.SSLError, OSError) as exc:
                msg = str(exc)
                if "HTTP_REQUEST" in msg or "http request" in msg.lower():
                    # 明文 HTTP 打到 HTTPS 端口：属预期噪音，限频提醒一次即可
                    self._warn_plain_http(str(client_address[0]))
                else:
                    print("[https] TLS handshake failed from %s: %s" % (client_address[0], exc), file=sys.stderr, flush=True)
                try:
                    request.close()
                except OSError:
                    pass
                return
        super().finish_request(request, client_address)


class Handler(BaseHTTPRequestHandler):
    server_version = "AgentRobotBrain/" + __version__
    protocol_version = "HTTP/1.1"

    @property
    def app(self) -> BrainApp:
        return self.server.app  # type: ignore[attr-defined]

    # ---------- 响应辅助 ----------
    def _send_bytes(self, status: int, data: bytes, content_type: str, cache: str = "no-store") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _send_json(self, status: int, obj: Dict[str, Any]) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, data, "application/json; charset=utf-8")

    def _read_body(self, limit: int = MAX_BODY_BYTES) -> bytes:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except (TypeError, ValueError):
            raise ValueError("无效的 Content-Length")
        if length < 0 or length > limit:
            raise ValueError("请求体过大或长度非法")
        return self.rfile.read(length) if length else b""

    def _read_json(self) -> Dict[str, Any]:
        body = self._read_body()
        if not body:
            return {}
        try:
            data = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ValueError("请求体不是合法的 UTF-8 JSON")
        if not isinstance(data, dict):
            raise ValueError("JSON 顶层必须是对象")
        return data

    def log_message(self, fmt: str, *args: Any) -> None:
        path = getattr(self, "path", "")
        if path.startswith("/api/health") or path.startswith("/api/state"):
            return
        sys.stderr.write("[http] %s\n" % (fmt % args))

    # ---------- GET ----------
    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if path in ("/", "/index.html"):
                self._serve_static("index.html", cache="no-cache")
            elif path.startswith("/web/"):
                rel = urllib.parse.unquote(path[len("/web/"):])
                self._serve_static(rel, cache="no-cache")
            elif path == "/api/health":
                self._send_json(200, self.app.health())
            elif path == "/api/state":
                self._send_json(200, self.app.state())
            elif path == "/api/events":
                try:
                    limit = int(query.get("limit", ["50"])[0])
                except ValueError:
                    limit = 50
                kind = query.get("kind", [""])[0]
                self._send_json(200, {"ok": True, "events": self.app.memory.recent_events(limit, kind)})
            elif path == "/api/facts":
                self._send_json(200, {"ok": True, "facts": self.app.memory.facts()})
            else:
                self._send_json(404, {"ok": False, "error": "未找到：%s" % path})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            self._internal_error(exc)

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _serve_static(self, rel_path: str, cache: str = "no-store") -> None:
        web_dir = os.path.realpath(self.app.settings.web_dir)
        full = os.path.realpath(os.path.join(web_dir, rel_path))
        if not (full == web_dir or full.startswith(web_dir + os.sep)):
            self._send_json(403, {"ok": False, "error": "禁止访问"})
            return
        if not os.path.isfile(full):
            self._send_json(404, {"ok": False, "error": "文件不存在"})
            return
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as fh:
            data = fh.read()
        self._send_bytes(200, data, ctype, cache=cache)

    # ---------- POST ----------
    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            app = self.app
            if path == "/api/chat":
                data = self._read_json()
                res = app.chat(data.get("text", ""), data.get("image", ""), data.get("view", "front"))
                self._send_json(200, res)
            elif path == "/api/vision/describe":
                data = self._read_json()
                res = app.describe(data.get("image", ""), data.get("view", "front"), data.get("question", ""))
                self._send_json(200, res)
            elif path == "/api/robot/move":
                data = self._read_json()
                res = app.move(data.get("linear", 0), data.get("angular", 0), data.get("duration_ms"))
                self._send_json(200, res)
            elif path == "/api/robot/stop":
                try:
                    self._read_body()
                except ValueError:
                    pass
                res = app.stop()
                self._send_json(200, res)
            elif path == "/api/asr":
                ctype = (self.headers.get("Content-Type") or "").lower()
                if ctype.startswith("application/json"):
                    data = self._read_json()
                    try:
                        audio = base64.b64decode(str(data.get("audio_base64", "")), validate=True)
                    except Exception:
                        raise ValueError("audio_base64 解码失败")
                else:
                    audio = self._read_body(limit=9 * 1024 * 1024)
                res = app.transcribe(audio)
                self._send_json(200, res)
            elif path == "/api/tts":
                data = self._read_json()
                audio, ctype = app.synthesize(data.get("text", ""))
                self._send_bytes(200, audio, ctype)
            else:
                self._send_json(404, {"ok": False, "error": "未找到：%s" % path})
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error": str(exc), "kind": "bad_request"})
        except RobotError as exc:
            self._send_json(503, {"ok": False, "error": str(exc), "kind": "robot_unavailable"})
        except LLMError as exc:
            sys.stderr.write("[brain] LLM 调用失败：%s\n" % exc)
            self._send_json(502, {"ok": False, "error": str(exc), "kind": "llm_error"})
        except SpeechError as exc:
            sys.stderr.write("[brain] 语音接口失败：%s\n" % exc)
            self._send_json(502, {"ok": False, "error": str(exc), "kind": "speech_error"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            self._internal_error(exc)

    def _internal_error(self, exc: Exception) -> None:
        sys.stderr.write("[brain] 内部错误：%s\n" % exc)
        traceback.print_exc()
        try:
            self._send_json(500, {"ok": False, "error": "服务器内部错误：%s" % exc, "kind": "internal"})
        except Exception:
            pass


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def create_server(settings: Settings, app: Optional[BrainApp] = None) -> BrainHTTPServer:
    app = app if app is not None else BrainApp(settings).start()
    httpd = BrainHTTPServer((settings.brain_host, settings.brain_port), Handler)
    httpd.app = app
    return httpd


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="变形金刚 · 第一阶段大脑（电脑端）")
    parser.add_argument("--port", type=int, default=None, help="覆盖 BRAIN_PORT")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    if args.port is not None:
        settings.brain_port = args.port
    try:
        app = BrainApp(settings)
        app.start()
    except Exception as exc:
        print("[brain] 启动失败：%s" % exc)
        sys.exit(1)
    httpd = BrainHTTPServer((settings.brain_host, settings.brain_port), Handler)
    httpd.app = app

    scheme = "http"
    if settings.tls_cert and settings.tls_key:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(certfile=settings.tls_cert, keyfile=settings.tls_key)
        httpd.ssl_context = ctx
        scheme = "https"

    ip = lan_ip()
    llm = app.llm
    print("=" * 62)
    print(" 变形金刚 · 第一阶段大脑  v%s" % __version__)
    print(" 模型：%s / %s%s" % (llm.name, llm.model, "（模拟模式，未接入真实模型）" if llm.is_mock else ""))
    print(" 语音：ASR=%s  TTS=%s" % (settings.effective_asr_provider, settings.effective_tts_provider))
    print(" 底盘：%s:%s（自动重连）" % (settings.robot_host, settings.robot_port))
    print(" 本机打开：%s://127.0.0.1:%d/" % (scheme, settings.brain_port))
    print(" 手机打开：%s://%s:%d/   （手机需与电脑同一 Wi-Fi；摄像头/麦克风需要 https 或 localhost）" % (scheme, ip, settings.brain_port))
    print(" 按 Ctrl+C 退出")
    print("=" * 62, flush=True)
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\n[brain] 正在关闭…")
    finally:
        httpd.server_close()
        app.close()


if __name__ == "__main__":
    main()
