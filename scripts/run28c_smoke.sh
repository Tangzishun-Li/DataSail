#!/bin/bash
# Run28-C 冒烟驱动：全新隔离库 + 逐脚本全新后端（端口 5300/8050 自管，绝不动用户 :8000）
# 用法: bash scripts/run28c_smoke.sh
set -u
cd "$(dirname "$0")/.."

# 0. 清理端口残留
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

# 1. 生成 preview 配置（gitignored，用构建产物 dist 静态服务）
cat > frontend/d28c-preview.config.ts <<'EOF'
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

DB="/tmp/datasail_run28c-$(date +%s).db"
echo "===== SMOKE run28c (DB=$DB) ====="
(cd backend && DATASAIL_DATABASE_URL="sqlite:///${DB}" DATASAIL_JWT_SECRET="run28c-secret-0123456789abcdef" env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 5300 --log-level warning >/tmp/d28c-backend.log 2>&1 &)
(cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:5300 ./node_modules/.bin/vite preview --config d28c-preview.config.ts >/tmp/d28c-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 180); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:5300/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8050/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"

# O4：新建库默认管理员 must_change_password=True，先改密清标志（防 UI 登录被强制跳 /settings 卡住 e2e）
TOKEN=$(curl -s -X POST http://127.0.0.1:5300/api/auth/login -H 'Content-Type: application/json' -d '{"username":"admin","password":"admin123"}' | /Users/litz/codespace/DataSail/.venv/bin/python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])' 2>/dev/null)
if [ -n "$TOKEN" ]; then
  curl -s -X POST http://127.0.0.1:5300/api/me/password -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"old_password":"admin123","new_password":"admin123"}' >/dev/null
  echo "O4 must_change_password cleared"
else
  echo "WARN: token fetch failed"
fi

# 2. 跑冒烟（第三个参数 META_DB：直写隔离库所需，必须覆盖为本次实际库）
env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run28c_rerun_params.py http://127.0.0.1:8050 http://127.0.0.1:5300 "$DB"
rc=$?

# 3. 清理
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
rm -f frontend/d28c-preview.config.ts
echo "SMOKE run28c exit=$rc"
exit $rc
