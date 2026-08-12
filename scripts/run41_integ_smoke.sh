#!/bin/bash
# Run41 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口各自自管，绝不动用户 :8000 / :8777）
# 5 脚本：a 两步验证+活跃会话 / b 调度链 / c 开放端口用户限流 / e 行数差异告警 / f 通知按流程订阅
# 端口分配（避开 5300-5331/8050-8081 已用段，按 5332+/8082+ 顺延）：
#   a 5332/8082、b 5333/8083、c 5334/8084、e 5336/8086、f 5337/8087
# 用法: bash scripts/run41_integ_smoke.sh   （工作树或主树均可；调用方 python 需带 DataSail venv）
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5332 8082 5333 8083 5334 8084 5336 8086 5337 8087"

# 0. 清理 Run41 脚本用端口残留
for port in $PORTS; do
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

# Run41-A 登录安全深化：TOTP 两步验证 + 我的活跃会话
run_selfmanaged run41a e2e_run41_a_smoke.py E2E41A_API_PORT=5332 E2E41A_WEB_PORT=8082

# Run41-B 调度链：A→B 链调度 → 手动立即执行 → B 出现新运行（含 UI 表单/环排除/徽标）
run_selfmanaged run41b e2e_run41_b_smoke.py E2E41B_API_PORT=5333 E2E41B_WEB_PORT=8083

# Run41-C 开放端口用户维度限流阈值可视化配置（设置页安全区数字输入 + 实时生效）
run_selfmanaged run41c e2e_run41_c_smoke.py E2E41C_API_PORT=5334 E2E41C_WEB_PORT=8084

# Run41-E 调度运行行数差异告警（同一流程两次成功运行 row_count 相对差异超阈值 → 站内通知）
run_selfmanaged run41e e2e_run41_e_smoke.py E2E41E_API_PORT=5336 E2E41E_WEB_PORT=8086

# Run41-F 通知按流程订阅（FlowsPage 工具栏订阅弹窗 + 发送入口过滤）
run_selfmanaged run41f e2e_run41_f_smoke.py RUN41F_API_PORT=5337 RUN41F_WEB_PORT=8087

for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
