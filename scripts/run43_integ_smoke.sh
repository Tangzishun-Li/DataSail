#!/bin/bash
# Run43 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口各自自管，绝不动用户 :8000 / :8777）
# 分段：b 站内通知声音提示（本卡，端口 5351/8101 自管）
# 用法: bash scripts/run43_integ_smoke.sh   （工作树或主树均可；调用方 python 需带 DataSail venv）
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5351 8101"

# 0. 清理 Run43 脚本用端口残留
for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

FAIL=0

# 自管模式（b：脚本自起后端+前端+隔离库+结束清理，端口经环境变量强制分配）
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

# Run43-B 站内通知声音提示：抽屉声音开关开/关持久化 + 调度失败通知到达响铃
# （AudioContext running + 响铃计数）/ 声音关不响 / 首登不响
run_selfmanaged run43b e2e_run43_b_smoke.py E2E43B_API_PORT=5351 E2E43B_WEB_PORT=8101

for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
