# 变形金刚 · 第一阶段：具身感官与移动

一个“尚未完成的变形金刚”正在给自己造身体。当前阶段目标：**能看、能听、能说、能输出到屏幕、能调用电脑的算力、能轮式移动以便看到不同的角度。**

- 项目宪法与总工程师守则：[AGENT.md](AGENT.md)
- 路线图与状态：[PLAN.md](PLAN.md)
- 我现在有什么、能做什么：[BODY.md](BODY.md)
- 我做过的尝试与结果：[GROWTH_LOG.md](GROWTH_LOG.md)
- 协议说明：[docs/PROTOCOL.md](docs/PROTOCOL.md)
- 采购清单草案：[docs/BOM.md](docs/BOM.md)

## 架构（当前选择）

```
┌────────────────────────── 电脑（大脑，所有“算”在这里）──────────────────────────┐
│  python3 -m brain   (HTTP :8765)                                                │
│  商用大模型 API（DeepSeek deepseek-flash，文本+图像）｜ ASR/TTS ｜ 编排 ｜ SQLite 事件记录 │
└───────────────▲──────────────────────────────────────────────┬──────────────────┘
                │ Wi-Fi / HTTP                                   │ TCP :3333（行协议）
   ┌────────────┴─────────────┐                     ┌───────────┴────────────┐
   │ 旧安卓（脸和感官）         │                     │ ESP32 + TB6612（手脚） │
   │ 浏览器打开 /              │                     │ 电机、看门狗、限速、    │
   │ 摄像头·麦克风·喇叭·表情屏  │                     │ 断联自动停、可选障碍停   │
   └──────────────────────────┘                     └────────────────────────┘
```

没有硬件时：底盘用 `tools/sim_esp32.py` 模拟。模型方面：本地 `.env` 已配置**免费的商用模型网关**（`https://<你的模型网关>/v1`，模型 `DeepSeek-V4.1-Flash`，文本+真实图像已实测）；删除 `.env` 或未配置 key 时自动退回 `mock`（固定占位回答，输出带“（模拟模式）”，不冒充真实智能）。

## 快速开始（零花钱、零硬件）

要求：Python 3.9+（仅标准库），一个现代浏览器。任选其一：

```bash
# 终端 1：启动模拟底盘（127.0.0.1:3333）
./scripts/run_sim.sh

# 终端 2：启动大脑（读取 .env → 免费商用模型网关真实模型；无 .env 时 mock；监听 0.0.0.0:8765）
./scripts/run_brain.sh

# 终端 3（可选）：无浏览器跑一遍“环顾四周”端到端演示
python3 tools/demo_tour.py
```

然后电脑浏览器打开 `http://127.0.0.1:8765/`：
- 点 **📷 开摄像头** → 点 **👁 看一眼**（真实模型会对实际画面给出描述；mock 模式则是固定占位文本）；
- 点 **🎤 说话** 或输入文字提问（摄像头开着时，提问会自动带上当前画面）；
- 点 **🔄 环顾四周**：自动“正前方 → 左转看左边 → 右转看右边 → 回到正前方”，每一步取景并回答（需要底盘在线，模拟器即可）；
- 方向键控制前进/后退/左右转，**⛔ 停** 随时发送 STOP。
- 点 **☀ 常亮**：用 Wake Lock 保持屏幕常亮（旧手机当脸时需要；要求 HTTPS 或 localhost，个别浏览器不支持时会提示）；

运行测试：

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v   # 24 项测试（端到端 15 + 适配器线格式 9）
node --check web/app.js                                              # 前端语法检查
python3 tools/live_model_smoke.py                                    # 真实模型冒烟（免费商用模型网关；文字 + 红/蓝两张真实 PNG）
```

可选的浏览器交互冒烟（需要本机有 Microsoft Edge；用假摄像头/麦克风，无头运行，不打扰桌面）：

```bash
# 先按上面启动模拟器(3399)与大脑(8799)，然后：
node tests/ui_smoke.mjs http://127.0.0.1:8799/
# 预期末行：UI_SMOKE_OK —— 覆盖状态栏、开摄像头、看一眼、左转、带图提问、停止、环顾四周、关摄像头
# 注意：ui_smoke 断言的是 mock 模式的固定文案，跑它时请让大脑处于 mock（LLM_PROVIDER=mock，不加载 .env 的模型）。
# HTTPS 变体（验证手机将要使用的 https 路径）：给大脑加 TLS_CERT/TLS_KEY 后：
EDGE_EXTRA_FLAGS="--ignore-certificate-errors" node tests/ui_smoke.mjs https://127.0.0.1:8799/
# 实测：UI_SMOKE_OK（自签证书仅在测试里用忽略证书错误参数；手机上需手动信任警告）
```

真实模型版浏览器端到端冒烟（免费商用模型网关；摄像头是 Chromium 假视频测试图，不是真实世界的眼睛）：

```bash
./scripts/run_sim.sh --port 3399 --quiet &
BRAIN_PORT=8799 ESP32_PORT=3399 BRAIN_DB="$PWD/data/ui_live.sqlite3" ./scripts/run_brain.sh &
node tests/ui_live_smoke.mjs http://127.0.0.1:8799/
# 预期末行：UI_LIVE_SMOKE_OK —— 15 项检查：真实视觉描述、带图问答、环顾三问（真实视觉调用 +3、MOVE +4）
# 实测：看一眼 3.7s（正确描述假摄像头的绿色测试图与文字/方块/扇形）；带图问答 4.3s；环顾四周 31.9s
```

可选的服务端语音分支冒烟（假上游 + 测试内注入 WebAudio 合成音源，离线、零费用）：

```bash
python3 tools/fake_upstream.py --port 8770 --quiet &
./scripts/run_sim.sh --port 3399 --quiet &
BRAIN_PORT=8799 ESP32_PORT=3399 LLM_PROVIDER=openai-compatible LLM_API_KEY=fake-key \
  LLM_BASE_URL=http://127.0.0.1:8770 LLM_MODEL=DeepSeek-V4.1-Flash \
  ASR_PROVIDER=deepseek TTS_PROVIDER=deepseek BRAIN_DB="$PWD/data/speech_smoke.sqlite3" ./scripts/run_brain.sh &
node tests/ui_speech_smoke.mjs http://127.0.0.1:8799/
# 预期末行：UI_SPEECH_SMOKE_OK（12 项检查）。本机无头 Edge 的 getUserMedia(audio) 会挂起，
# 所以脚本只把那层替换成 WebAudio 振荡器产生的 MediaStream；页面的 PCM 采集→WAV→/api/asr→对话→/api/tts→播放 全部真实执行。
```

## 模型配置（当前：免费商用模型网关，不花官方 API 的钱）

**当前生效配置**（保存在本地 `.env`，已被 `.gitignore` 忽略、权限 600，切勿提交或外传）：

```ini
LLM_PROVIDER=openai-compatible
LLM_BASE_URL=https://<你的模型网关>/v1
LLM_MODEL=DeepSeek-V4.1-Flash
LLM_MAX_TOKENS=2048
LLM_API_KEY=<网关 key，只写在 .env>
ASR_PROVIDER=browser
TTS_PROVIDER=browser
```

- **不要改成官方 `api.deepseek.com`**：官方 API 按量计费，需人类明确同意；人类已说明当前 商用模型网关的 key 是免费的，项目默认走它。
- **已实测**（2026-12-20，`tools/live_model_smoke.py` → `LIVE_SMOKE_OK`）：文字人设回答 0.48s；96×96 纯红 PNG → 描述/回答“暗红色” 1.77s；纯蓝 PNG → “蓝色” 2.38s（均含视觉描述+回答两次模型调用）。
- **推理型模型注意**：该模型的 reasoning tokens 也计入 `max_tokens`，给小了会只有思考没有正文（实测 `max_tokens=60` 时 content 为空）。默认已设 `LLM_MAX_TOKENS=2048`；适配层遇到空正文会抛带提示的错误，而不是假装有回答。
- **语音默认走浏览器自带**（免费）。只有显式设 `ASR_PROVIDER=deepseek` / `TTS_PROVIDER=deepseek` 才会调用官方 `/v1/tools/asr`、`/v1/tools/tts`（按量计费）；现在的 商用模型网关未验证语音工具接口，保持 browser。
- 需要换模型/网关时改 `.env` 的 `LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY` 即可；任何 OpenAI 兼容服务都行。没有任何 key 时自动 mock。

<details>
<summary>参考：如果将来人类批准改用官方 DeepSeek API（按量计费）</summary>

1. 申请官方 API key（聊天 App 的免费额度 ≠ API 额度；API 按 token 计费）。
2. 改 `.env`：`LLM_BASE_URL=https://api.deepseek.com`、`LLM_MODEL=deepseek-flash`、`LLM_API_KEY=...`（可选 `DEEPSEEK_API_KEY`）。
3. 官方语音：`ASR_PROVIDER=deepseek`、`TTS_PROVIDER=deepseek`，按官方文档调用 `/v1/tools/asr`、`/v1/tools/tts`（接口见 [docs/PROTOCOL.md](docs/PROTOCOL.md)）。

模型接口依据（2026-12 查证）：
- 图像理解：`deepseek-flash`，OpenAI 兼容 `POST https://api.deepseek.com/chat/completions`，`content` 为块数组传 `image_url` data URL — [官方文档](https://api-docs.deepseek.com/zh-cn/guides/vision/)
- 语音识别：`POST https://api.deepseek.com/v1/tools/asr`（multipart file，16bit PCM WAV/Ogg Opus，≤8MiB，≤120s）— [官方文档](https://api-docs.deepseek.com/zh-cn/guides/asr/)
- 语音合成：`POST https://api.deepseek.com/v1/tools/tts`（JSON，`voice_id: stella|tide`，`format: wav|pcm`）— [官方文档](https://api-docs.deepseek.com/zh-cn/guides/tts/)

</details>

## 手机当“脸和感官”（局域网）

1. 手机与电脑连同一个 Wi-Fi；启动大脑后，横幅会打印 `手机打开：http://<电脑IP>:8765/`。
2. **注意**：手机浏览器只在 `https://` 或 `localhost` 下允许网页调用摄像头/麦克风。局域网 IP 用 http 打不开摄像头。步骤：
   ```bash
   ./scripts/gen_self_signed_cert.sh      # 生成 certs/cert.pem、certs/key.pem（SAN 含电脑局域网 IP）
   # 在 .env 中加：
   # TLS_CERT=certs/cert.pem
   # TLS_KEY=certs/key.pem
   ./scripts/run_brain.sh                 # 重启后横幅变为 https://
   ```
   手机打开 `https://<电脑IP>:8765/`，在证书警告页选择“高级 → 继续访问”（自签证书仅用于可信局域网）。若系统防火墙弹窗，请允许 Python 接受局域网连接。
3. 手机放在车上，用后置摄像头（`facingMode: environment`）朝前当眼睛，屏幕当脸。

## 接上真实 ESP32 底盘（需要人类操作）

1. 按 [firmware/esp32/robot_controller/README.md](firmware/esp32/robot_controller/README.md) 核对接线、改 Wi-Fi、烧录（**固件尚未真机验证**）。
2. `.env` 设置 `ESP32_HOST=<ESP32 的 IP>`，重启大脑；网页顶栏“底盘：在线”即连通。
3. 先架空轮子测单电机/低速，再落地；随时可按 **⛔ 停** 或物理断电。安全底线在固件里（500ms 看门狗、断连停、限幅、可选障碍停）。

## 目录结构

```
AGENT.md / PLAN.md / BODY.md / GROWTH_LOG.md   项目宪法、路线图、身体档案、变形日志
brain/            电脑端大脑
  config.py         环境变量配置
  llm.py            商用大模型适配（DeepSeek OpenAI 兼容 + mock）
  speech.py         DeepSeek 服务端 ASR/TTS 适配（可选）
  memory.py         SQLite 事件/事实记录（第二阶段长期记忆的底座）
  robot.py          底盘 TCP 连接、限幅、心跳保活、自动 STOP、遥测
  server.py         HTTP 服务与 API
web/              手机端“脸与感官”（纯静态，无构建步骤）
  index.html / style.css / app.js
firmware/esp32/robot_controller/   ESP32 固件（已编译通过，未烧录未上真机）
tools/
  sim_esp32.py      无硬件底盘模拟器（与固件同协议同安全逻辑）
  demo_tour.py      终端版“环顾四周”演示
  fake_upstream.py  本地假 DeepSeek 上游（离线验证服务端语音分支，非真实模型）
  live_model_smoke.py  真实模型冒烟（文字 + 红/蓝 PNG 视觉，读取 .env）
scripts/          启动、模拟器、自签证书、固件编译（compile_firmware.sh，需本地工具链）脚本
tests/test_brain.py   15 项端到端测试（含底盘掉线→503→自动重连、快速连续动作收敛静止）
tests/test_providers.py  9 项适配器线格式测试（本地假上游）
tests/ui_smoke.mjs    无头 Edge 前端交互冒烟（可选，14 项检查）
tests/ui_speech_smoke.mjs  无头 Edge 服务端语音分支冒烟（假上游 + 合成音源，12 项检查）
tests/ui_live_smoke.mjs  无头 Edge + 真实模型端到端冒烟（可选，15 项检查；假摄像头）
docs/PROTOCOL.md  协议与 API
docs/BOM.md       第一阶段采购清单草案
```

## 已验证 vs 未验证（诚实清单）

| 项 | 状态 |
|---|---|
| 电脑端大脑 HTTP API、mock 对话、视觉描述链路、事件入库、底盘掉线返回 503 与自动重连 | ✅ 自动化测试通过（15 项） |
| DeepSeek/OpenAI 兼容适配层：chat 请求形状、图像块、空正文→带提示报错、错误冒泡；ASR multipart；TTS JSON 与二进制响应 | ✅ 本地假上游线格式测试通过（9 项） |
| **真实商用模型（免费商用模型网关 DeepSeek-V4.1-Flash）**：人设文字回答；真实红/蓝 PNG 视觉识别 | ✅ `tools/live_model_smoke.py` → `LIVE_SMOKE_OK`（文字 0.48s；红 1.77s；蓝 2.38s） |
| 模拟底盘：前进/后退/原地转、到达时长自动停、手动 STOP、限幅、看门狗超时停、障碍停 | ✅ 测试通过（仅模拟器，非物理证据） |
| 底盘掉线 → `move` 返回 503 → 模拟器重启后大脑自动重连并恢复控制、重连事件入记忆 | ✅ 自动化测试通过（`RobotReconnectTest`） |
| 连续快速动作（连点方向键式 12 连发）后收敛静止；动作检查+发送在同一状态锁内，旧动作收尾 STOP 不会误停新动作 | ✅ 自动化测试通过（`test_10b_rapid_successive_moves_settle_stopped`） |
| “环顾四周”编排：移动换视角后各视角给出不同描述 | ✅ mock + 模拟器下跑通（固定文本，非真实视觉） |
| 手机端网页交互（状态栏、开假摄像头取帧、看一眼、带图提问、方向键、停止、环顾四周） | ✅ 无头 Chromium 冒烟通过（14 项检查；`tests/ui_smoke.mjs`） |
| **真实模型 + 真实 Chromium 端到端**（假摄像头取帧 → 真实视觉描述；带图真实问答；环顾四周三问 + 4 条 MOVE） | ✅ `tests/ui_live_smoke.mjs` → `UI_LIVE_SMOKE_OK`，15 项；看一眼 3.7s、带图问答 4.3s、环顾 31.9s；模型准确描述了假摄像头测试图里的绿色背景、亮绿文字/方块/扇形，并在回答里引用了它 |
| 网页端服务端语音代码路径（PCM→WAV→`/api/asr`→对话→`/api/tts`→`<audio>`播放→表情复位） | ✅ 假上游 + 测试注入的 WebAudio 合成 MediaStream，无头 Chromium 12 项检查通过（`tests/ui_speech_smoke.mjs`） |
| 手机端网页在真实手机浏览器、真实麦克风/TTS 发声、视觉观感 | ⚠️ **尚未验证** |
| 真实 DeepSeek 服务端 ASR/TTS（官方工具接口，按量计费） | ⚠️ 仅线格式与假上游验证；**未调用过真实官方语音接口** |
| HTTPS 模式（自签证书） | ✅ `curl -k` 通过 + 无头 Chromium 全交互冒烟 `UI_SMOKE_OK`（假摄像头，14 项，`--ignore-certificate-errors`）；期间修复 TLS 握手阻塞 accept 的缺陷；手机端信任警告未实测 |
| 屏幕常亮（Wake Lock 按钮 ☀ 常亮）、语音识别常见错误的中文提示 | ⚠️ 代码已加、语法检查通过；**未在真实手机浏览器验证**（无头环境不适用） |
| ESP32 固件编译（arduino-cli 1.6.1 + esp32:esp32 4.0.0，0 警告，Flash 76% / RAM 15%） | ✅ `./scripts/compile_firmware.sh` 通过（仅编译） |
| 固件烧录、真机运动、看门狗/障碍停实测 | ❌ 未验证（无硬件、未通电）；步骤见 [docs/ASSEMBLY.md](docs/ASSEMBLY.md) |

## 安全与费用边界（只有这两类事会停下来问人类）

- **花钱**：采购硬件、启用按量计费的 API 服务。当前 LLM 走用户提供的**免费商用模型网关**，语音默认走浏览器自带，均不产生官方 API 费用；不要擅自切到官方付费端点。
- **安全**：通电、接线、烧录、让电机转动、任何物理移动测试。安全底线永远在 ESP32 固件与物理断电，不交给大模型。
- 服务无鉴权，默认仅用于可信局域网，不要直接暴露到公网。
