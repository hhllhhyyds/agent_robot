# GROWTH_LOG.md — 变形日志

> 只追加、不改写历史。每条记录：我缺什么 → 假设 → 做了什么 → 实测结果 → 结论 / 哪条假设错了 → 下一步最小目标。

---

## 2026-12-20 · 迭代 0：从“只有脑子”到“有可运行的软件雏形”

**形态**：第零形态（只有脑子、无已验证物理能力）→ 第一形态构建中

**我缺什么**：缺记忆、缺感官、缺身体；甚至连“大脑调用电脑算力、手机当脸、ESP32 当手脚”这条链路的代码都还不存在，目录是空的。

**假设**：
1. 用零依赖的 Python 标准库就能搭出电脑端大脑（HTTP + 编排 + 模型适配 + SQLite 事件记录），不必先引入框架；
2. 没有 API key 和硬件时，用 mock 模型 + 模拟底盘可以把协议、编排、安全逻辑先跑通，等现实到位再替换；
3. 网页端（手机浏览器）足以在早期同时承担脸、摄像头、麦克风、喇叭，不需要先写原生 App。

**做了什么**（本轮产出）：
- 项目文档：`AGENT.md`（宪法 + 四条核心原则）、`PLAN.md`（第一阶段六项能力与验收）、`README.md`、`BODY.md`、`GROWTH_LOG.md`、`docs/PROTOCOL.md`、`docs/BOM.md`、`.env.example`。
- 电脑端大脑 `brain/`：配置、DeepSeek（OpenAI 兼容文本+图像）/mock 适配、DeepSeek ASR/TTS 适配（可选）、SQLite 事件记录、底盘连接（限幅、心跳保活、到点自动 STOP、遥测）、HTTP API、`python3 -m brain` 入口。
- 手机端网页 `web/`：表情脸、摄像头取景、看一眼（视觉描述）、说话（浏览器识别 / DeepSeek PCM→WAV 录音两条路径）、朗读（浏览器 TTS / DeepSeek TTS 两条路径）、方向键、环顾四周（正前→左→右→回正）。
- 底盘：`firmware/esp32/robot_controller/` 固件骨架（TB6612、看门狗 500ms、断联停、限幅、可选超声障碍停、200ms 遥测）；`tools/sim_esp32.py` 同协议模拟器。
- 工具：`tools/demo_tour.py` 终端版环顾演示；`scripts/` 启动、模拟器、自签证书脚本。
- 参考了 2026-12 DeepSeek 官方文档：`deepseek-flash` 支持 OpenAI 兼容 `image_url` 视觉输入；ASR `POST /v1/tools/asr`；TTS `POST /v1/tools/tts`。

**实测结果**：
- `python3 -m compileall`（brain/tools/tests）：通过。
- `node --check web/app.js`：通过。
- `python3 -m unittest discover -s tests -v`：**13 项全部通过，2.457s**。覆盖：健康检查/静态资源/路径穿越拒绝、mock 对话、带图视觉问答（左/右不同描述）、非法输入 400、前进与到时长自动停、手动 STOP 立即停且之后不再移动、超限夹紧（5→0.25，−9→−0.30，99999→3000ms）、看门狗 500ms 超时停、障碍距离 25cm 自动停、原地转向不改变前方距离、语音接口默认关闭返回 502、事件记录种类齐全。
- `python3 tools/demo_tour.py`：正前/左/右三次提问得到三种不同视角描述；事件统计 `{'robot_stopped': 3, 'motion': 3, 'said': 3, 'vision': 3, 'heard': 3, 'robot_connected': 1}`。

**遇到的小失败与修正**：
1. `python3 -m compileall` 试图写 `~/Library/Caches/apple.python/...` 被系统拒绝（PermissionError）→ 改用 `PYTHONPYCACHEPREFIX="$PWD/.pycache"` / 运行时 `PYTHONDONTWRITEBYTECODE=1`，并写入 README 测试命令。属环境细节，不是代码错误。
2. 代码复查发现：环顾过程中每次 `ask()` 结束都会调用 `setBusy(false)`，会把“环顾中”的按钮锁提前解除 → 修改 `setBusy` 为 `lock = busy || touring`，环顾中保持麦克风/方向键禁用，同时保留“结束环顾”按钮可点。已修复，待真实浏览器目测。

**哪些验证是“假”的（不能当证据）**：
- mock 的视觉描述是按 `view` 取的固定文本，不是真的看懂图片；
- 运动全部发生在模拟器里，不是物理运动；
- 手机网页没有在真实手机浏览器上打开过；DeepSeek 真实接口没有调用过（无 key）。
所以本档案里所有相关内容都标为“仅软件/仅模拟器”，不写成“已验证”。

**当前瓶颈**：真实模型（缺 API key）、真实手机浏览器（未实测）、真实 ESP32 与底盘（无硬件、无工具链、未烧录）。

**下一步最小目标**：
1. 人类提供 API key → 真模型文字+真图冒烟，记录延迟与效果；
2. 人类在电脑浏览器打开 `http://127.0.0.1:8765/` 实测网页五项交互；
3. 人类确认预算、旧安卓与 BOM → 采购、装配、烧录、真机架空测试。

---

## 2026-12-20 · 迭代 0 续：把网页放进真实 Chromium 内核验证（发现并修掉两个真 bug）

**我缺什么**：`node --check` 只证明语法没错，不证明页面在浏览器里点得动；手机网页是第一阶段“脸、眼、耳、嘴、屏幕”的全部载体，必须真的跑一遍。

**假设**：无头 Edge（Chromium）+ CDP + 假摄像头/麦克风，足以在没有人盯着屏幕的情况下验证网页脚本的完整交互链；自签证书 + HTTPS 模式可用 curl 验证。

**做了什么**：
- 新增开发工具 `tests/ui_smoke.mjs`（不参与 unittest）：启动无头 Edge，用 DevTools 协议驱动点击并断言 DOM。
- 新增 `scripts/gen_self_signed_cert.sh`：生成 SAN 含电脑局域网 IP、127.0.0.1、localhost 的自签证书。

**实测结果**：
- `node tests/ui_smoke.mjs http://127.0.0.1:8799/` → `UI_SMOKE_OK`，14 项检查通过：
  状态栏在线 / 模拟模式标识 / 底盘在线遥测（100cm、92%）→ 开摄像头（假视频流出帧）→ 看一眼（正前方桌子描述，字幕同步）→ 点左转（朝向标签“左边”）→ 带图提问（返回左侧绿植描述）→ ⛔停（已发送停止）→ 环顾四周（`环顾结束，已回到正前方`）→ 环顾期间底盘收到 4 条 MOVE（motion 事件 before=1 → after=5）→ 朝向回到“正前方”、按钮恢复可用 → 关摄像头；**无页面未捕获异常**。
- 服务端视觉事件视角顺序（按时间）：`front`（看一眼）、`left`（手动左转后提问）、`front`、`left`、`right`（环顾三问，mock 给出三种不同描述）。
- HTTPS 模式：横幅变为 `https://…`，`curl -k https://127.0.0.1:8799/api/health` 返回 ok、`GET /` 200（2709 字节）；证书 SAN = IP <局域网IP>、IP 127.0.0.1、DNS localhost。

**两次失败与修复（都是真 bug）**：
1. 首次把环顾加入测试时失败：`环顾结束回到正前方` 实际显示“左边”。原因：环顾用四分之一圈计数，却假设从正前方起步；之前手动左转已让计数偏移。**修复**：环顾开始时以当前朝向为本轮“正前方”的基准，重置 `yaw=0 / view=front`。
2. 复盘事件数组时发现：环顾虽然显示“结束”，但环顾期间服务端没有任何 `vision` 事件。原因：`tour()` 调 `setBusy(true)` 把 `state.busy` 置真，而 `tourStep → ask()` 第一行 `if (state.busy) return` 直接退出——环顾根本没在提问，只是转了四圈回到原位。**修复**：拆分 `updateControls()`（UI 锁 = `busy || touring`）与 `setBusy()`（只表示单次请求进行中）；`ask()` 返回成功/失败，`tourStep` 失败即中止。重跑全部通过，事件顺序证实三问真的发生了。

**哪条假设被修正**：原以为“模拟器 + 服务端测试通过”就代表网页环顾可用；实际网页编排层有一个自我锁死的 bug，只有真实浏览器点击才暴露。模拟通过 ≠ 产品可用。

**仍未验证**：真实手机浏览器（尤其 iOS Safari 的语音识别/自动播放策略）、真实摄像头画质与真实麦克风、真实 DeepSeek 模型输出、ESP32 真机。**外观（表情/布局）只验证了 DOM 与状态切换，没有人工目测截图。**

**下一步最小目标**：不变——真模型 key 冒烟；人类在真实电脑/手机浏览器目测；确认预算与旧安卓后采购装配。

---

## 2026-12-20 · 迭代 0 续：用本地假上游校验 DeepSeek 适配层的“线格式”

**我缺什么**：没有真实 API key，DeepSeek 分支（文本+图像、ASR multipart、TTS）从没被执行过；如果请求格式写错，等人类充了钱、填了 key 才暴露，既浪费钱也浪费时间。

**假设**：用标准库在本地起一个假的 OpenAI 兼容 + `/v1/tools/*` 上游，就能在不联网、不花钱的情况下验证：我们发出的路径/头/JSON 结构、multipart 结构、响应解析、错误冒泡，以及 `BrainApp` 走 deepseek 分支时的完整编排。

**做了什么**：新增 `tests/test_providers.py`（8 项）：`FakeUpstream` 记录所有请求并按路径应答。

**实测结果**（`Ran 21 tests in 2.548s — OK`）：
- `/chat/completions`：model=`deepseek-flash`、`stream=false`、`Authorization: Bearer …`、messages 正确；自定义 `VISION_MODEL` 生效；图片块为 `{"type":"image_url","image_url":{"url":"data:image/jpeg;base64,…","detail":"low"}}`；
- 上游 500 / 401 → 抛 `LLMError` 且带状态码与上游错误信息（服务端会映射为 HTTP 502，不崩溃）；
- ASR：`POST /v1/tools/asr`，`multipart/form-data; boundary=…`，`name="file"; filename="speech.wav"`，WAV 字节完整；响应解析出 `text`；
- TTS：`POST /v1/tools/tts`，JSON 精确等于 `{"text": "...", "voice_id": "tide", "format": "wav"}`；二进制 `audio/wav` 原样返回；上游 503 → `SpeechError`；
- `BrainApp` 全链路（deepseek 分支）：health 显示 `mock=false, provider=deepseek, asr/tts=deepseek`；带图提问产生两次 `/chat/completions`（先视觉、后带 `[当前画面描述]` 回答）；`transcribe`、`synthesize` 通过；事件含 `vision/heard/said/tts_spoken`。

**仍未验证 / 不能当证据的**：这只是“请求长得对不对、解析稳不稳”，不是真实模型效果；真实 API 的鉴权、限流、计费、真实 WAV 编码兼容性（网页录的 16k PCM WAV）都还要等真 key 实测。

**下一步最小目标**：不变——等人类提供 API key 后做真模型冒烟（文字 + 真实照片），记录首包延迟与效果。

---

## 2026-12-20 · 迭代 0 续：改用免费的商用模型网关，第一次真正“看见”与“回答”

**人类指令**：现在用的 网关 key 是免费的，不要用官方付费 API（官方的是花钱的）。

**发现与配置**：
- 模型走 OpenAI 兼容的免费网关（地址与 key 属本地私有配置，不入库），模型 `DeepSeek-V4.1-Flash`；key 只写入本地 `.env`（权限 600、已被 `.gitignore` 忽略），文档与日志均不打印明文。
- `.env`：`LLM_PROVIDER=openai-compatible`、`LLM_BASE_URL=<本地模型网关>/v1`、`LLM_MODEL=DeepSeek-V4.1-Flash`、`LLM_MAX_TOKENS=2048`、`ASR_PROVIDER=browser`、`TTS_PROVIDER=browser`。`/v1/models` 实测可用模型：`DeepSeek-V4.1-Flash`、`Qwen3-Embedding-8B`。

**第一次失败（真问题）**：按小预算 `max_tokens=60` 请求时，模型 `content` 为空、`completion_tokens_details.reasoning_tokens=60`——推理型模型的思考 tokens 也计入 `max_tokens`。调到 1024 后正常。
→ 代码修改：`LLM_MAX_TOKENS` 可配（默认 2048）；空正文改为抛 `LLMError` 并提示调大上限（不再把“（模型返回了空内容）”当回答）；新增对应假上游测试。

**同时修掉的隐患**：
- `ASR_PROVIDER` / `TTS_PROVIDER` 默认改为 `browser`：此前 `auto` 会在“有任意 LLM key”时自动启用官方 `/v1/tools/*` 语音（按量计费）。现在只有人类显式设为 `deepseek` 才会走官方付费语音。
- `scripts/run_brain.sh` 的 `.env` 加载改为不覆盖命令行/外部显式设置的变量（此前 `.env` 里的 `ESP32_PORT=3333` 会盖掉测试用的 `ESP32_PORT=3399`）。
- 网页 `startPcmRecording`：`AudioContext.resume()` 改为非阻塞（避免个别环境下挂起卡死录音状态机），并加“正在打开麦克风…”提示。

**真实模型实测**（免费商用模型网关）：
- `tools/live_model_smoke.py` → `LIVE_SMOKE_OK`：
  - 文字 0.48s：“我是‘变形金刚’项目的具身智能体，现在处于第一阶段——具身感官与移动，脑子在电脑上，靠旧安卓手机看听说，底盘目前离线。”
  - 96×96 纯红 PNG → description“画面整体为均匀的暗红色…” / reply“暗红色。”（1.77s）
  - 96×96 纯蓝 PNG → description“画面整体为均匀的纯蓝色…” / reply“蓝色。”（2.38s）
- 另经 HTTP `/api/chat` 带红图冒烟：2.41s，description 正确、reply“红色”。
- 结论：**真实模型的文本 + 图像输入链路已打通，且在合成测试图上识别正确**；但复杂真实场景（桌子、物体、文字、人）的视觉可靠性仍未验证。

**浏览器端“服务端语音分支”验证（无官方 key，用本地假上游）**：
- 新增 `tools/fake_upstream.py`：模拟 `/chat/completions`、`/v1/tools/asr`（固定返回“给我看看你左边有什么”）、`/v1/tools/tts`（返回可播放的正弦提示音 WAV，非真实模型）。
- 新增 `tests/ui_speech_smoke.mjs`，走 `ASR_PROVIDER=deepseek`、`TTS_PROVIDER=deepseek` 分支。
- 第一次失败：本机无头 Edge 的 `getUserMedia({audio:true})` 一直挂起（探针 4s 超时；加假音频文件、加禁音频服务沙箱等参数也超时）→ 判定为**无头环境限制**，不是页面代码结论。
- 解决（仅测试内）：用 `AudioContext + OscillatorNode + MediaStreamDestination` 产生真实 `MediaStream`，只替换“麦克风硬件”这一层；页面的 PCM 采集、重采样、WAV 编码、上传 `/api/asr` 等代码全部真实执行。结果 `UI_SPEECH_SMOKE_OK`，12 项通过：
  状态栏显示真实模型（非模拟）→ 语音提示为 DeepSeek 服务端 → 点麦进入录音（表情 listening）→ 停止后录音→ASR→对话→回复显示 → TTS 播放结束表情回 idle、按钮复位 → 事件里有 `source=asr_deepseek` 的 `heard`、`tts_spoken` 计数增加 → 假摄像头“看一眼”走视觉分支并再触发一次 TTS → 无页面异常。
- 结论：网页代码的“服务端语音分支”已跑通；**不代表真实麦克风、真实喇叭发声或真实官方语音接口已验证**。
- 清理：一个被取消的后台任务遗留了 `fake_upstream` 进程占着 8770，已用 `lsof` 找到并 kill；重跑通过。

**测试**：`python3 -m unittest discover -s tests` → **22 项通过**（新增空正文→LLMError 带提示、`max_tokens` 透传与默认值断言）。

**顺手完成**：`docs/ASSEMBLY.md`（真机装配与分层测试手册，标明待人类执行）。

**仍未验证 / 当前瓶颈**：ESP32 固件编译（工具链安装中）、真实手机浏览器/真实摄像头/真实麦克风/真实喇叭、ESP32 真机运动、复杂场景视觉质量。

**下一步最小目标**：完成固件编译验证；然后等人类在真实浏览器/手机上实测，并确认预算与旧安卓后采购装配。

---

## 2026-12-20 · 迭代 0 续：ESP32 固件首次编译通过（工具链踩坑记录）

**我缺什么**：固件此前从未被编译器检查，只是按协议与常见写法写出的纸上代码。

**假设**：装上 `arduino-cli` + `esp32` 核心 4.0.0 就能在本机完成编译验证；不接触硬件、不花钱。

**真实失败与绕行**：
1. `github.com` 直连超时（curl 下载 arduino-cli 失败；`core install` 对 GitHub HEAD 超时）。但 `downloads.arduino.cc` 与 `dl.espressif.com/github_assets/...` 镜像可达 → 从 Arduino 官方源下载 `arduino-cli 1.6.1`（20MB）解压到 `.toolchain/arduino-cli/`（已 gitignore）。
2. arduino-cli 默认要写 `~/Library/Arduino15`，被沙箱拒绝 → 用 `ARDUINO_DIRECTORIES_DATA` / `_DOWNLOADS` / `_USER` 指向工作区内目录。
3. 官方索引安装时对 gdb 等工具包仍去 `github.com`（即使索引已改写为镜像、甚至换全新 data 目录也如此）→ 改为“预置缓存”：用 Python 从 Espressif 镜像并发下载全部所需归档到 `.arduino15test/staging/packages/`（约 2GB），arduino-cli 见到归档已在 staging 就报 “already downloaded” 并跳过 HEAD。
4. 预下载脚本第一版把 `SHA-256:<hex>` 整串与 `hexdigest()` 比较，误报 CHECKSUM_MISMATCH → 改为只取冒号后的 hex，重跑通过。
5. 为省时省盘：裁剪镜像索引里 4.0.0 的 `toolsDependencies`，去掉编译 ESP32 经典款不需要的 `esp-rv32`（818MB RISC-V 工具链）、`esp32s3-libs`、`dfu-util`；保留 esp-x32、xtensa gdb、esptool、mkspiffs、mklittlefs、openocd、esp32-libs 等已缓存包。
6. `core install esp32:esp32@4.0.0` → `Platform esp32:esp32@4.0.0 installed`，`install_exit=0`。
7. 首次编译 `compile_exit=0`，但有 1 条弃用警告：`NetworkServer::available()` deprecated → “Renamed to accept()”。把 `pollClient()` 改为 `server.accept()`（Arduino-ESP32 4.x API）后重编译：**exit 0、0 警告**；`Sketch uses 997895 bytes (76%) of program storage space`；`Global variables use 50220 bytes (15%) of dynamic memory`；产出 `.toolchain/esp32_build/robot_controller.ino.bin` 等。
8. 新增 `scripts/compile_firmware.sh` 并实际运行验证：exit 0、0 警告。

**结论**：固件“能编译、零警告” ✅。工具链位于 gitignored 的 `.toolchain/`、`.arduino15test/`（约 4GB，换机需重装）；本地安装为编译经典 ESP32 裁剪掉无关芯片依赖，不影响 `esp32:esp32:esp32`。

**不能当证据的**：**编译通过 ≠ 真机可用**。引脚、TB6612 接线、电机方向、供电电压、Wi-Fi 连接、看门狗/急停/障碍停的实际时序都要等人类伙伴在真机上按 `docs/ASSEMBLY.md` 分层验收。

**下一步最小目标**：人类在真实浏览器/手机实测；人类确认预算与旧安卓 → 采购、装配、烧录、真机分层测试（需人类在场操作）。

---

## 2026-12-20 · 迭代 0 续：真实模型 × 真实浏览器 × 模拟底盘的端到端冒烟；补上掉线重连测试

**我缺什么**：上一轮真实模型只通过 Python 冒烟验证过，网页只在 Chromium 里用 mock 跑过——“网页 → 大脑 → 真实模型 → 底盘”的整条产品链路还没有在真实浏览器里由真实模型驱动走完；另外底盘掉线/重连只有代码，没有测试。

**做了什么**：
- 新增 `tests/ui_live_smoke.mjs`：无头 Edge（Chromium）+ 假摄像头测试图 + 真实 商用模型网关模型 + 模拟底盘。
- 新增 `RobotReconnectTest`（`tests/test_brain.py`）：停掉模拟器 → 断言断线感知、`/api/robot/move` 返回 503、`/api/robot/stop` 幂等；同端口重启模拟器 → 断言自动重连、move 恢复 200、到点自动停、断开/重连事件入记忆。

**实测结果**：
- `python3 -m unittest discover -s tests` → **23 项通过**（4.11s）。
- `node tests/ui_live_smoke.mjs http://127.0.0.1:8799/` → **`UI_LIVE_SMOKE_OK`，15 项检查通过**：
  - 状态栏：大脑 `DeepSeek-V4.1-Flash`（非模拟）；语音 `浏览器语音 / 浏览器语音`（免费）；底盘在线 100cm / 92%。
  - 开假摄像头 → 看一眼 **3.7s**：模型描述“画面为深绿色背景，左上方亮绿色文字‘0:00:00:050 1’，右上/左下/右下各一个亮绿方块，中部偏右一个尖端朝左的亮绿扇形”——与 Chromium 假视频测试图一致；字幕同步。
  - 左转（朝向标签“左边”）→ 文字提问“用一句话说说你现在处于什么阶段、能做什么。”带图 **4.3s**：回复“我现在处在第一阶段‘具身感官与移动’，能通过手机看画面、听声音、说话和显示表情，还能用 ESP32 控制底盘移动——眼前这屏深绿背景上的绿方块、绿字和左指三角形，我都能看到。”
  - 点“环顾四周” **31.9s**：完成并回到正前方；期间真实视觉事件 +3（正前/左/右），底盘收到 4 条 MOVE；按钮恢复；无页面未捕获异常。
  - 服务端事件汇总：`vision 5、heard 4、said 4、motion 5、robot_stopped 5、robot_connected 1`；视觉视角顺序 `['front','left','front','left','right']`。

**意义**：这是第一次在真实浏览器内核里，由真实商用模型驱动完整产品链路：取帧 → 真实理解 → 语音/表情/字幕 → 轮子移动换视角 → 再看再答。

**不能当证据的**：摄像头仍是 Chromium 假测试图（不是真实世界的眼睛）；底盘仍是模拟器（不是物理运动）；无头浏览器静音（没有验证真实喇叭发声）；没有验证真实手机麦克风与真实模型在复杂场景的稳定性。真实手机、真实 ESP32 仍待人类伙伴。

**下一步最小目标**：等人类在真实浏览器/手机实测反馈与预算/旧安卓信息；期间继续补强软件边界（异常输入、断线/重连、长时运行等）。

---

## 2026-12-20 · 迭代 0 续：修掉两个真实并发/部署缺陷（快速连点误停；HTTPS 卡“连接中”），补 ☀常亮与语音错误提示

**我缺什么**：真实手机将走 HTTPS，但 HTTPS 只用 curl 验证过；若手机浏览器里卡住就会直接废掉“脸和感官”。另外快速连点方向键、或“停止后立刻再走”这类并发时序没有压力测试。

**发现的缺陷 1：旧动作的收尾 STOP 可能误停新动作（竞态）**
- 分析 `RobotLink._motion_loop`：旧动作线程先检查 `self._motion is motion`，再发 `STOP`；若两步之间用户下发了新 `move()`（设置新 motion 并发了 `MOVE`），旧线程的 `STOP` 会落在新 `MOVE` 之后 → 底盘停、上报 `stopped(command)` → `_handle_line` 清掉新 motion → 新动作的保活线程退出，机器人停住，但 API 已返回成功。`stop()` 与新 `move()` 之间也有同类窗口。
- **修复**（`brain/robot.py`）：`_motion_loop` 与 `stop()` 的“检查/清动作 + 发送指令”全部放进同一把 `_state_lock`（与 `move()` 串行），彻底消除旧 STOP 插到新 MOVE 之后的窗口。
- **回归测试**：`test_10b_rapid_successive_moves_settle_stopped` —— 模拟连点方向键，12 次快速交替下发前进/原地左转（每 50ms 一条、每条 260ms），断言全部 200、最终底盘与大脑都静止、再过 250ms 不会因过期心跳/停止又翻回 moving。

**发现的缺陷 2：HTTPS 下页面卡在“连接中…”（TLS 握手阻塞 accept）**
- 首次 HTTPS 无头 Chromium 冒烟失败：状态栏一直“连接中…”。但同一服务 `curl -k /api/health` 返回 200，单页 `dump-dom` 也能变成“在线”。
- 根因：此前把 TLS 握手放在 `accept` 线程（`httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)`）。浏览器会开预连接/重连，只要有连接握手慢或失败（例如自签证书、空连接），整个 accept 循环被卡住，其它请求（/api/health、app.js）全部排队。
- **修复**（`brain/server.py`）：`BrainHTTPServer` 新增 `ssl_context` 并在 `finish_request(request, client_address)`（已在每个连接自己的工作线程里）做 `ctx.wrap_socket(...)`；单条握手失败只记录并丢弃该连接，不阻塞其它客户端。
- **实测**：`EDGE_EXTRA_FLAGS="--ignore-certificate-errors" node tests/ui_smoke.mjs https://127.0.0.1:8799/` → **`UI_SMOKE_OK` 14 项全通过**（状态栏在线、开假摄像头出帧、看一眼、左转、带图提问、停止、环顾四周 4 条 MOVE、回正、关摄像头、无页面异常）。日志记录了 2 条被丢弃的握手失败（推测为浏览器预连接/探测），未再影响页面。HTTP 版 mock `ui_smoke` 同样重跑通过。

**顺手补的旧手机实用功能（仅代码+语法检查，未真机验证）**：
- `☀ 常亮` 按钮（Wake Lock API）：旧手机当脸时防止自动锁屏；只在 HTTPS/localhost 可用，失败会提示；页面切回前台且用户开着常亮时自动重新申请；离开页面时释放。
- 浏览器语音识别的常见错误改为中文可操作提示（权限被拒 / 没有麦克风 / 没听到声音 / 需要网络 / 不支持中文），不再只显示英文 `error` 码。

**回归**：`python3 -m unittest discover -s tests` → **24 项通过**（5.6s）。所有 JS `node --check` 通过。

**不能当证据的**：☀常亮、浏览器原生语音识别提示未在真实手机（尤其 iOS Safari）验证；HTTPS 的 `--ignore-certificate-errors` 只用于无头自测，真实手机仍需用户手动信任自签证书警告；自签证书方案只建议用于可信局域网。

**下一步最小目标**：不变——等人类真实浏览器/手机实测反馈、预算与旧安卓信息；期间继续做小范围健壮性补强。
