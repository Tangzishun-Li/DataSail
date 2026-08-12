#!/bin/bash
# Run34 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口 5300/8050 自管，绝不动用户 :8000）
# 5 脚本：a 桌面通知链路 / b 后端地址设置弹窗 / c SQL 格式化 / d 批量打标签 / e 错误一键复制
# 用法: bash scripts/run34_integ_smoke.sh
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

# 0. 清理端口残留（只动 5300/8050）
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

# 5 个脚本均为自管模式（无参 = 自起全新隔离库后端 + 前端 + O4 首登改密 + 结束清理），
# 直接以无参自管模式运行，脚本间串行执行。
# 注：a 的 Rust 侧改动冒烟验证前端降级逻辑与构建即可，桌面系统通知横幅需真机（无头环境不验证）。
# 注：a 脚本只验证前端逻辑、不自己起服务，由本驱动为其起临时 vite（5300）并在结束后清理。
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

run34a_with_vite() {
  echo "===== SMOKE run34a (临时 vite :5300 + 脚本) ====="
  local vite_pid=""
  (cd frontend && ./node_modules/.bin/vite --host 127.0.0.1 --port 5300 >/tmp/run34a_vite.log 2>&1 &)
  for i in $(seq 1 40); do
    if curl -sf http://127.0.0.1:5300/ >/dev/null 2>&1; then break; fi
    sleep 0.5
  done
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run34a_desktop_notify.py http://127.0.0.1:5300
  local rc=$?
  [ $rc -ne 0 ] && FAIL=1
  vite_pid=$(lsof -ti tcp:5300 2>/dev/null)
  [ -n "$vite_pid" ] && kill -9 $vite_pid 2>/dev/null
  sleep 2
  echo "===== SMOKE run34a exit=$rc ====="
}

run34a_with_vite
run_selfmanaged run34b e2e_run34b_backend_addr.py
run_selfmanaged run34c e2e_run34c_sql_format.py
run_selfmanaged run34d e2e_run34d.py
run_selfmanaged run34e e2e_run34e_copy_error.py

for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
