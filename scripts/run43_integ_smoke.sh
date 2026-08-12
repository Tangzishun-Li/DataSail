#!/bin/bash
# Run43 INTEG 冒烟——Run43 各执行卡分段的汇总入口（本文件由各执行卡追加自己的段，
# INTEG 卡合并为全量版）。当前含 d 段：
#   d 用户批量导入（CSV 建号 + 一次性密码回显）
# 端口自管约定：Run43 新段 5350-5359/8100-8109 按段错开，d 用 5353/8103。
# 用法: bash scripts/run43_integ_smoke.sh   （工作树即主树，python 需带 DataSail venv）
set -u
cd "$(dirname "$0")/.."   # 脚本根即 worktree 主树

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5353 8103"

# 0. 清理 Run43 遗留端口占用
for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

FAIL=0

# 自管模式：逐段拉起后端+前端+隔离库+逐段清理，互不依赖，任一失败计入 FAIL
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

# Run43-D 用户批量导入：管理员 CSV 导入混合批次 → 成功/失败计数 → 一次性明文密码
# 弹窗 → 导入账号首登强制改密（O4）→ 新密码重新登录
run_selfmanaged run43d e2e_run43_d_smoke.py E2E43D_API_PORT=5353 E2E43D_WEB_PORT=8103

for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
