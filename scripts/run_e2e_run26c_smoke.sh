#!/bin/bash
# Run26-C 冒烟：cron 人类可读描述（隔离库 + 全新后端 + 前端 preview，O4 首登改密适配）
# 用法: bash scripts/run_e2e_run26c_smoke.sh
set -u
# 以脚本自身位置推导仓库根（worktree 与主树均可用）
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"

# 0. 清理端口残留（只动 5300/8050，绝不动用户 :8000）
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

# 1. 生成 preview 配置（gitignored，用构建产物 dist）
cat > frontend/d26c-preview.config.ts <<'EOF'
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

FAIL=0
DB="/tmp/datasail_run26c-$(date +%s).db"
echo "===== SMOKE run26c_cron_human ====="
(cd backend && DATASAIL_DATABASE_URL="sqlite:///${DB}" DATASAIL_JWT_SECRET="run26c-secret-0123456789abcdef" env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 5300 --log-level warning >/tmp/d26c-backend.log 2>&1 &)
(cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:5300 npx vite preview --config d26c-preview.config.ts >/tmp/d26c-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 180); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:5300/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8050/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"

# O4：新建库默认管理员 must_change_password=True，先改密清标志再跑 e2e
TOKEN=$(curl -s -X POST http://127.0.0.1:5300/api/auth/login -H 'Content-Type: application/json' -d '{"username":"admin","password":"admin123"}' | /Users/litz/codespace/DataSail/.venv/bin/python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])' 2>/dev/null)
if [ -n "$TOKEN" ]; then
  curl -s -X POST http://127.0.0.1:5300/api/me/password -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"old_password":"admin123","new_password":"admin123"}' >/dev/null
  echo "O4 must_change_password cleared"
else
  echo "WARN: token fetch failed"
fi

# 第三参数 META_DB：必须传实际隔离库路径（e2e 脚本据此判断后端就绪）
env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 "$ROOT/scripts/e2e_run26c_cron_human.py" http://127.0.0.1:8050 http://127.0.0.1:5300 "$DB"
rc=$?
[ $rc -ne 0 ] && FAIL=1

for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 2

rm -f frontend/d26c-preview.config.ts
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
