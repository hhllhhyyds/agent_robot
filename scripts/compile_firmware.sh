#!/usr/bin/env bash
# 用仓库本地 Arduino 工具链编译 ESP32 固件（只编译，不烧录、不接触硬件）。
# 前置：本地已有 .toolchain/arduino-cli/arduino-cli 与 esp32:esp32@4.0.0 核心（安装记录见 GROWTH_LOG.md）。
set -euo pipefail
cd "$(dirname "$0")/.."
CLI=".toolchain/arduino-cli/arduino-cli"
if [ ! -x "$CLI" ]; then
  echo "缺少 $CLI：本地 Arduino 工具链尚未安装（见 GROWTH_LOG.md 2026-12-20 固件编译记录）" >&2
  exit 1
fi
export ARDUINO_DIRECTORIES_DATA="${ARDUINO_DIRECTORIES_DATA:-$PWD/.arduino15test}"
export ARDUINO_DIRECTORIES_DOWNLOADS="${ARDUINO_DIRECTORIES_DOWNLOADS:-$PWD/.arduino15test/staging}"
export ARDUINO_DIRECTORIES_USER="${ARDUINO_DIRECTORIES_USER:-$PWD/.arduino-usertest}"
mkdir -p .toolchain/esp32_build
"$CLI" compile --fqbn esp32:esp32:esp32 --build-path "$PWD/.toolchain/esp32_build" \
  --warnings default firmware/esp32/robot_controller "$@"
