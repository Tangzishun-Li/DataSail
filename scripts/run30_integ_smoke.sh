#!/bin/bash
# Run30 INTEG 统一冒烟：主树合并后产物 + 逐脚本全新隔离库 + 全新后端（端口 5300/8050 自管，绝不动用户 :8000）
# 6 脚本：a 用户删除 / b 结果表汇总 / c cmd+k / d 登录 IP / e 分享访问码 / f 调度熔断
# 用法: bash scripts/run30_integ_smoke.sh
set -u
cd /Users/litz/codespace/DataSail

# 0. 清理端口残留（只动 5300/8050）
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

# 6 个脚本均为自管模式（无参 = 自起全新隔离库后端 + 前端 + O4 首登改密 + 结束清理），
# 直接以无参自管模式运行，脚本间串行执行。
FAIL=0

run_selfmanaged() {
  local name=$1 script=$2
  echo "===== SMOKE ${name} (自管模式) ====="
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 "scripts/${script}"
  local rc=$?
  [ $rc -ne 0 ] && FAIL=1
  # 自管脚本自清进程，兜底再扫一次端口
  for port in 5300 8050; do
    pid=$(lsof -ti tcp:$port 2>/dev/null)
    [ -n "$pid" ] && kill -9 $pid 2>/dev/null
  done
  sleep 2
  echo "===== SMOKE ${name} exit=$rc ====="
}

run_selfmanaged run30a e2e_run30a_user_delete.py
run_selfmanaged run30b e2e_run30b_result_summary.py
run_selfmanaged run30c e2e_run30c_cmdk_flow.py
run_selfmanaged run30d e2e_run30d_last_login_ip.py
run_selfmanaged run30e e2e_run30e_share_access_code.py
run_selfmanaged run30f e2e_run30f_auto_pause.py

for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
