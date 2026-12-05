#!/bin/bash
cd "$(dirname "$0")"
for pid in $(pgrep -f "python app.py"); do
    [ "$pid" != "$$" ] && kill -9 "$pid" 2>/dev/null
done
set -a
[ -f .env ] && source .env
set +a
MODE=${1:-local}
echo "🚀 起動モード: $MODE"
RUN_MODE=$MODE .venv/bin/python app.py
