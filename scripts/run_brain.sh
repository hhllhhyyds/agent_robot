#!/usr/bin/env bash
# 启动电脑端大脑：先加载仓库根目录的 .env（如存在），但【不覆盖】命令行/外部已显式设置的变量。
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -f .env ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in ''|\#*) continue ;; esac
    key="${line%%=*}"
    val="${line#*=}"
    # 仅在外部没有设置该变量时才采用 .env 里的值
    if [ -z "${!key+x}" ]; then
      export "$key=$val"
    fi
  done < .env
fi
exec python3 -m brain "$@"
