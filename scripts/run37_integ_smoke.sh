#!/bin/bash
# Run37 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口 5300/8050 自管，绝不动用户 :8000）
# 5 脚本：a Excel 导出（INTEG 补写）/ b SQL 最近历史 / c Webhook 投递详情 / d 过期分享清理 / e 导出入口统一
# 用法: bash scripts/run37_integ_smoke.sh
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

# 0. 清理端口残留（只动 5300/8050；e 脚本自管 5307/8057，随跑随清）
for port in 5300 8050 5307 8057; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

# 5 个脚本均为自管模式（无参 = 自起全新隔离库后端 + 前端 + O4 首登改密 + 结束清理），
# 直接以无参自管模式运行，脚本间串行执行。
FAIL=0

run_selfmanaged() {
  local name=$1 script=$2
  echo "===== SMOKE ${name} (自管模式) ====="
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 "scripts/${script}"
  local rc=$?
  [ $rc -ne 0 ] && FAIL=1
  # 自管脚本自清进程，兜底再扫一次端口
  for port in 5300 8050 5307 8057; do
    pid=$(lsof -ti tcp:$port 2>/dev/null)
    [ -n "$pid" ] && kill -9 $pid 2>/dev/null
  done
  sleep 2
  echo "===== SMOKE ${name} exit=$rc ====="
}

run_selfmanaged run37a run37_a_smoke.py
run_selfmanaged run37b e2e_run37b_sql_recent.py
run_selfmanaged run37c run37_c_smoke.py
run_selfmanaged run37d e2e_run37d.py
run_selfmanaged run37e e2e_run37e_export_entry.py

for port in 5300 8050 5307 8057; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
