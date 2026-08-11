#!/bin/bash
# Run28 INTEG 统一冒烟：主树合并后产物 + 逐脚本全新隔离库 + 全新后端（端口 5300/8050 自管，绝不动用户 :8000）
# 用法: bash scripts/run28_integ_smoke.sh
set -u
cd /Users/litz/codespace/DataSail

# 0. 清理端口残留（只动 5300/8050）
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

# A/B/D/E 均为自管脚本（自起全新隔离库后端 + 前端 + O4 首登改密 + 结束清理），直接以无参自管模式运行。
# C 需要外部驱动（全新隔离库 + 全新后端 + preview + O4 改密），按 run28c_smoke.sh 惯例内联驱动。
FAIL=0

run_selfmanaged() {
  local name=$1 script=$2
  echo "===== SMOKE ${name} (自管模式) ====="
  # 自管脚本约定：无参数 = 自起全新隔离库后端 + 前端 + O4 改密 + 结束清理
  # （B/D 有 SELF_MANAGED=len(sys.argv)<2 判断，传参反而会切到外部驱动模式，故不加参数）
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

run_selfmanaged run28a e2e_run28a_dashboard_risk.py
run_selfmanaged run28b e2e_run28b_key_calls.py

# ---- C: 外部驱动（全新隔离库 + 全新后端 + vite preview）----
echo "===== SMOKE run28c (外部驱动) ====="
cat > frontend/d28i-preview.config.ts <<'EOF'
import { defineConfig } from 'vite'
export default defineConfig({
  preview: {
    port: 8050,
    host: '127.0.0.1',
    strictPort: true,
    proxy: {
      '/api': { target: 'http://127.0.0.1:5300', changeOrigin: true },
      '/share': { target: 'http://127.0.0.1:5300', changeOrigin: true },
    },
  },
})
EOF

DB_C="/tmp/datasail_run28i-c-$(date +%s).db"
(cd backend && DATASAIL_DATABASE_URL="sqlite:///${DB_C}" DATASAIL_JWT_SECRET="run28i-c-secret-0123456789abcdef" env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 5300 --log-level warning >/tmp/d28i-c-backend.log 2>&1 &)
(cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:5300 ./node_modules/.bin/vite preview --config d28i-preview.config.ts >/tmp/d28i-c-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 180); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:5300/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8050/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"

# O4：新建库默认管理员 must_change_password=True，先改密清标志
TOKEN=$(curl -s -X POST http://127.0.0.1:5300/api/auth/login -H 'Content-Type: application/json' -d '{"username":"admin","password":"admin123"}' | /Users/litz/codespace/DataSail/.venv/bin/python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])' 2>/dev/null)
if [ -n "$TOKEN" ]; then
  curl -s -X POST http://127.0.0.1:5300/api/me/password -H "Authorization: Bearer ${TOKEN}" -H 'Content-Type: application/json' -d '{"old_password":"admin123","new_password":"admin123"}' >/dev/null
  echo "O4 must_change_password cleared"
else
  echo "WARN: token fetch failed"
fi

env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run28c_rerun_params.py http://127.0.0.1:8050 http://127.0.0.1:5300 "$DB_C"
rc=$?
[ $rc -ne 0 ] && FAIL=1
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
rm -f frontend/d28i-preview.config.ts
sleep 2
echo "===== SMOKE run28c exit=$rc ====="

run_selfmanaged run28d e2e_run28d_session_ttl.py
run_selfmanaged run28e e2e_run28e_error_filter.py

rm -f frontend/d28i-preview.config.ts
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
