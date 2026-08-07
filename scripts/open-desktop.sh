#!/usr/bin/env bash
# DataSail 桌面端一键启动：确保后端在跑 → 打开桌面 App
# 用法：bash scripts/open-desktop.sh   （或双击运行）
set -euo pipefail
cd "$(dirname "$0")/.."

APP="desktop/src-tauri/target/release/bundle/macos/DataSail.app"
if [ ! -d "$APP" ]; then
  echo "未找到 $APP，先执行桌面端构建：cd desktop && npx tauri build"
  exit 1
fi

BACKEND_URL="${DATASAIL_API_BASE:-http://127.0.0.1:8000}"

# 1) 后端健康检查：不在跑就启动（优先 backend/.venv，其次 uv run）
if curl -s -m 2 "$BACKEND_URL/api/health" >/dev/null 2>&1; then
  echo "[ok] 后端已在运行：$BACKEND_URL"
else
  echo "[..] 后端未运行，正在启动…"
  if [ -x "backend/.venv/bin/python" ]; then
    (cd backend && nohup ./.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 >/tmp/datasail-backend.log 2>&1 &)
  elif command -v uv >/dev/null 2>&1; then
    (cd backend && nohup uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 >/tmp/datasail-backend.log 2>&1 &)
  else
    echo "找不到 Python 运行环境（backend/.venv 或 uv），请先安装依赖"
    exit 1
  fi
  # 等待健康检查通过（最多 15 秒）
  for i in $(seq 1 15); do
    sleep 1
    if curl -s -m 2 "$BACKEND_URL/api/health" >/dev/null 2>&1; then
      echo "[ok] 后端已启动"
      break
    fi
  done
  if ! curl -s -m 2 "$BACKEND_URL/api/health" >/dev/null 2>&1; then
    echo "[!!] 后端启动超时，日志见 /tmp/datasail-backend.log"
    exit 1
  fi
fi

# 2) 打开桌面 App
echo "[ok] 打开 DataSail.app（登录 admin/admin123）"
open "$APP"
