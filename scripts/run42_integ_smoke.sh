#!/bin/bash
# Run42 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口各自自管，绝不动用户 :8000 / :8777）
# 各卡段：a 管理员清 2FA 恢复通道 / b 变更日志 / c 待 A/B 卡段 / d 数据源测试历史（最近 N 次可追溯）
# 端口分配（避开 5300-5339/8050-8089 已用段，按 5340+/8090+ 顺延；A 已占 5340/8090）：
#   a 5340/8090、d 5348/8098（b/c 段由各自卡追加时自管端口）
# 用法: bash scripts/run42_integ_smoke.sh   （工作树或主树均可；调用方 python 需带 DataSail venv）
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5340 8090 5348 8098"

# 0. 清理 Run42 脚本用端口残留
for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

FAIL=0

# 自管模式（a-d：脚本自起后端+前端+隔离库+结束清理，端口经环境变量强制分配）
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

# Run42-D 数据源测试历史：成功/失败均落 log 行，历史弹窗最近 N 次可追溯（时间/成败/错误摘要）
run_selfmanaged run42d e2e_run42_d_smoke.py E2E42D_API_PORT=5348 E2E42D_WEB_PORT=8098

for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
