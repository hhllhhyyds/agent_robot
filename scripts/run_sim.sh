#!/usr/bin/env bash
# 启动无硬件底盘模拟器（默认 127.0.0.1:3333）
set -euo pipefail
cd "$(dirname "$0")/.."
exec python3 tools/sim_esp32.py "$@"
