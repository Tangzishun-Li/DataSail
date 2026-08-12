#!/bin/bash
# Run42 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口各自自管，绝不动用户 :8000 / :8777）
# 分段：a 用户/角色管理（A 卡） / b 会话安全设置（B 卡） / c 流程发布版本备注（C 卡）
# 端口分配（避开 5300-5339/8050-8089 已用段，本轮约定 5340+/8090+ 顺延）：
#   c 5340/8090
# 用法: bash scripts/run42_integ_smoke.sh   （工作树或主树均可；调用方 python 需带 DataSail venv）
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5340 8090"

# 0. 清理 Run42 脚本用端口残留
for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

FAIL=0

# 自管模式（a-c：脚本自起后端+前端+隔离库+结束清理，端口经环境变量强制分配）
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

# Run42-C 流程发布版本备注：发布带说明 → 版本历史可见 → 回滚自动 note → 无说明显「—」
run_selfmanaged run42c e2e_run42_c_smoke.py E2E42C_API_PORT=5340 E2E42C_WEB_PORT=8090

for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
