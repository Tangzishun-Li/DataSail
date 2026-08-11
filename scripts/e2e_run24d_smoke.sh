#!/bin/bash
# Run24-D 数据源健康筛选+批量删除冒烟一键脚本：隔离库起服务 → 等就绪 → 跑 e2e → 杀服务
set -u
cd /Users/litz/codespace/DataSail/.worktrees/t_5bbf6ef1

# 清理可能占用目标端口的残留（Run24 兄弟卡端口互不相同：8050/5300…）
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

export DATASAIL_DATABASE_URL="sqlite:////tmp/datasail_run24d-$(date +%s).db"
export DATASAIL_JWT_SECRET="run24d-smoke-secret-0123456789abcdef"

# 生成 gitignored 的 preview 配置（不入库；用 dist 静态产物避开 dev 按需编译负载）
cat > frontend/d24-preview.config.ts <<'EOF'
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

(cd backend && env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 5300 --log-level warning >/tmp/d24-backend.log 2>&1 &)
(cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:5300 npx vite preview --config d24-preview.config.ts >/tmp/d24-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 180); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:5300/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8050/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"

env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run24d_ds_health_batch.py
rc=$?

# 收尾：杀掉本次启动的服务
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
rm -f frontend/d24-preview.config.ts
echo "e2e exit=$rc"
exit $rc
