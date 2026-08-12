#!/bin/bash
# Run40 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口各自自管，绝不动用户 :8000 / :8777）
# 6 脚本：a 受限脚本节点 / b AI 调优（mock LLM :8099）/ c 调度时区 / d SQL Server 方言 / e 结果脱敏 / f webhook 投递保留
# 端口分配（避开 5300-5312/8050-8062/5321-5325/8071-8075 已用段，按 5326+/8076+ 顺延）：
#   a 5326/8076  b 5327/8077(+LLM 8099)  c 5328/8078  d 5329/8079  e 5330/8080  f 5331/8081
# 用法: bash scripts/run40_integ_smoke.sh   （工作树或主树均可；调用方 python 需带 DataSail venv）
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5326 8076 5327 8077 5328 8078 5329 8079 5330 8080 5331 8081 8099"

# 0. 清理 Run40 脚本用端口残留
for port in $PORTS 5321 8071 5322 8072 5323 8073 5324 8074 5325 8075 5313; do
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

run_selfmanaged run40a e2e_run40_a_smoke.py E2E40A_API_PORT=5326 E2E40A_WEB_PORT=8076
run_selfmanaged run40b e2e_run40_b_smoke.py E2E40B_API_PORT=5327 E2E40B_WEB_PORT=8077 E2E40B_LLM_PORT=8099
run_selfmanaged run40c e2e_run40_c_smoke.py E2E40C_API_PORT=5328 E2E40C_WEB_PORT=8078
run_selfmanaged run40d e2e_run40_d_smoke.py E2E40D_API_PORT=5329 E2E40D_WEB_PORT=8079
run_selfmanaged run40e e2e_run40_e_smoke.py E2E40E_API_PORT=5330 E2E40E_WEB_PORT=8080
run_selfmanaged run40f e2e_run40_f_smoke.py RUN40F_API_PORT=5331 RUN40F_WEB_PORT=8081

for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
