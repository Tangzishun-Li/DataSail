#!/bin/bash
# Run39 INTEG 统一冒烟：主树合并产物 + 逐脚本全新隔离库 + 全新后端（端口各自自管，绝不动用户 :8000 / :8777）
# 5 脚本：a 限流响应规范化 / b webhook 熔断（外部模式 :5322）/ c SSL 开关 / d 开机自启 / e 连接超时
# 端口分配（避开 5300-5312/8050-8062 已用段）：a 5321/8071 b 5322/8072 c 5323/8073 d 5324/8074 e 5325/8075
# 用法: bash scripts/run39_integ_smoke.sh
set -u
cd "$(dirname "$0")/.."   # 仓库根（worktree 或主树均可）

PY=/Users/litz/codespace/DataSail/.venv/bin/python3
PORTS="5321 8071 5322 8072 5323 8073 5324 8074 5325 8075"

# 0. 清理 Run39 脚本用端口残留
for port in $PORTS 5313; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

FAIL=0

# 自管模式（a/c/d/e：脚本自起后端+前端+隔离库+结束清理，端口经环境变量强制分配）
run_selfmanaged() {
  local name=$1 script=$2; shift 2
  echo "===== SMOKE ${name} (自管模式, env: $*) ====="
  env -u PYTHONPATH "$@" "$PY" "scripts/${script}"
  local rc=$?
  [ $rc -ne 0 ] && FAIL=1
  for port in $PORTS 5313; do
    pid=$(lsof -ti tcp:$port 2>/dev/null)
    [ -n "$pid" ] && kill -9 $pid 2>/dev/null
  done
  sleep 2
  echo "===== SMOKE ${name} exit=$rc ====="
}

# 外部模式（b：脚本按约定接收 [base_url] [api_url] [meta_db]，服务生命周期由本驱动接管）
run_external_b() {
  local name=$1
  local db=/tmp/datasail_run39b_integ.db
  local log=/tmp/datasail_run39b_integ.log
  rm -f "$db"
  echo "===== SMOKE ${name} (外部模式 :5322) ====="
  env -u PYTHONPATH DATASAIL_DATABASE_URL="sqlite:///$db" DATASAIL_JWT_SECRET="run39b-secret-0123456789abcdef" \
    "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port 5322 --log-level warning \
    --app-dir backend >"$log" 2>&1 &
  local bpid=$!
  # 健康检查就绪
  for i in $(seq 1 40); do
    curl -sf http://127.0.0.1:5322/api/health >/dev/null 2>&1 && break
    sleep 0.5
  done
  env -u PYTHONPATH "$PY" "scripts/e2e_run39b_webhook_fuse.py" http://127.0.0.1:5322 http://127.0.0.1:5322 "$db"
  local rc=$?
  [ $rc -ne 0 ] && FAIL=1
  kill -9 $bpid 2>/dev/null
  pid=$(lsof -ti tcp:5322 2>/dev/null); [ -n "$pid" ] && kill -9 $pid 2>/dev/null
  sleep 2
  echo "===== SMOKE ${name} exit=$rc (backend log: $log) ====="
}

run_selfmanaged run39a e2e_run39a_ratelimit_headers.py E2E39A_API_PORT=5321 E2E39A_WEB_PORT=8071
run_selfmanaged run39c run39_c_smoke.py E2E39C_API_PORT=5323 E2E39C_WEB_PORT=8073
run_selfmanaged run39d e2e_run39d_autostart.py RUN39D_BPORT=5324 RUN39D_FPORT=8074
run_selfmanaged run39e e2e_run39e.py E2E39E_API_PORT=5325 E2E39E_WEB_PORT=8075
run_external_b run39b

for port in $PORTS 5313; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
