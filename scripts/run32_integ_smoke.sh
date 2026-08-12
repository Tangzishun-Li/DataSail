#!/bin/bash
# Run32 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口 5300/8050/5304/8054 自管，绝不动用户 :8000）
# 6 脚本：a SQL 参数自动提取 / b 最终 SQL 回显 / c 节点禁用跳过 / d 开放端口审计 / e webhook 投递筛选 / f 调度运行统计
# 用法: bash scripts/run32_integ_smoke.sh
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

# 0. 清理端口残留（只动 5300/8050/5304/8054）
for port in 5300 8050 5304 8054; do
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
  for port in 5300 8050 5304 8054; do
    pid=$(lsof -ti tcp:$port 2>/dev/null)
    [ -n "$pid" ] && kill -9 $pid 2>/dev/null
  done
  sleep 2
  echo "===== SMOKE ${name} exit=$rc ====="
}

run_selfmanaged run32a e2e_run32a_sql_param.py
run_selfmanaged run32b e2e_run32b_sql_echo.py
run_selfmanaged run32c e2e_run32_c_node_disable.py
run_selfmanaged run32d e2e_run32d.py
run_selfmanaged run32e e2e_run32e.py
run_selfmanaged run32f e2e_run32f.py

for port in 5300 8050 5304 8054; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
