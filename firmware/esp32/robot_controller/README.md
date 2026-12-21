# ESP32 底盘控制器（robot_controller）

Arduino-ESP32 草图：电脑大脑通过 Wi-Fi TCP（默认端口 `3333`）下发 `MOVE` / `STOP`，ESP32 负责 TB6612 电机驱动、遥测与独立安全底线。

## 状态

**已编译通过（仅编译），未烧录、未上真机。**

- 工具链：`arduino-cli 1.6.1` + `esp32:esp32 4.0.0`，FQBN `esp32:esp32:esp32`（ESP32 Dev Module 同级别）。
- 复现：仓库根目录 `./scripts/compile_firmware.sh`（需要本地已装工具链与核心，见 GROWTH_LOG 记录）；输出在 `.toolchain/esp32_build/`。
- 实测（2026-12-20）：exit 0、**0 警告**；`Sketch uses 997895 bytes (76%) of program storage space`；`Global variables use 50220 bytes (15%) of dynamic memory`。
- 编译中修掉一个弃用警告：`server.available()` → `server.accept()`（Arduino-ESP32 4.x 要求；用 Arduino IDE 时请装 **4.0.0** 核心）。
- **编译通过 ≠ 真机可用**：接线、电机转向、供电、超声分压、实际时序与安全动作仍需人类伙伴在真机上分层验收（见 `docs/ASSEMBLY.md`）。

## 烧录步骤（需要人类操作）

1. 安装 Arduino IDE 2.x，并在开发板管理器安装 **esp32 by Espressif Systems**（4.0.0；或用仓库脚本 `./scripts/compile_firmware.sh`）。
2. 打开 `robot_controller.ino`，把顶部 `WIFI_SSID` / `WIFI_PASS` 改成你的 2.4GHz Wi-Fi。
3. 核对引脚定义与你手里的 TB6612 模块丝印；不一致就改代码，不要硬接。
4. **先只插 USB 给 ESP32 供电**，不接电机电池：编译、烧录、串口监视器（115200）看到 `ready, IP=192.168.x.x`。把该 IP 告诉大脑：`ESP32_HOST=192.168.x.x`（或写进 `.env`）。
5. 断电。按接线表接好 TB6612 与电机，**轮子架空**，确认电源电压在电机额定范围内、共地正确。
6. 由人类合上电源；先发 `MOVE 0.1 0.0` 观察，随时准备拨掉电源开关。

## 参考接线

| TB6612FNG | 接到 | 说明 |
|---|---|---|
| VM | 底盘电池正极（经电源开关） | **电机电流只走这里**，绝不用 ESP32 的 3V3 驱动电机 |
| VCC | ESP32 3V3 | 逻辑供电 |
| GND | ESP32 GND + 电池负极 | 必须共地 |
| STBY | GPIO13（代码拉高） | 建议串一个手动急停开关到 GND：按下拉低即断输出 |
| PWMA / AIN1 / AIN2 | GPIO25 / 26 / 27 | 左电机控制 |
| PWMB / BIN1 / BIN2 | GPIO32 / 33 / 14 | 右电机控制 |
| AO1 / AO2、BO1 / BO2 | 左 / 右电机两端 | 若转向相反，对调该电机两根线即可 |

可选超声 HC-SR04（默认 `#define USE_ULTRASONIC 0`）：TRIG→GPIO5；**ECHO 必须经分压（1kΩ + 2kΩ）把 5V 降到约 3.3V 再接 GPIO18**，否则可能损坏 ESP32。确认完成后把开关改为 1 并重新烧录。

## 安全底线（在固件里，不依赖电脑或大模型）

- **看门狗**：`moving` 状态下超过 `WATCHDOG_MS`（默认 500ms）没收到新的 `MOVE` → 立刻停车并上报 `{"type":"stopped","reason":"timeout"}`。大脑移动期间每 150ms 重发一次 `MOVE` 作为心跳。
- **断连停车**：TCP 客户端断开 → 立刻停车。
- **可选障碍停车**：前进中 `distance < OBSTACLE_CM`（默认 25cm）→ 立刻停车。
- **Wi-Fi 掉线**：停车并每 5s 尝试重连。
- **限幅**：`linear ∈ [-0.25, 0.25]`，`angular ∈ [-0.30, 0.30]`，PWM 死区 0.02，上电先停车。

## 已知未做（后续迭代）

- 编码器测速与闭环（当前遥测 encoders 恒为 [0,0]）；
- 电池电压采样（当前 battery 恒为 -1，网页不显示）；
- 碰撞开关；
- 声光提示。
