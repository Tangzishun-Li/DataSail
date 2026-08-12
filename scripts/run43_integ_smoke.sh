#!/bin/bash
# Run43 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口各自自管，绝不动用户 :8000 / :8777）
# 分段（Run43 新段 5350+/8100+，避开 Run42 的 5340+/8090+ 与用户 :8000/:8777，顺序执行端口复用不撞车）：
#   a 数据源连接 SSL/TLS 选项（企业库强制加密）5350/8100
#   b 站内通知声音提示 5351/8101
#   c 结果表首列冻结 5352/8102
#   d 用户批量导入（CSV 建号 + 一次性密码回显）5353/8103
#   e 调度日历视图 5354/8104
# 用法: bash scripts/run43_integ_smoke.sh   （工作树或主树均可；调用方 python 需带 DataSail venv）
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5350 5351 5352 5353 5354 8100 8101 8102 8103 8104"

# 0. 清理 Run43 脚本用端口残留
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

# Run43-A 数据源连接 SSL/TLS：引擎 URL 参数（缺省回归 + 三方言各模式）+ API 校验/回读 + 表单选择/回显
run_selfmanaged run43a e2e_run43_a_smoke.py E2E43A_API_PORT=5350 E2E43A_WEB_PORT=8100

# Run43-B 站内通知声音提示：抽屉声音开关开/关持久化 + 调度失败通知到达响铃
# （AudioContext running + 响铃计数）/ 声音关不响 / 首登不响
run_selfmanaged run43b e2e_run43_b_smoke.py E2E43B_API_PORT=5351 E2E43B_WEB_PORT=8101

# Run43-C 结果表首列冻结：多列结果横向滚动 → 首列表头/单元格锁定可见 → 隐藏首列/列数<6 解除
run_selfmanaged run43c e2e_run43_c_smoke.py E2E43C_API_PORT=5352 E2E43C_WEB_PORT=8102

# Run43-D 用户批量导入：管理员 CSV 导入混合批次 → 成功/失败计数 → 一次性明文密码
# 弹窗 → 导入账号首登强制改密（O4）→ 新密码重新登录
run_selfmanaged run43d e2e_run43_d_smoke.py E2E43D_API_PORT=5353 E2E43D_WEB_PORT=8103

# Run43-E 调度日历视图：月历网格（周一~周日）+ 当日运行徽标/次数 + 下次运行落点 + 跨月空态
run_selfmanaged run43e e2e_run43_e_smoke.py E2E43E_API_PORT=5354 E2E43E_WEB_PORT=8104

for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
