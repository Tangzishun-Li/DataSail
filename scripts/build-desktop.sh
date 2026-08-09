#!/usr/bin/env bash
# DataSail 桌面端本地构建（macOS / Linux 通用，Windows 用 build-desktop.ps1）
# 产物汇总到 dist/release/，供发布或手工打包使用。
#
# 用法：
#   bash scripts/build-desktop.sh           # release 构建（当前平台支持的安装包格式，见下）
#   bash scripts/build-desktop.sh --debug   # debug 构建（cargo 编译更快，产物在 debug bundle）
#
# 平台与 --bundles：Tauri CLI 只接受当前平台支持的格式（传不支持的会直接报错）——
#   macOS → app,dmg ；Linux → deb,appimage,rpm ；Windows → 请用 build-desktop.ps1（msi,nsis）
#
# 网络提示：npm/cargo 超时失败时，先执行：
#   export https_proxy=http://127.0.0.1:7890 http_proxy=http://127.0.0.1:7890
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
DIST="$ROOT/dist/release"

PROFILE="release"
EXTRA_ARGS=()
for arg in "$@"; do
  case "$arg" in
    --debug) PROFILE="debug"; EXTRA_ARGS+=(--debug) ;;
    --push|--arm64) echo "[skip] 参数 $arg 仅适用于 build-docker.sh，已忽略" ;;
    *) echo "[skip] 未知参数 $arg，已忽略" ;;
  esac
done

# 1) 依赖检查：node / npm 必须存在
for cmd in node npm; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "[!!] 未找到 $cmd，请先安装 Node.js >= 18（https://nodejs.org）"
    exit 1
  fi
done
echo "[ok] node $(node -v) / npm $(npm -v)"

# 按平台选择 tauri --bundles（CLI 只接受当前平台支持的格式）
case "$(uname -s)" in
  Darwin) BUNDLES="app,dmg" ;;
  Linux)  BUNDLES="deb,appimage,rpm" ;;
  *)
    echo "[!!] 不支持的平台 $(uname -s)：macOS/Linux 用本脚本，Windows 请运行 scripts/build-desktop.ps1"
    exit 1
    ;;
esac

# 网络代理提示：任一命令失败时输出（npm/cargo 超时最常见）
proxy_hint() {
  echo "[!!] 若因网络超时失败，请设置代理后重试："
  echo "     export https_proxy=http://127.0.0.1:7890 http_proxy=http://127.0.0.1:7890"
}
trap proxy_hint ERR

# 2) 前端构建
echo "==> [1/3] 构建前端 frontend/（npm install + npm run build）"
(cd "$ROOT/frontend" && npm install && npm run build)

# 3) 桌面端构建（tauri 的 beforeBuildCommand 会再次打包前端 dist 进应用）
echo "==> [2/3] 构建桌面端 desktop/（npm install + npx tauri build --bundles ${BUNDLES}）"
if [ "${#EXTRA_ARGS[@]}" -gt 0 ]; then
  (cd "$ROOT/desktop" && npm install && npx tauri build --bundles "$BUNDLES" "${EXTRA_ARGS[@]}")
else
  (cd "$ROOT/desktop" && npm install && npx tauri build --bundles "$BUNDLES")
fi

# tauri 构建已结束，之后失败与网络无关
trap - ERR

# 4) 汇总产物到 dist/release/
BUNDLE="$ROOT/desktop/src-tauri/target/$PROFILE/bundle"
echo "==> [3/3] 汇总产物到 dist/release/"
mkdir -p "$DIST"
collected=0
if [ -d "$BUNDLE/macos" ]; then
  for app in "$BUNDLE"/macos/*.app; do
    [ -e "$app" ] || continue
    cp -R "$app" "$DIST/"
    collected=$((collected + 1))
  done
fi
for sub in dmg:*.dmg deb:*.deb appimage:*.AppImage rpm:*.rpm msi:*.msi nsis:*.exe; do
  dir="${sub%%:*}"; pat="${sub#*:}"
  for f in "$BUNDLE/$dir"/$pat; do
    [ -e "$f" ] || continue
    cp -R "$f" "$DIST/"
    collected=$((collected + 1))
  done
done

if [ "$collected" -eq 0 ]; then
  echo "[!!] 未找到任何构建产物（$BUNDLE），请检查上方 tauri build 输出"
  exit 1
fi

echo "==> 构建产物清单（dist/release/）："
ls -lh "$DIST"
echo "------------------------------------------------------------"
echo " 平台说明："
echo "   macOS   → DataSail.app + .dmg（当前平台）"
echo "   Linux   → .deb / .AppImage / .rpm（当前平台）"
echo "   Windows → 请在 Windows 上运行 scripts/build-desktop.ps1（msi/nsis）"
