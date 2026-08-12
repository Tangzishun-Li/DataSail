#!/bin/bash
# Run43 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口各自自管，绝不动用户 :8000 / :8777）
# 当前含 c 段（Run43-C 结果表首列冻结）；其余段由各执行卡按 Run42 先例追加，INTEG 收口时合并全量版。
# 端口分配（避开 Run42 已用 5336-5348/8086-8098 段与用户 :8000/:8777）：
#   c 5352/8102
# 用法: bash scripts/run43_integ_smoke.sh   （工作树或主树均可；调用方 python 需带 DataSail venv）
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5352 8102"

# 0. 清理 Run43 脚本用端口残留
for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

FAIL=0

# 自管模式（c：脚本自起后端+前端+隔离库+结束清理，端口经环境变量强制分配）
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

# Run43-C 结果表首列冻结：多列结果横向滚动 → 首列表头/单元格锁定可见 → 隐藏首列/列数<6 解除
run_selfmanaged run43c e2e_run43_c_smoke.py E2E43C_API_PORT=5352 E2E43C_WEB_PORT=8102

for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
