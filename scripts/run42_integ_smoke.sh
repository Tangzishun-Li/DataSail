#!/bin/bash
# Run42 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口各自自管，绝不动用户 :8000 / :8777）
# 5 脚本：a 管理员清 2FA 恢复通道 / b 2FA 一次性恢复码 / c 流程发布版本备注 / d 数据源测试历史 / e 桌面自动更新
# 端口分配（避开 5300-5339/8050-8089 已用段与 A/C 卡的 5340/8090，按 5341+/8091+ 顺延）：
#   b 5340/8090（本段由 Run42-B 卡自带；其余段落由各卡自带或 INTEG 补写）
# 用法: bash scripts/run42_integ_smoke.sh   （工作树或主树均可；调用方 python 需带 DataSail venv）
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5341 8091"

# 0. 清理 Run42 脚本用端口残留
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

# Run42-B 2FA 一次性恢复码：生成/状态/一次性/重生成作废 + UI 子区与弹窗 + 恢复码登录
run_selfmanaged run42b e2e_run42_b_smoke.py E2E42B_API_PORT=5341 E2E42B_WEB_PORT=8091

for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
