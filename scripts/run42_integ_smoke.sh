#!/bin/bash
# Run42 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口各自自管，绝不动用户 :8000 / :8777）
# 本文件由各卡追加自己的一段（Run42-E 当前含 e 段；A/B/C/D 段由各自卡片追加，INTEG 合并）。
# 端口分配（避开 5300-5331/8050-8081 已用段，按 5332+/8082+ 顺延；Run41 已用 5332-5337/8082-8087）：
#   e 5336/8086（+更新源 5340）、a/b/c/d 待各自卡片声明
# 用法: bash scripts/run42_integ_smoke.sh   （工作树或主树均可；调用方 python 需带 DataSail venv）
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5336 8086 5340"

# 0. 清理 Run42-E 脚本用端口残留
for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

FAIL=0

# 自管模式（e：脚本自起后端+前端+更新源+结束清理，端口经环境变量强制分配）
run_selfmanaged() {
  local name=$1 script=$2; shift 2
  echo "===== SMOKE ${name} (自管模式, env: $*) ====="
  env -u PYTHONPATH "$@" "$PY" "scripts/${script}"
  local rc=$?
  [ $rc -ne 0 ] && FAIL=1
  for port in $PORTS; do
    pid=$(lsof -ti tcp:$port 2>/dev/null)
    [ -n "$pid" ] && kill -9 $pid 2>/dev/null
  done
  sleep 2
  echo "===== SMOKE ${name} exit=$rc ====="
}

# Run42-E 桌面端自动更新：tauri-plugin-updater 接入 + 无签名降级（Web 手动下载 / mock 桌面下载并安装 / 未注册降级）
run_selfmanaged run42e e2e_run42_e_smoke.py E2E42E_API_PORT=5336 E2E42E_WEB_PORT=8086 E2E42E_UPDATE_PORT=5340

for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
