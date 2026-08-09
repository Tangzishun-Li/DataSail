#!/usr/bin/env bash
# DataSail 全量本地构建：Docker 镜像（后端 + 前端）→ 桌面端安装包
#
# 用法：
#   bash scripts/build-all.sh            # docker amd64 --load + 桌面 release 构建
#   bash scripts/build-all.sh --push     # docker 多平台推送 + 桌面 release 构建
#   bash scripts/build-all.sh --debug    # docker amd64 --load + 桌面 debug 构建
#   bash scripts/build-all.sh --arm64    # docker arm64 --load + 桌面 release 构建
#
# 每个子脚本会自行忽略不属于自己的参数（--push/--arm64 只影响 docker，--debug 只影响桌面端）。
set -euo pipefail
cd "$(dirname "$0")/.."

echo "========== [1/2] Docker 镜像构建（build-docker.sh） =========="
bash scripts/build-docker.sh "$@"

echo ""
echo "========== [2/2] 桌面端构建（build-desktop.sh） =========="
bash scripts/build-desktop.sh "$@"

echo ""
echo "========== 全部完成，产物汇总 =========="
if [ -d dist/release ] && [ -n "$(ls -A dist/release 2>/dev/null)" ]; then
  ls -lh dist/release
else
  echo "（dist/release/ 为空或不存在 —— 桌面端产物可能未生成，请查看上方日志）"
fi
echo "------------------------------------------------------------"
echo " 各平台产物说明："
echo "   macOS   → dist/release/DataSail.app + .dmg"
echo "   Linux   → dist/release/*.deb / *.AppImage / *.rpm"
echo "   Windows → 在 Windows 上运行 scripts/build-desktop.ps1（产物 dist\\release\\，msi/nsis）"
echo "   Docker  → 本地镜像 datasail/backend:0.1.0、datasail/frontend:0.1.0（--push 时推送 ${REGISTRY:-ghcr.io}/）"
