"""真实模型联网冒烟（使用 .env 里配置的商用模型；当前为免费商用模型网关，不走官方付费 DeepSeek）。

验证：
  1) 文字对话：能按既定人设回答，输出非空；
  2) 真实视觉：现场生成两张纯色 PNG（红 / 蓝），让模型看图说颜色，必须分别答对；
  3) 事件记录、耗时。

用法：python3 tools/live_model_smoke.py
注意：会消耗网关额度（商用模型网关按用户说明为免费）；若 .env 指向官方按量计费 API，请先获得人类同意再运行。
"""
from __future__ import annotations

import base64
import os
import struct
import sys
import tempfile
import time
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from brain.config import Settings  # noqa: E402
from brain.server import BrainApp  # noqa: E402


def load_dotenv(path: str) -> None:
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.lstrip().startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k and k not in os.environ:
                os.environ[k] = v.strip()


def make_png(w: int, h: int, rgb) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main() -> int:
    load_dotenv(os.path.join(ROOT, ".env"))
    os.environ.setdefault("ROBOT_AUTOCONNECT", "0")
    settings = Settings.from_env()
    if settings.effective_llm_provider == "mock":
        print("当前是 mock 模式（未配置 LLM_API_KEY），跳过真实模型冒烟。")
        return 2
    with tempfile.TemporaryDirectory(prefix="agent_robot_live_") as td:
        settings.db_path = os.path.join(td, "memory.sqlite3")
        settings.robot_autoconnect = False
        app = BrainApp(settings)
        try:
            h = app.health()
            print("模型：%s / %s（mock=%s）  语音：%s / %s" % (
                h["llm"]["provider"], h["llm"]["model"], h["llm"]["mock"], h["speech"]["asr"], h["speech"]["tts"]))
            failures = []

            t0 = time.time()
            res = app.chat("用一句话说说：你是谁，现在处于什么阶段？")
            dt = time.time() - t0
            print("[文字] %.2fs → %s" % (dt, res["reply"]))
            if len(res["reply"].strip()) < 2 or res["mock"]:
                failures.append("文字回复为空或是 mock")

            for name, rgb, keyword in (("红", (220, 30, 40), "红"), ("蓝", (30, 70, 220), "蓝")):
                img_b64 = base64.b64encode(make_png(96, 96, rgb)).decode()
                t0 = time.time()
                r = app.chat("这张图主要是什么颜色？只回答颜色。", img_b64, "front")
                dt = time.time() - t0
                ok = keyword in (r["reply"] or "") or keyword in (r["description"] or "")
                print("[视觉·%s] %.2fs → description=%s | reply=%s | 判定=%s" % (
                    name, dt, r["description"], r["reply"], "通过" if ok else "未答对"))
                if not ok:
                    failures.append("视觉未识别出%s色：%r" % (name, r["reply"]))

            print("记忆事件：%s" % app.health()["memory"])
            if failures:
                print("LIVE_SMOKE_FAIL:", "; ".join(failures))
                return 1
            print("LIVE_SMOKE_OK")
            return 0
        except Exception as exc:
            print("LIVE_SMOKE_FAIL:", exc)
            return 1
        finally:
            app.close()


if __name__ == "__main__":
    sys.exit(main())
