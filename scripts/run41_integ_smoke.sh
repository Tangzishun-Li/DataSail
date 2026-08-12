#!/bin/bash
# Run41 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口各自自管，绝不动用户 :8000 / :8777）
# 各执行卡按字母追加自己的 run_selfmanaged 段（本分支当前只含 f 段；a/b/c/d/e 由并行卡片合并时汇入）。
# 端口分配（避开 5300-5331/8050-8081 已用段，按 5337+/8087+ 顺延）：
#   f 5337/8087
# 用法: bash scripts/run41_integ_smoke.sh   （工作树或主树均可；调用方 python 需带 DataSail venv）
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5337 8087"

# 0. 清理 Run41 脚本用端口残留
for port in $PORTS 5332 8082 5333 8083 5334 8084 5335 8085 5336 8086; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

FAIL=0

# 自管模式（a-f：脚本自起后端+前端+隔离库+结束清理，端口经环境变量强制分配）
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

run_selfmanaged run41f e2e_run41_f_smoke.py RUN41F_API_PORT=5337 RUN41F_WEB_PORT=8087

for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
