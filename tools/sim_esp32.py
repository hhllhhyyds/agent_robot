"""无硬件时替代 ESP32 的本地模拟器（与固件同一套协议与安全逻辑）。

用法：
    python3 tools/sim_esp32.py                 # 监听 127.0.0.1:3333
    python3 tools/sim_esp32.py --port 3333 --distance 100 --watchdog-ms 500

模拟内容：距离随前进递减、低于 obstacle_cm 自动停；看门狗超时自动停；遥测每 200ms 一条。
它不是物理世界的证明：只用于验证大脑/网页/协议链路，真实接线与运动仍需人类在真机上验收。
"""
from __future__ import annotations

import argparse
import json
import socket
import threading
import time
from typing import Any, Dict, List, Optional

SPEED_CM_S = 40.0  # 线性速度 1.0 对应的厘米/秒


class SimEsp32:
    def __init__(self, host: str = "127.0.0.1", port: int = 3333, watchdog_ms: int = 500,
                 obstacle_cm: float = 25.0, max_linear: float = 0.25, max_turn: float = 0.30,
                 start_distance_cm: float = 100.0, tick_s: float = 0.05, telemetry_ms: int = 200,
                 log=print):
        self.host = host
        self.port = int(port)
        self.watchdog_ms = int(watchdog_ms)
        self.obstacle_cm = float(obstacle_cm)
        self.max_linear = abs(float(max_linear))
        self.max_turn = abs(float(max_turn))
        self.tick_s = float(tick_s)
        self.telemetry_ms = int(telemetry_ms)
        self.log = log
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._server: Optional[socket.socket] = None
        self._clients: List[socket.socket] = []
        self._threads: List[threading.Thread] = []
        self._t0 = time.monotonic()

        # “固件”状态
        self.distance = float(start_distance_cm)
        self.battery = 92.0
        self.linear = 0.0
        self.angular = 0.0
        self.moving = False
        self.encoders = [0.0, 0.0]
        self.last_cmd: Optional[float] = None
        self.stop_history: List[str] = []

    # ---------- 生命周期 ----------
    def start(self) -> "SimEsp32":
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.host, self.port))
        srv.listen(4)
        srv.settimeout(0.5)
        self._server = srv
        for target, name in ((self._accept_loop, "sim-accept"), (self._tick_loop, "sim-tick")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
        with self._lock:
            clients = list(self._clients)
            self._clients = []
        for c in clients:
            try:
                c.close()
            except OSError:
                pass
        for t in self._threads:
            t.join(timeout=1.5)

    # ---------- 网络 ----------
    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, addr = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            conn.settimeout(0.3)
            with self._lock:
                self._clients.append(conn)
            if self.log:
                self.log("[sim] client connected: %s:%s" % addr)
            t = threading.Thread(target=self._client_loop, args=(conn,), name="sim-client", daemon=True)
            t.start()
            self._threads.append(t)

    def _client_loop(self, conn: socket.socket) -> None:
        buf = b""
        reason_disconnect = False
        try:
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    self._handle_command(line.decode("utf-8", "replace").strip())
        finally:
            with self._lock:
                if conn in self._clients:
                    self._clients.remove(conn)
                if not self._clients and self.moving:
                    self._stop_motion("disconnect")
                    reason_disconnect = True
            try:
                conn.close()
            except OSError:
                pass
            if self.log and reason_disconnect:
                self.log("[sim] all clients gone -> stop (disconnect)")

    def _send_json(self, obj: Dict[str, Any]) -> None:
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        with self._lock:
            clients = list(self._clients)
        for c in clients:
            try:
                c.sendall(data)
            except OSError:
                pass

    # ---------- “固件”逻辑 ----------
    def _handle_command(self, line: str) -> None:
        if not line:
            return
        parts = line.split()
        cmd = parts[0].upper()
        with self._lock:
            if cmd == "MOVE" and len(parts) >= 3:
                try:
                    lin = float(parts[1])
                    ang = float(parts[2])
                except ValueError:
                    return
                lin = max(-self.max_linear, min(self.max_linear, lin))
                ang = max(-self.max_turn, min(self.max_turn, ang))
                self.linear = lin
                self.angular = ang
                self.moving = abs(lin) > 1e-9 or abs(ang) > 1e-9
                self.last_cmd = time.monotonic()
            elif cmd == "STOP":
                self._stop_motion("command")
            elif cmd == "PING":
                self._send_json({"type": "pong", "ts": int((time.monotonic() - self._t0) * 1000)})

    def _stop_motion(self, reason: str) -> None:
        """调用方需持有 self._lock。"""
        was_moving = self.moving
        self.linear = 0.0
        self.angular = 0.0
        self.moving = False
        if was_moving:
            self.stop_history.append(reason)
            self._send_json({"type": "stopped", "reason": reason})
            if self.log:
                self.log("[sim] STOP (%s)" % reason)

    def _tick_loop(self) -> None:
        last_tel = 0.0
        while not self._stop.wait(self.tick_s):
            now = time.monotonic()
            dt = self.tick_s
            with self._lock:
                if self.moving:
                    if self.last_cmd is None or (now - self.last_cmd) * 1000.0 > self.watchdog_ms:
                        self._stop_motion("timeout")
                    else:
                        # 正 linear 前进；正 angular 左转（left = linear - angular, right = linear + angular）
                        self.distance -= self.linear * SPEED_CM_S * dt
                        if self.linear > 0 and self.distance <= self.obstacle_cm:
                            self.distance = self.obstacle_cm
                            self._stop_motion("obstacle")
                        self.encoders[0] += (self.linear - self.angular) * 100.0 * dt
                        self.encoders[1] += (self.linear + self.angular) * 100.0 * dt
                        self.battery = max(0.0, self.battery - abs(self.linear) * 0.02 * dt)
                if (now - last_tel) * 1000.0 >= self.telemetry_ms:
                    last_tel = now
                    self._send_json({
                        "type": "telemetry",
                        "distance_cm": round(self.distance, 1),
                        "battery": round(self.battery, 1),
                        "collision": False,
                        "encoders": [int(round(x)) for x in self.encoders],
                        "moving": self.moving,
                        "linear": round(self.linear, 3),
                        "angular": round(self.angular, 3),
                        "ts": int((now - self._t0) * 1000),
                    })

    # ---------- 测试辅助 ----------
    def state(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "distance_cm": round(self.distance, 2), "battery": round(self.battery, 2),
                "moving": self.moving, "linear": self.linear, "angular": self.angular,
                "clients": len(self._clients), "stop_history": list(self.stop_history),
            }


def main() -> None:
    parser = argparse.ArgumentParser(description="ESP32 底盘本地模拟器（无硬件验证链路用）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3333)
    parser.add_argument("--distance", type=float, default=100.0, help="初始前方距离（厘米）")
    parser.add_argument("--obstacle-cm", type=float, default=25.0, help="触发障碍停车的距离")
    parser.add_argument("--watchdog-ms", type=int, default=500, help="看门狗超时（毫秒）")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    sim = SimEsp32(host=args.host, port=args.port, start_distance_cm=args.distance,
                   obstacle_cm=args.obstacle_cm, watchdog_ms=args.watchdog_ms,
                   log=None if args.quiet else print)
    sim.start()
    print("[sim] ESP32 simulator listening on %s:%s (distance=%.0fcm, obstacle=%.0fcm, watchdog=%dms)" % (
        args.host, args.port, args.distance, args.obstacle_cm, args.watchdog_ms))
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("\n[sim] shutting down")
    finally:
        sim.stop()


if __name__ == "__main__":
    main()
