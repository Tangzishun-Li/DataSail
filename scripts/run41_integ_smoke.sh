#!/bin/bash
# Run41 INTEG 统一冒烟（段式）：各卡追加自己的段（a/b/c/e/f），INTEG 合并时拼接。
# 本文件初始由 Run41-C 创建（c 段：开放端口用户维度限流阈值可视化配置）。
# 端口分配（避开 Run40 段 5326-5331/8076-8081 与 LLM 8099，按 5332+/8082+ 顺延）：
#   c 5334/8084
# 用法: bash scripts/run41_integ_smoke.sh   （工作树或主树均可；调用方 python 需带 DataSail venv）
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5334 8084"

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

# c 段：Run41-C 开放端口用户维度限流（设置 3 → 第 4 次 429+头 → 恢复默认）
run_selfmanaged run41c e2e_run41_c_smoke.py E2E41C_API_PORT=5334 E2E41C_WEB_PORT=8084

for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
