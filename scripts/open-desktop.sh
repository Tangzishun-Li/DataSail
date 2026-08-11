#!/usr/bin/env bash
# DataSail 桌面端一键启动：确保后端在跑 → 打开桌面 App
# 用法：bash scripts/open-desktop.sh   （或双击运行）
set -euo pipefail
cd "$(dirname "$0")/.."

OS="$(uname -s)"

# 1) 按平台定位桌面端产物（构建输出目录：target/release/bundle/<platform>）
case "$OS" in
  Darwin)
    APP="desktop/src-tauri/target/release/bundle/macos/DataSail.app"
    if [ ! -d "$APP" ]; then
      echo "未找到 ${APP}，先执行桌面端构建：cd desktop && npx tauri build"
      exit 1
    fi
    ;;
  Linux)
    BUNDLE_DIR="desktop/src-tauri/target/release/bundle"
    shopt -s nullglob
    APPIMAGE_CANDIDATES=("$BUNDLE_DIR"/appimage/*.AppImage)
    DEB_CANDIDATES=("$BUNDLE_DIR"/deb/*.deb)
    shopt -u nullglob
    if [ "${#APPIMAGE_CANDIDATES[@]}" -gt 0 ]; then
      APP="${APPIMAGE_CANDIDATES[0]}"
      chmod +x "$APP"  # AppImage 需要可执行权限
    elif [ "${#DEB_CANDIDATES[@]}" -gt 0 ]; then
      APP="${DEB_CANDIDATES[0]}"
    else
      echo "未找到 $BUNDLE_DIR 下的 .AppImage 或 .deb，先执行桌面端构建：cd desktop && npm run tauri build -- --bundles deb,appimage"
      exit 1
    fi
    ;;
  *)
    echo "不支持的系统：${OS}（Windows 请使用 scripts/build-desktop.ps1 / scripts/open-desktop.ps1）"
    exit 1
    ;;
esac

BACKEND_URL="${DATASAIL_API_BASE:-http://127.0.0.1:8000}"

# 2) 后端健康检查：不在跑就启动（优先 backend/.venv，其次 uv run）
if curl -s -m 2 "$BACKEND_URL/api/health" >/dev/null 2>&1; then
  echo "[ok] 后端已在运行：$BACKEND_URL"
else
  echo "[..] 后端未运行，正在启动…"
  if [ -x "backend/.venv/bin/python" ]; then
    # env -u PYTHONPATH：本机全局 PYTHONPATH 指向 hermes venv，会撞 pydantic_core 导致后端起不来（已知坑）
    (cd backend && nohup env -u PYTHONPATH ./.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 >/tmp/datasail-backend.log 2>&1 &)
  elif command -v uv >/dev/null 2>&1; then
    (cd backend && nohup env -u PYTHONPATH uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 >/tmp/datasail-backend.log 2>&1 &)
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

# 3) 打开桌面 App
case "$OS" in
  Darwin)
    echo "[ok] 打开 DataSail.app（登录 admin/admin123）"
    open "$APP"
    ;;
  Linux)
    echo "[ok] 打开 DataSail（登录 admin/admin123）"
    if ! command -v xdg-open >/dev/null 2>&1; then
      echo "[!!] 未找到 xdg-open，请安装 xdg-utils（Debian/Ubuntu: sudo apt install xdg-utils）"
      exit 1
    fi
    # .AppImage 已 chmod +x，xdg-open 直接运行；.deb 会唤起系统安装器/默认关联应用
    xdg-open "$APP" >/dev/null 2>&1 || {
      echo "[!!] xdg-open 启动失败：$APP"
      exit 1
    }
    ;;
esac
