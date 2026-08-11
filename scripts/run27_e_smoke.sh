#!/bin/bash
# Run27-E 冒烟驱动：在任务 worktree 内构建前端 dist + 隔离库全新后端 + preview，跑 e2e_run27_e_open_disable.py
# 用法: bash scripts/run27_e_smoke.sh
set -u
WORKTREE=/Users/litz/codespace/DataSail/.worktrees/t_1f75d0c8
cd "$WORKTREE"

# 0. 清理端口残留（只动 5300/8050，绝不动用户 :8000）
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

# 1. 用本分支前端源码构建 dist（preview 即冒烟当前改动；dist gitignored）
(cd frontend && node node_modules/vite/bin/vite.js build >/tmp/d27e-build.log 2>&1) || { echo "vite build FAILED"; exit 1; }

# 2. 生成 preview 配置（gitignored，服务本 worktree dist）
cat > frontend/d27e-preview.config.ts <<'EOF'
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
DB="/tmp/datasail_run27e-$(date +%s).db"
echo "===== SMOKE run27_e_open_disable ====="
(cd backend && DATASAIL_DATABASE_URL="sqlite:///${DB}" DATASAIL_JWT_SECRET="run27e-secret-0123456789abcdef" env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 5300 --log-level warning >/tmp/d27e-backend.log 2>&1 &)
(cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:5300 npx vite preview --config d27e-preview.config.ts >/tmp/d27e-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 180); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:5300/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8050/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"

env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run27_e_open_disable.py http://127.0.0.1:8050 http://127.0.0.1:5300 "$DB"
rc=$?
[ $rc -ne 0 ] && FAIL=1

rm -f frontend/d27e-preview.config.ts
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
