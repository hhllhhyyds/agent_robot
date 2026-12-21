# docs/PROTOCOL.md — 协议与 API（v0）

第一阶段保持极简：大脑 ↔ 底盘用 TCP 行协议；手机网页 ↔ 大脑用 HTTP/JSON（同源，无鉴权，仅限可信局域网）。

## 1. 大脑 ↔ ESP32（或模拟器 `tools/sim_esp32.py`）

- 传输：TCP，默认 `127.0.0.1:3333`（模拟器）/ `<ESP32_IP>:3333`（真机）。
- 编码：UTF-8，每行一条，`\n` 结尾。

### 大脑 → 底盘

| 指令 | 含义 |
|---|---|
| `MOVE <linear> <angular>` | `linear ∈ [-0.25, 0.25]`，正=前进；`angular ∈ [-0.30, 0.30]`，正=左转（差速混控：左轮 = linear − angular，右轮 = linear + angular）。两者都为 0 等价于停。 |
| `STOP` | 立即停车。 |
| `PING` | 连通性探测；底盘回 `{"type":"pong","ts":ms}`。 |

大脑侧行为：
- `move` 时发送一次 `MOVE`，随后每 `KEEPALIVE_MS`（默认 150ms）重发同一 `MOVE` 作为心跳，直到 `duration_ms`（默认 800ms，最大 3000ms）到点自动发 `STOP`；
- 收到新的 `move` 会取代上一条；收到 `stopped` 事件会清除当前动作；
- 输入在**大脑侧与固件侧各限幅一次**（双保险）。

### 底盘 → 大脑（JSON 行）

```json
{"type":"telemetry","distance_cm":96.4,"battery":92.0,"collision":false,"encoders":[12,12],"moving":true,"linear":0.15,"angular":0.0,"ts":2100}
{"type":"stopped","reason":"timeout"}
```

- `telemetry` 每 200ms 一条（模拟器可配置）。真机当前 `battery=-1`、`encoders=[0,0]`（未接采样与编码器）；`distance_cm=400` 表示未启用/无回波。
- `stopped.reason`：`command`（收到 STOP）/ `timeout`（看门狗）/ `obstacle`（障碍）/ `disconnect`（客户端断开）/ `wifi_lost` / `boot`。

### 固件侧安全底线（不依赖大脑在线）

| 机制 | 默认值 |
|---|---|
| 看门狗：移动中超过 `WATCHDOG_MS` 未收到新的 `MOVE` → 停 | 500ms |
| 客户端断开 → 停 | 立即 |
| 可选超声/ToF：前进中 `distance_cm < OBSTACLE_CM` → 停 | 25cm，`USE_ULTRASONIC 0` 默认关闭 |
| 限幅 | linear ±0.25，angular ±0.30，PWM 死区 0.02 |
| 上电/掉线 | 先停车 |

## 2. 手机网页 ↔ 大脑（HTTP，默认端口 8765）

响应统一 `application/json; charset=utf-8`（TTS 除外）。错误格式：`{"ok": false, "error": "说明", "kind": "bad_request|robot_unavailable|llm_error|speech_error|internal"}`。

### GET

| 路径 | 返回 |
|---|---|
| `/`、`/index.html` | 手机端页面 |
| `/web/<file>` | 静态资源（app.js / style.css），禁止路径穿越 |
| `/api/health` | 见下方示例 |
| `/api/state` | 最近回复/描述/朝向 + 底盘状态 + 记忆统计 |
| `/api/events?limit=50&kind=` | 最近的记忆事件（倒序） |
| `/api/facts` | 事实表（为第二阶段预留） |

`/api/health` 示例：

```json
{
  "ok": true, "name": "agent_robot-brain", "version": "0.1.0",
  "llm": {"provider": "mock", "model": "mock-vision+text", "mock": true, "vision": true},
  "speech": {"asr": "browser", "tts": "browser", "voice": "stella"},
  "robot": {"connected": true, "host": "127.0.0.1", "port": 3333, "moving": false,
            "telemetry": {"distance_cm": 100.0, "battery": 92.0, "collision": false, "encoders": [0,0],
                          "moving": false, "linear": 0.0, "angular": 0.0, "ts": 1234},
            "limits": {"max_linear": 0.25, "max_turn": 0.30, "max_duration_ms": 3000}},
  "memory": {"events": 12, "facts": 0}, "time": "2026-12-20T13:40:00+0800"
}
```

### POST（JSON 请求体）

| 路径 | 请求 | 成功返回 | 说明 |
|---|---|---|---|
| `/api/chat` | `{"text":"看看你左边有什么？","image":"<base64 或 data URL>","view":"front|left|right|back"}` | `{"ok":true,"reply":"...","description":"...","view":"left","expression":"neutral","provider":"deepseek","mock":false}` | `text` 与 `image` 至少一个。带图时先视觉描述，再把 `[当前画面描述]` 交给同一模型作答；文字提问且摄像头开着时网页会自动附图。 |
| `/api/vision/describe` | `{"image":"<base64/dataURL>","view":"left","question":"可选"}` | `{"ok":true,"description":"...","view":"left","expression":"curious",...}` | 纯视觉描述，不进入对话。 |
| `/api/robot/move` | `{"linear":0.15,"angular":0,"duration_ms":800}` | `{"ok":true,"command":"MOVE 0.150 0.000","linear":0.15,"angular":0.0,"duration_ms":800,"clamped":false}` | 超限自动夹紧并置 `clamped:true`；底盘未连接返回 503。 |
| `/api/robot/stop` | `{}` | `{"ok":true,"sent":true}` | 随时可发。 |
| `/api/asr` | `Content-Type: audio/wav` 原始 16k PCM WAV；或 JSON `{"audio_base64":"..."}` | `{"ok":true,"text":"..."}` | 仅当 ASR 走 DeepSeek 服务端时可用；否则 502 `speech_error`。 |
| `/api/tts` | `{"text":"..."}` | `audio/wav` 二进制 | 仅当 TTS 走 DeepSeek 服务端时可用；否则 502。文本上限 500 字符。 |

状态码：`400` 输入非法；`502` 模型/语音上游失败；`503` 底盘不可用；`404/403` 路径问题；`500` 内部错误。

### 网页端语音策略

1. **默认（browser）**：听 = 浏览器 `SpeechRecognition/webkitSpeechRecognition`（zh-CN）；说 = 浏览器 `speechSynthesis`（zh-CN 语音）。零费用，但依赖浏览器支持。
2. **服务端（deepseek，需 API key，按量计费）**：
   - 听：网页用 `AudioContext + ScriptProcessor` 采 16k 单声道 PCM → 编码 WAV → `POST /api/asr` → 得到文字 → `/api/chat`。
   - 说：`POST /api/tts` → `audio/wav` blob → `new Audio(url).play()`。

### 视角约定（state.view）

网页用 `yaw`（四分之一圈计数）粗略跟踪朝向：`0=正前方(front)`、`1=左边(left)`、`2=身后(back)`、`3=右边(right)`。左转 +1、右转 −1。`view` 只作为提示传给视觉模型（mock 用它选择固定文案），并非传感器真值；真机上朝向漂移是已知限制，后续可用 IMU 或视觉地标校正。

## 3. 事件记录（SQLite `data/memory.sqlite3`）

第一阶段只做“如实记录”，不做检索注入。事件 `kind` 目前有：
`robot_connected`、`robot_disconnected`、`robot_stopped`、`heard`、`said`、`vision`、`motion`、`motion_stop`、`tts_spoken`、`llm_error`、`speech_error`。

`GET /api/events?limit=200` 可查看。第二条“记忆与个性化”阶段将在此基础上加入总结、召回与经验条目。
