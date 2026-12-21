"""端到端自动化测试：大脑 + 网页静态资源 + 模拟底盘（无需硬件、无需 API key、零花费）。"""
from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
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


def request(base: str, method: str, path: str, json_body=None, data: bytes = None, headers=None):
    hdrs = dict(headers or {})
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def post_json(base: str, path: str, obj):
    status, raw = request(base, "POST", path, json_body=obj)
    return status, json.loads(raw.decode("utf-8"))


def get_json(base: str, path: str):
    status, raw = request(base, "GET", path)
    return status, json.loads(raw.decode("utf-8"))


class BrainE2ETest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="agent_robot_test_")
        cls.sim_port = free_port()
        cls.sim = SimEsp32(host="127.0.0.1", port=cls.sim_port, log=None, tick_s=0.02,
                           telemetry_ms=100, start_distance_cm=100.0, obstacle_cm=25.0,
                           watchdog_ms=500).start()
        cls.settings = Settings(
            brain_host="127.0.0.1", brain_port=0,
            db_path=os.path.join(cls.tmpdir, "memory.sqlite3"),
            llm_provider="mock", asr_provider="browser", tts_provider="browser",
            robot_host="127.0.0.1", robot_port=cls.sim_port, robot_autoconnect=True,
            max_linear=0.25, max_turn=0.30, max_duration_ms=3000, default_duration_ms=800,
            keepalive_ms=150,
        )
        cls.app = BrainApp(cls.settings).start()
        cls.httpd = create_server(cls.settings, cls.app)
        cls.port = cls.httpd.server_address[1]
        cls.base = "http://127.0.0.1:%d" % cls.port
        cls.http_thread = threading.Thread(target=cls.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        cls.http_thread.start()
        deadline = time.time() + 5.0
        while time.time() < deadline and not cls.app.robot.connected:
            time.sleep(0.05)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.httpd.shutdown()
            cls.httpd.server_close()
        finally:
            try:
                cls.app.close()
            finally:
                cls.sim.stop()
                shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def wait_until(self, cond, timeout=2.0, interval=0.02):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if cond():
                return True
            time.sleep(interval)
        return cond()

    # ---------- 基础 ----------
    def test_01_health_and_static(self):
        status, h = get_json(self.base, "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(h["ok"])
        self.assertTrue(h["llm"]["mock"])
        self.assertEqual(h["llm"]["provider"], "mock")
        self.assertEqual(h["speech"], {"asr": "browser", "tts": "browser", "voice": "stella"})
        self.assertTrue(h["robot"]["connected"], "robot link should connect to simulator")
        self.assertEqual(h["limits"]["max_linear"], 0.25)

        status, raw = request(self.base, "GET", "/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")
        for token in ("变形金刚", "micBtn", "lookBtn", "tourBtn", "stopBtn", "camBtn", "dpad"):
            self.assertIn(token, html)

        status, raw = request(self.base, "GET", "/web/app.js")
        self.assertEqual(status, 200)
        self.assertIn("ensureCamera", raw.decode("utf-8"))
        status, raw = request(self.base, "GET", "/web/style.css")
        self.assertEqual(status, 200)
        self.assertIn("data-expr", raw.decode("utf-8"))

        # 路径穿越必须被拒绝
        status, raw = request(self.base, "GET", "/web/..%2FAGENT.md")
        self.assertIn(status, (403, 404))

    def test_02_chat_mock(self):
        status, res = post_json(self.base, "/api/chat", {"text": "你好，你今天感觉怎么样？"})
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])
        self.assertIn("模拟模式", res["reply"])
        self.assertIn("你好", res["reply"])
        self.assertTrue(res["mock"])

        status, ev = get_json(self.base, "/api/events?limit=10")
        self.assertEqual(status, 200)
        kinds = [e["kind"] for e in ev["events"]]
        self.assertIn("heard", kinds)
        self.assertIn("said", kinds)

    def test_03_vision_chat(self):
        status, res = post_json(self.base, "/api/chat", {"text": "看看你左边有什么？", "image": FAKE_JPEG_B64, "view": "left"})
        self.assertEqual(status, 200)
        self.assertIn("绿植", res["description"])
        self.assertIn("绿植", res["reply"])
        self.assertEqual(res["view"], "left")

        # data URL 形式也接受
        status, res2 = post_json(self.base, "/api/vision/describe", {"image": "data:image/jpeg;base64," + FAKE_JPEG_B64, "view": "right"})
        self.assertEqual(status, 200)
        self.assertIn("书", res2["description"])

        status, ev = get_json(self.base, "/api/events?limit=20&kind=vision")
        self.assertGreaterEqual(len(ev["events"]), 2)

    def test_04_bad_inputs(self):
        status, res = post_json(self.base, "/api/chat", {"text": ""})
        self.assertEqual(status, 400)
        status, res = post_json(self.base, "/api/chat", {"image": "!!!not-base64!!!"})
        self.assertEqual(status, 400)
        status, raw = request(self.base, "POST", "/api/chat", data=b"{not json", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)

    # ---------- 运动与安全 ----------
    def test_05_move_and_auto_stop(self):
        self.assertTrue(self.app.robot.connected)
        d0 = self.sim.state()["distance_cm"]
        status, res = post_json(self.base, "/api/robot/move", {"linear": 0.15, "angular": 0.0, "duration_ms": 400})
        self.assertEqual(status, 200)
        self.assertEqual(res["command"], "MOVE 0.150 0.000")
        self.assertFalse(res["clamped"])
        self.assertTrue(self.wait_until(lambda: self.sim.state()["moving"], timeout=0.3), "sim should be moving")
        # 到时长后大脑自动 STOP
        self.assertTrue(self.wait_until(lambda: not self.sim.state()["moving"], timeout=1.2), "should auto stop after duration")
        self.assertIn("command", self.sim.state()["stop_history"])
        self.assertLess(self.sim.state()["distance_cm"], d0, "forward motion should reduce distance in sim")
        self.assertFalse(self.app.robot.status()["moving"])

    def test_06_stop_immediately(self):
        status, res = post_json(self.base, "/api/robot/move", {"linear": 0.2, "angular": 0.0, "duration_ms": 2500})
        self.assertEqual(status, 200)
        self.assertTrue(self.wait_until(lambda: self.sim.state()["moving"], timeout=0.3))
        status, res = post_json(self.base, "/api/robot/stop", {})
        self.assertEqual(status, 200)
        self.assertTrue(res["sent"])
        self.assertTrue(self.wait_until(lambda: not self.sim.state()["moving"], timeout=0.3), "STOP should take effect quickly")
        d_after_stop = self.sim.state()["distance_cm"]
        time.sleep(0.35)
        self.assertAlmostEqual(self.sim.state()["distance_cm"], d_after_stop, delta=0.3, msg="must stay stopped")

    def test_07_motion_is_clamped(self):
        status, res = post_json(self.base, "/api/robot/move", {"linear": 5, "angular": -9, "duration_ms": 99999})
        self.assertEqual(status, 200)
        self.assertTrue(res["clamped"])
        self.assertEqual(res["linear"], 0.25)
        self.assertEqual(res["angular"], -0.30)
        self.assertEqual(res["duration_ms"], 3000)
        self.assertEqual(res["command"], "MOVE 0.250 -0.300")
        post_json(self.base, "/api/robot/stop", {})
        self.assertTrue(self.wait_until(lambda: not self.sim.state()["moving"], timeout=0.5))

    def test_08_watchdog_timeout(self):
        # 直接连模拟器，只发一次 MOVE 不给心跳：模拟固件看门狗应在 500ms 后自动停
        s = socket.create_connection(("127.0.0.1", self.sim_port), timeout=2)
        try:
            s.sendall(b"MOVE 0.100 0.000\n")
            self.assertTrue(self.wait_until(lambda: self.sim.state()["moving"], timeout=0.3))
            self.assertTrue(self.wait_until(lambda: not self.sim.state()["moving"], timeout=1.5), "watchdog must stop the base")
            self.assertIn("timeout", self.sim.state()["stop_history"])
        finally:
            s.close()

    def test_09_obstacle_stop(self):
        with self.sim._lock:
            self.sim.distance = 27.0
        try:
            status, res = post_json(self.base, "/api/robot/move", {"linear": 0.25, "angular": 0.0, "duration_ms": 1500})
            self.assertEqual(status, 200)
            self.assertTrue(self.wait_until(lambda: not self.sim.state()["moving"] and "obstacle" in self.sim.state()["stop_history"], timeout=1.5),
                            "obstacle must stop the base (sim)")
            self.assertGreaterEqual(self.sim.state()["distance_cm"], 25.0)
        finally:
            post_json(self.base, "/api/robot/stop", {})
            with self.sim._lock:
                self.sim.distance = 100.0
            time.sleep(0.1)

    def test_10_turning_in_place(self):
        d0 = self.sim.state()["distance_cm"]
        status, res = post_json(self.base, "/api/robot/move", {"linear": 0, "angular": 0.25, "duration_ms": 300})
        self.assertEqual(status, 200)
        self.assertEqual(res["command"], "MOVE 0.000 0.250")
        self.assertTrue(self.wait_until(lambda: self.sim.state()["moving"], timeout=0.3))
        self.assertEqual(self.sim.state()["linear"], 0.0)
        self.assertTrue(self.wait_until(lambda: not self.sim.state()["moving"], timeout=1.0))
        self.assertAlmostEqual(self.sim.state()["distance_cm"], d0, delta=0.01, msg="turning in place must not change forward distance")

    def test_10b_rapid_successive_moves_settle_stopped(self):
        """快速连续下发不同动作（模拟连点方向键）：不抛错、不卡在 moving，最终一定自动停下。"""
        for i in range(12):
            if i % 2 == 0:
                status, res = post_json(self.base, "/api/robot/move", {"linear": 0.12, "angular": 0.0, "duration_ms": 260})
            else:
                status, res = post_json(self.base, "/api/robot/move", {"linear": 0.0, "angular": 0.2, "duration_ms": 260})
            self.assertEqual(status, 200, res)
            time.sleep(0.05)
        self.assertTrue(self.wait_until(lambda: not self.sim.state()["moving"], timeout=1.8), "sim should settle stopped")
        self.assertTrue(self.wait_until(lambda: not self.app.robot.status()["moving"], timeout=1.0), "brain should settle stopped")
        time.sleep(0.25)  # 确认不会有过期的心跳/停止把状态再翻回 moving
        self.assertFalse(self.sim.state()["moving"])
        self.assertFalse(self.app.robot.status()["moving"])
        post_json(self.base, "/api/robot/stop", {})

    def test_11_speech_endpoints_disabled_by_default(self):
        status, raw = request(self.base, "POST", "/api/asr", data=b"RIFFxxxxWAVE", headers={"Content-Type": "audio/wav"})
        self.assertEqual(status, 502)
        self.assertEqual(json.loads(raw)["kind"], "speech_error")
        status, raw = request(self.base, "POST", "/api/tts", json_body={"text": "你好"})
        self.assertEqual(status, 502)

    def test_12_events_complete(self):
        status, ev = get_json(self.base, "/api/events?limit=200")
        self.assertEqual(status, 200)
        kinds = {e["kind"] for e in ev["events"]}
        for expected in ("heard", "said", "vision", "motion", "motion_stop", "robot_connected", "robot_stopped"):
            self.assertIn(expected, kinds, "missing event kind: %s" % expected)


class MockLLMUnitTest(unittest.TestCase):
    def test_mock_replies(self):
        from brain.llm import MockLLM, _text_of
        m = MockLLM()
        self.assertIn("模拟模式", m.chat([{"role": "user", "content": "嗨"}]))
        self.assertIn("桌子", m.describe("AAAA", "描述", "front"))
        self.assertEqual(_text_of([{"type": "text", "text": "a"}, {"type": "image_url"}]),
                         "a")


class RobotReconnectTest(unittest.TestCase):
    """底盘掉线 → 移动指令返回 503；模拟器重启后大脑应自动重连并恢复控制。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="agent_robot_reconnect_")
        self.sim_port = free_port()
        self.sim = SimEsp32(host="127.0.0.1", port=self.sim_port, log=None, tick_s=0.02, telemetry_ms=100).start()
        self.settings = Settings(
            brain_host="127.0.0.1", brain_port=0, db_path=os.path.join(self.tmpdir, "memory.sqlite3"),
            llm_provider="mock", asr_provider="browser", tts_provider="browser",
            robot_host="127.0.0.1", robot_port=self.sim_port, robot_autoconnect=True,
        )
        self.app = BrainApp(self.settings).start()
        self.httpd = create_server(self.settings, self.app)
        self.base = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.http_thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.http_thread.start()
        self.assertTrue(self.wait_until(lambda: self.app.robot.connected, 5.0), "should connect to simulator")

    def tearDown(self):
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        finally:
            try:
                self.app.close()
            finally:
                try:
                    self.sim.stop()
                except Exception:
                    pass
                shutil.rmtree(self.tmpdir, ignore_errors=True)

    def wait_until(self, cond, timeout=3.0, interval=0.02):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if cond():
                return True
            time.sleep(interval)
        return cond()

    def test_disconnect_move_503_then_auto_reconnect(self):
        # 掉线
        self.sim.stop()
        self.assertTrue(self.wait_until(lambda: not self.app.robot.connected, 3.0), "link should notice disconnect")
        status, res = post_json(self.base, "/api/robot/move", {"linear": 0.1, "angular": 0, "duration_ms": 300})
        self.assertEqual(status, 503)
        self.assertEqual(res.get("kind"), "robot_unavailable")
        # stop 在掉线时也应是幂等的，不报错
        status, res = post_json(self.base, "/api/robot/stop", {})
        self.assertEqual(status, 200)
        self.assertFalse(res.get("sent"))
        # 模拟器重启（同端口）→ 大脑自动重连
        self.sim = SimEsp32(host="127.0.0.1", port=self.sim_port, log=None, tick_s=0.02, telemetry_ms=100).start()
        self.assertTrue(self.wait_until(lambda: self.app.robot.connected, 6.0), "link should auto-reconnect")
        status, res = post_json(self.base, "/api/robot/move", {"linear": 0.1, "angular": 0, "duration_ms": 300})
        self.assertEqual(status, 200, res)
        self.assertTrue(self.wait_until(lambda: self.sim.state()["moving"], 0.4), "sim should move after reconnect")
        self.assertTrue(self.wait_until(lambda: not self.sim.state()["moving"], 1.2), "should auto stop after duration")
        # 重连事件被记入记忆
        status, ev = get_json(self.base, "/api/events?limit=100")
        kinds = [e["kind"] for e in ev["events"]]
        self.assertGreaterEqual(kinds.count("robot_connected"), 2)
        self.assertIn("robot_disconnected", kinds)


if __name__ == "__main__":
    unittest.main(verbosity=2)
