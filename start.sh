#!/bin/bash
#
# Atticus 启动脚本
# 使用方式: ./start.sh [options]
#

set -e

# 脚本所在目录
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# 默认配置
LOG_DIR="${LOG_DIR:-${SCRIPT_DIR}/logs}"
PORT="${PORT:-8000}"
HOST="${HOST:-0.0.0.0}"

# 确保日志目录存在
mkdir -p "$LOG_DIR"

echo "========================================"
echo "  Atticus Server"
echo "========================================"
echo "  Log directory: $LOG_DIR"
echo "  Host: $HOST"
echo "  Port: $PORT"
echo "========================================"

# 启动服务
exec python3 server.py \
    --log-dir "$LOG_DIR" \
    --host "$HOST" \
    --port "$PORT" \
    "$@"
