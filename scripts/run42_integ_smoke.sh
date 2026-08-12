#!/bin/bash
# Run42 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口各自自管，绝不动用户 :8000 / :8777）
# 5 脚本：a 管理员清 2FA 恢复通道 / b 2FA 一次性恢复码 / c 流程发布版本备注 / d 数据源测试历史 / e 桌面自动更新
# 端口分配（避开 5300-5339/8050-8089 已用段与用户 :8000/:8777；a/c 复用 5340/8090 顺序执行不撞车）：
#   a 5340/8090 | b 5341/8091 | c 5340/8090 | d 5348/8098 | e 5336/8086（+UPDATE_PORT 默认）
# 用法: bash scripts/run42_integ_smoke.sh   （工作树或主树均可；调用方 python 需带 DataSail venv）
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5340 8090 5341 8091 5348 8098 5336 8086"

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

# Run42-A 管理员清除两步验证：用户丢失验证器设备的兜底通道（清 TOTP + 清会话）
run_selfmanaged run42a e2e_run42_a_smoke.py E2E42A_API_PORT=5340 E2E42A_WEB_PORT=8090
# Run42-B 2FA 一次性恢复码：生成/状态/一次性/重生成作废 + UI 子区与弹窗 + 恢复码登录
run_selfmanaged run42b e2e_run42_b_smoke.py E2E42B_API_PORT=5341 E2E42B_WEB_PORT=8091
# Run42-C 流程发布版本备注：发布带说明→版本历史可见→回滚自动 note→无说明显「—」
run_selfmanaged run42c e2e_run42_c_smoke.py E2E42C_API_PORT=5340 E2E42C_WEB_PORT=8090
# Run42-D 数据源测试历史：成功/失败均落 log 行，行内历史图标→弹窗列表
run_selfmanaged run42d e2e_run42_d_smoke.py E2E42D_API_PORT=5348 E2E42D_WEB_PORT=8098
# Run42-E 桌面自动更新：Web 降级路径 / mock 桌面 updater 全流程（含进度 Channel）
run_selfmanaged run42e e2e_run42_e_smoke.py E2E42E_API_PORT=5336 E2E42E_WEB_PORT=8086

for port in $PORTS; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
