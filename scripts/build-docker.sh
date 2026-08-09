#!/usr/bin/env bash
# DataSail 后端/前端 Docker 镜像本地构建（docker buildx 多架构，默认不推送）
#
# 用法：
#   bash scripts/build-docker.sh           # 仅构建 linux/amd64 并 --load 到本地（最快，跨平台通用）
#   bash scripts/build-docker.sh --arm64   # 构建 linux/arm64 并 --load（Apple Silicon 原生快；x86 上走 QEMU 模拟较慢）
#   bash scripts/build-docker.sh --push    # 构建 linux/amd64 + linux/arm64 并推送（默认 ghcr.io，可用 REGISTRY 环境变量覆盖）
#
# 注意：
#   - docker buildx 的 --load 一次只支持单平台；多平台产物只能 --push 到镜像仓库。
#   - 若默认 builder 拉取 docker.io 基础镜像失败（auth.docker.io 被墙/超时），脚本会自动
#     创建并使用镜像源 builder（docker-container + dockerproxy.net 镜像）重试一次。
#   - --push 推送示例：REGISTRY=ghcr.io/myorg bash scripts/build-docker.sh --push
set -euo pipefail
cd "$(dirname "$0")/.."

PLATFORM="linux/amd64"
PUSH=0
for arg in "$@"; do
  case "$arg" in
    --push) PUSH=1 ;;
    --arm64) PLATFORM="linux/arm64" ;;
    --debug) echo "[skip] 参数 --debug 仅适用于 build-desktop.sh，已忽略" ;;
    *) echo "[skip] 未知参数 $arg，已忽略" ;;
  esac
done

# 1) 依赖检查：docker + buildx
if ! command -v docker >/dev/null 2>&1; then
  echo "[!!] 未找到 docker，请先安装 Docker Desktop / Docker Engine"
  exit 1
fi
if ! docker buildx version >/dev/null 2>&1; then
  echo "[!!] 当前 docker 不支持 buildx，请升级到 Docker 23+ 或安装 buildx 插件"
  exit 1
fi

BACKEND_IMG="datasail/backend:0.1.0"
FRONTEND_IMG="datasail/frontend:0.1.0"
REGISTRY="${REGISTRY:-ghcr.io}"
MIRROR_BUILDER="datasail-mirror"

# 2) 构建执行：优先默认 builder；registry 网络失败（常见于 auth.docker.io 被墙）时自动回退镜像源 builder
buildx_build() {
  local mode="$1"; shift
  if docker buildx build "$@" "$mode" 2>/tmp/datasail-buildx.err; then
    return 0
  fi
  if grep -qE 'failed to (fetch anonymous token|authorize)|i/o timeout|DeadlineExceeded|connection refused|EOF' /tmp/datasail-buildx.err; then
    echo "[..] 默认 builder 拉取镜像失败（registry 网络受限？），改用镜像源 builder 重试…"
    if ! docker buildx inspect "$MIRROR_BUILDER" >/dev/null 2>&1; then
      printf '[registry."docker.io"]\n  mirrors = ["https://dockerproxy.net"]\n' >/tmp/datasail-buildkitd.toml
      docker buildx create --name "$MIRROR_BUILDER" --driver docker-container --config /tmp/datasail-buildkitd.toml
    fi
    # docker-container builder 会被 Docker Desktop 注入宿主机代理（容器内 127.0.0.1 指向自身，
    # pip/npm 连不上会失败）；传空值 build-arg 覆盖掉注入的代理，让构建容器直连 pypi/npm。
    # 如需在构建内走代理，可在命令行末尾追加自己的 --build-arg http_proxy=...（后者生效）。
    docker buildx build --builder "$MIRROR_BUILDER" "$@" \
      --build-arg http_proxy= --build-arg https_proxy= \
      --build-arg HTTP_PROXY= --build-arg HTTPS_PROXY= "$mode"
  else
    cat /tmp/datasail-buildx.err >&2
    return 1
  fi
}

if [ "$PUSH" -eq 1 ]; then
  PLATFORM="linux/amd64,linux/arm64"
  echo "==> 多平台构建并推送（--push，不 --load）：$PLATFORM"
  echo "    backend : $REGISTRY/$BACKEND_IMG"
  buildx_build --push --platform "$PLATFORM" -t "$REGISTRY/$BACKEND_IMG" ./backend
  echo "    frontend: $REGISTRY/$FRONTEND_IMG"
  buildx_build --push --platform "$PLATFORM" -t "$REGISTRY/$FRONTEND_IMG" ./frontend
else
  echo "==> 单平台构建并 --load 到本地：$PLATFORM"
  echo "    （--load 一次仅支持单平台；需要 amd64+arm64 双架构请加 --push）"
  buildx_build --load --platform "$PLATFORM" -t "$BACKEND_IMG" ./backend
  buildx_build --load --platform "$PLATFORM" -t "$FRONTEND_IMG" ./frontend
fi

echo "==> 本地 datasail 镜像："
docker images --format '{{.Repository}}:{{.Tag}}  {{.Size}}' | grep '^datasail/' || echo "（本地暂无 datasail/* 镜像）"
