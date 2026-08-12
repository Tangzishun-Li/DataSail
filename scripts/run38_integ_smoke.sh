#!/bin/bash
# Run38 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口各自自管，绝不动用户 :8000）
# 5 脚本：a HTTP 分页抓取 / b CSV 编码 / c 表达式函数 / d 导入预览 / e 存为模板
# 用法: bash scripts/run38_integ_smoke.sh
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

# 0. 清理 Run38 脚本用端口残留（a 5312/8062 b 5302/8052 c 5303/8053 d 5310/8060 e 5308/8058）
for port in 5312 8062 5302 8052 5303 8053 5310 8060 5308 8058; do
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
  for port in 5312 8062 5302 8052 5303 8053 5310 8060 5308 8058; do
    pid=$(lsof -ti tcp:$port 2>/dev/null)
    [ -n "$pid" ] && kill -9 $pid 2>/dev/null
  done
  sleep 2
  echo "===== SMOKE ${name} exit=$rc ====="
}

run_selfmanaged run38a e2e_run38a_pagination.py
run_selfmanaged run38b e2e_run38b_encoding.py
run_selfmanaged run38c e2e_run38c_expr_functions.py
run_selfmanaged run38d e2e_run38d_import_preview.py
run_selfmanaged run38e e2e_run38e_templates.py

for port in 5312 8062 5302 8052 5303 8053 5310 8060 5308 8058; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
