"""底盘连接层：电脑大脑 ↔ ESP32（或本地模拟器），TCP 行协议。

大脑 → 底盘：MOVE <linear> <angular> / STOP
底盘 → 大脑：JSON 行遥测 {"type":"telemetry",...} / {"type":"stopped","reason":...}

安全设计（双保险）：
- 大脑侧：限幅（MAX_LINEAR / MAX_TURN / MAX_DURATION_MS），移动期间每 keepalive_ms 重发一次
  MOVE 作为心跳，到时长或收到 stopped 后立刻 STOP；
- 固件侧（见 firmware/）：自己的看门狗超时自动停、障碍自动停、急停，不依赖大脑在线。
"""
from __future__ import annotations

import json
import math
import socket
import threading
import time
from typing import Any, Callable, Dict, Optional


class RobotError(RuntimeError):
    """底盘不可用或指令被拒绝。"""


class _Motion:
    __slots__ = ("linear", "angular", "command", "deadline", "duration_ms", "started_at")

    def __init__(self, linear: float, angular: float, command: str, deadline: float, duration_ms: int):
        self.linear = linear
        self.angular = angular
        self.command = command
        self.deadline = deadline
        self.duration_ms = duration_ms
        self.started_at = time.monotonic()


class RobotLink:
    def __init__(self, host: str, port: int, memory=None, autoconnect: bool = True,
                 max_linear: float = 0.25, max_turn: float = 0.30, max_duration_ms: int = 3000,
                 keepalive_ms: int = 150, default_duration_ms: int = 800,
                 on_event: Optional[Callable[[str, Dict[str, Any]], None]] = None, connect_timeout_s: float = 2.0):
        self.host = host
        self.port = int(port)
        self.memory = memory
        self.autoconnect = autoconnect
        self.max_linear = abs(float(max_linear))
        self.max_turn = abs(float(max_turn))
        self.max_duration_ms = int(max_duration_ms)
        self.default_duration_ms = int(default_duration_ms)
        self.keepalive_ms = int(keepalive_ms)
        self.on_event = on_event
        self.connect_timeout_s = connect_timeout_s

        self._stop = threading.Event()
        self._state_lock = threading.RLock()
        self._send_lock = threading.Lock()
        self._sock: Optional[socket.socket] = None
        self._connected = False
        self._last_error = ""
        self._motion: Optional[_Motion] = None
        self._thread: Optional[threading.Thread] = None
        self.telemetry: Dict[str, Any] = {
            "distance_cm": None, "battery": None, "collision": False,
            "encoders": [0, 0], "moving": False, "linear": 0.0, "angular": 0.0, "ts": None,
        }

    # ---------- 生命周期 ----------
    def start(self) -> "RobotLink":
        if not self.autoconnect:
            return self
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._reader_loop, name="robot-link", daemon=True)
            self._thread.start()
        return self

    def close(self) -> None:
        self._stop.set()
        self._motion = None
        sock = self._sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    @property
    def connected(self) -> bool:
        with self._state_lock:
            return self._connected

    # ---------- 读线程：连接 / 重连 / 收遥测 ----------
    def _reader_loop(self) -> None:
        while not self._stop.is_set():
            try:
                sock = socket.create_connection((self.host, self.port), timeout=self.connect_timeout_s)
            except OSError as exc:
                with self._state_lock:
                    self._last_error = str(exc)
                self._stop.wait(0.5)
                continue
            sock.settimeout(0.5)
            with self._state_lock:
                self._sock = sock
                self._connected = True
                self._last_error = ""
            if self.memory is not None:
                self.memory.add_event("robot_connected", "底盘已连接：%s:%s" % (self.host, self.port))
            buf = b""
            try:
                while not self._stop.is_set():
                    try:
                        chunk = sock.recv(4096)
                    except socket.timeout:
                        continue
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        self._handle_line(line.decode("utf-8", "replace").strip())
            except OSError as exc:
                with self._state_lock:
                    self._last_error = str(exc)
            finally:
                was_connected = self._connected
                with self._state_lock:
                    self._connected = False
                    self._sock = None
                    self._motion = None
                try:
                    sock.close()
                except OSError:
                    pass
                if was_connected and self.memory is not None:
                    self.memory.add_event("robot_disconnected", "底盘连接断开")
                if self.on_event is not None and was_connected:
                    self.on_event("disconnected", {})
            if not self._stop.is_set():
                self._stop.wait(0.5)

    def _handle_line(self, line: str) -> None:
        if not line:
            return
        try:
            msg = json.loads(line)
        except ValueError:
            return
        if not isinstance(msg, dict):
            return
        kind = msg.get("type")
        if kind == "telemetry":
            with self._state_lock:
                for key in ("distance_cm", "battery", "collision", "encoders", "moving", "linear", "angular", "ts"):
                    if key in msg:
                        self.telemetry[key] = msg[key]
        elif kind == "stopped":
            reason = str(msg.get("reason", "unknown"))
            with self._state_lock:
                self._motion = None
                self.telemetry["moving"] = False
                self.telemetry["linear"] = 0.0
                self.telemetry["angular"] = 0.0
            if self.memory is not None:
                self.memory.add_event("robot_stopped", "底盘已停止（%s）" % reason, {"reason": reason})
            if self.on_event is not None:
                self.on_event("stopped", msg)

    # ---------- 状态 ----------
    def status(self) -> Dict[str, Any]:
        with self._state_lock:
            return {
                "connected": self._connected,
                "host": self.host,
                "port": self.port,
                "autoconnect": self.autoconnect,
                "moving": self._motion is not None,
                "last_error": self._last_error,
                "telemetry": dict(self.telemetry),
                "limits": {
                    "max_linear": self.max_linear,
                    "max_turn": self.max_turn,
                    "max_duration_ms": self.max_duration_ms,
                    "default_duration_ms": self.default_duration_ms,
                    "keepalive_ms": self.keepalive_ms,
                },
            }

    # ---------- 下行指令 ----------
    def _send_raw(self, line: str) -> None:
        data = (line if line.endswith("\n") else line + "\n").encode("utf-8")
        with self._send_lock:
            sock = self._sock
            if sock is None or not self._connected:
                raise RobotError("底盘未连接")
            try:
                sock.sendall(data)
            except OSError as exc:
                raise RobotError("指令发送失败：%s" % exc)

    def move(self, linear: Any, angular: Any, duration_ms: Any = None) -> Dict[str, Any]:
        try:
            lin_in = float(linear)
            ang_in = float(angular)
        except (TypeError, ValueError):
            raise RobotError("linear 和 angular 必须是数字")
        if not (math.isfinite(lin_in) and math.isfinite(ang_in)):
            raise RobotError("linear 和 angular 必须是有限数值")
        lin = max(-self.max_linear, min(self.max_linear, lin_in))
        ang = max(-self.max_turn, min(self.max_turn, ang_in))
        clamped = (abs(lin - lin_in) > 1e-9) or (abs(ang - ang_in) > 1e-9)
        if duration_ms is None or duration_ms == "":
            dur_in = self.default_duration_ms
        else:
            try:
                dur_in = int(duration_ms)
            except (TypeError, ValueError):
                raise RobotError("duration_ms 必须是整数毫秒")
        dur = max(50, min(self.max_duration_ms, dur_in))
        clamped = clamped or (dur != dur_in)

        if abs(lin) < 1e-9 and abs(ang) < 1e-9:
            self.stop()
            return {"ok": True, "command": "STOP", "linear": 0.0, "angular": 0.0,
                    "duration_ms": 0, "clamped": clamped}

        command = "MOVE %.3f %.3f" % (lin, ang)
        with self._state_lock:
            if not self._connected:
                raise RobotError("底盘未连接（%s:%s）" % (self.host, self.port))
            self._motion = None  # 取消上一条动作的续命循环
            now = time.monotonic()
            motion = _Motion(lin, ang, command, now + dur / 1000.0, dur)
            self._motion = motion
            try:
                self._send_raw(command)
            except RobotError:
                self._motion = None
                raise
        threading.Thread(target=self._motion_loop, args=(motion,), name="motion-keepalive", daemon=True).start()
        return {"ok": True, "command": command, "linear": lin, "angular": ang,
                "duration_ms": dur, "clamped": clamped}

    def _motion_loop(self, motion: _Motion) -> None:
        """移动期间周期性重发 MOVE 作为心跳；到时长（或被新指令/停止取代）后发 STOP。

        所有“检查当前动作 + 发送指令”都在 _state_lock 内完成，保证与 move()/stop() 串行：
        否则旧动作收尾的 STOP 可能在新动作的 MOVE 之后才发出，把新动作误停
        （随后底盘上报的 stopped 事件还会把新动作记录一并清掉）。这是快速连点方向键时会踩到的真实竞态。
        """
        interval = max(0.05, self.keepalive_ms / 1000.0)
        while not self._stop.is_set():
            with self._state_lock:
                if self._motion is not motion:
                    return
                remaining = motion.deadline - time.monotonic()
                if remaining <= 0:
                    break
            if self._stop.wait(min(interval, remaining)):
                return
            with self._state_lock:
                if self._motion is not motion:
                    return
                try:
                    self._send_raw(motion.command)
                except RobotError:
                    if self._motion is motion:
                        self._motion = None
                    return
        with self._state_lock:
            if self._motion is not motion:
                return
            try:
                self._send_raw("STOP")
            except RobotError:
                pass
            self._motion = None

    def stop(self) -> Dict[str, Any]:
        # 清动作 + 发 STOP 在同一把状态锁内完成，避免新 move() 的 MOVE 插到中间被这条 STOP 误停。
        with self._state_lock:
            self._motion = None
            if not self._connected:
                return {"ok": True, "sent": False, "reason": "底盘未连接"}
            try:
                self._send_raw("STOP")
                return {"ok": True, "sent": True}
            except RobotError as exc:
                return {"ok": False, "sent": False, "error": str(exc)}
