#!/bin/bash
# Run43 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口各自自管，绝不动用户 :8000 / :8777）
# Run43-E（调度日历视图）段：本卡为 Run43-E，贡献 e 段——日历视图月历网格 + 运行分布 + 下次运行落点。
#   Run43 A-D 各卡将在此文件追加各自段（a/b/c/d），INTEG 合并时收敛为全量版本。
# 端口分配（避开 5300-5339/8050-8089 已用段与用户 :8000/:8777）：
#   e 5354/8104
# 用法: bash scripts/run43_integ_smoke.sh   （工作树或主树均可；调用方 python 需带 DataSail venv）
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5354 8104"

# 0. 清理 Run43 脚本用端口残留
for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

FAIL=0

# 自管模式（a-e：脚本自起后端+前端+隔离库+结束清理，端口经环境变量强制分配）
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

# Run43-E 调度日历视图：月历网格（周一~周日）+ 当日运行徽标/次数 + 下次运行落点 + 跨月空态
run_selfmanaged run43e e2e_run43_e_smoke.py E2E43E_API_PORT=5354 E2E43E_WEB_PORT=8104

for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
