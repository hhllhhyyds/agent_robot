"""终端版“环顾四周”演示：不打开浏览器也能验证 看→想→说→动→换视角→再看 的完整链路。

- 大脑：mock 模型（不花钱、不联网；视觉描述是按视角区分的固定文本，不是真的看懂图片）
- 底盘：本地模拟器 tools/sim_esp32.py（距离随前进递减、障碍/超时自动停）
- 目的：验证协议、编排、安全逻辑与“移动改变视角”的端到端流程；
        真实视觉/语音与真实运动，需要 API key 与 ESP32 真机，分别见 README。

用法：python3 tools/demo_tour.py
"""
from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from brain.config import Settings  # noqa: E402
from brain.server import BrainApp, create_server  # noqa: E402
from tools.sim_esp32 import SimEsp32  # noqa: E402

FAKE_JPEG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


def free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main() -> None:
    sim_port = free_port()
    with tempfile.TemporaryDirectory(prefix="agent_robot_demo_") as td:
        sim = SimEsp32(port=sim_port, log=None, start_distance_cm=100.0).start()
        settings = Settings(brain_host="127.0.0.1", brain_port=0,
                            db_path=os.path.join(td, "memory.sqlite3"),
                            llm_provider="mock", asr_provider="browser", tts_provider="browser",
                            robot_host="127.0.0.1", robot_port=sim_port, robot_autoconnect=True)
        app = BrainApp(settings).start()
        httpd = create_server(settings, app)
        base = "http://127.0.0.1:%d" % httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

        def post(path, obj):
            req = urllib.request.Request(base + path, data=json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                                         method="POST", headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))

        try:
            deadline = time.time() + 4.0
            while time.time() < deadline and not app.robot.connected:
                time.sleep(0.05)
            print("=" * 60)
            print(" 变形金刚 · 第一阶段终端演示（mock 模型 + 模拟底盘）")
            print(" 注意：画面描述是 mock 按视角给出的固定文本；运动发生在模拟器中。")
            print("=" * 60)

            def look_and_ask(question, view):
                res = post("/api/chat", {"text": question, "image": FAKE_JPEG_B64, "view": view})
                print("  🧑 你：%s" % question)
                print("  🤖 我：%s" % res["reply"])

            def turn(angular, ms, note):
                post("/api/robot/move", {"linear": 0, "angular": angular, "duration_ms": ms})
                time.sleep(ms / 1000.0 + 0.25)
                t = app.robot.status()["telemetry"]
                print("  🛞 %s（当前朝向遥测：angular=%.2f, moving=%s, 前方≈%.0fcm）" % (
                    note, t.get("angular", 0), t.get("moving"), t.get("distance_cm", -1)))

            look_and_ask("看看你正前方看到了什么？", "front")
            turn(0.25, 600, "左转 90°")
            look_and_ask("看看你左边看到了什么？", "left")
            turn(-0.25, 1200, "右转 180°")
            look_and_ask("看看你右边看到了什么？", "right")
            turn(0.25, 600, "左转 90°，回到正前方")

            events = app.memory.recent_events(100)
            kinds = {}
            for e in events:
                kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
            print("-" * 60)
            print(" 记忆事件：%s" % kinds)
            print(" 演示结束：链路跑通。下一步——接入真实 API key 验证真实视觉，接上 ESP32 验证真实运动。")
        finally:
            post("/api/robot/stop", {}) if app.robot.connected else None
            httpd.shutdown()
            httpd.server_close()
            app.close()
            sim.stop()


if __name__ == "__main__":
    main()
