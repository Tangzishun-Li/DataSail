#!/bin/bash
# W1 浏览表结构冒烟一键脚本：隔离库起服务 → 等就绪 → 跑 e2e → 杀服务
set -u
cd /Users/litz/codespace/DataSail/.worktrees/t_4abecd75

# 清理可能占用目标端口的残留
for port in 8014 5198; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

export DATASAIL_DATABASE_URL="sqlite:////tmp/w1-smoke-$(date +%s).db"
export DATASAIL_JWT_SECRET="w1-smoke-secret-0123456789abcdef"

# 生成 gitignored 的 preview 配置（不入库；用 dist 静态产物避开 dev 按需编译负载）
cat > frontend/w1-preview.config.ts <<'EOF'
import { defineConfig } from 'vite'
export default defineConfig({
  preview: {
    port: 5198,
    host: '127.0.0.1',
    strictPort: true,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8014', changeOrigin: true },
      '/share': { target: 'http://127.0.0.1:8014', changeOrigin: true },
    },
  },
})
EOF

(cd backend && env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8014 --log-level warning >/tmp/w1-backend.log 2>&1 &)
(cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:8014 npx vite preview --config w1-preview.config.ts >/tmp/w1-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 180); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8014/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:5198/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"

env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runW1_tables.py
rc=$?

# 收尾：杀掉本次启动的服务
for port in 8014 5198; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "e2e exit=$rc"
exit $rc
