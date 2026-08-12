#!/bin/bash
# Run33 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口 5300/8050 自管，绝不动用户 :8000）
# 6 脚本：a 小地图拖拽重定位 / b 连线重连 / c 通知滑入动画 / d 面板开合动画 / e 运行态画布反馈 / f 列表页 T3 动效
# 用法: bash scripts/run33_integ_smoke.sh
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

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

run_selfmanaged run33a e2e_run33a_minimap.py
run_selfmanaged run33b e2e_run33b_reconnect.py
run_selfmanaged run33c e2e_run33c_notify_anim.py
run_selfmanaged run33d e2e_run33d_panel_anim.py
run_selfmanaged run33e e2e_run33e_run_anim.py
run_selfmanaged run33f e2e_run33f_flow_pulse.py

for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
