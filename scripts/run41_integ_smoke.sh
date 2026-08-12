#!/bin/bash
# Run41 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口各自自管，绝不动用户 :8000 / :8777）
# 本文件为 Run41 各执行卡分段的汇总骨架——当前含 b 段（调度链，Run41-B）；
# 其余分段（a/c/d/e/...）由对应执行卡追加，INTEG 合并后全量跑。
# 端口分配（Run40 已用 5326-5331/8076-8081，本轮从 5333/8083 起顺延）：
#   b 5333/8083
# 用法: bash scripts/run41_integ_smoke.sh   （工作树或主树均可；调用方 python 需带 DataSail venv）
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5333 8083"

# 0. 清理 Run41 脚本用端口残留
for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

FAIL=0

# 自管模式（各段：脚本自起后端+前端+隔离库+结束清理，端口经环境变量强制分配）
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

# Run41-B 调度链：A→B 链调度 → 手动立即执行 → B 出现新运行（含 UI 表单/环排除/徽标）
run_selfmanaged run41b e2e_run41_b_smoke.py E2E41B_API_PORT=5333 E2E41B_WEB_PORT=8083

for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
