#!/bin/bash
# C25 结果表格列显隐冒烟一键脚本：隔离库起服务 → 等就绪 → 跑 e2e → 杀服务
set -u
cd /Users/litz/codespace/DataSail/.worktrees/t_b19f2cfc

# 清理可能占用目标端口的残留（本次约定后端 8050 / 前端 5300）
for port in 8050 5300; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

DB=/tmp/datasail_run25c-$(date +%s).db
export DATASAIL_DATABASE_URL="sqlite:///$DB"
export DATASAIL_JWT_SECRET="c25-smoke-secret-0123456789abcdef"

# 生成 gitignored 的 preview 配置（不入库；用 dist 静态产物避开 dev 按需编译负载）
cat > frontend/c25-preview.config.ts <<'EOF'
import { defineConfig } from 'vite'
export default defineConfig({
  preview: {
    port: 5300,
    host: '127.0.0.1',
    strictPort: true,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8050', changeOrigin: true },
      '/share': { target: 'http://127.0.0.1:8050', changeOrigin: true },
    },
  },
})
EOF

(cd backend && env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8050 --log-level warning >/tmp/c25-backend.log 2>&1 &)
(cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:8050 npx vite preview --config c25-preview.config.ts >/tmp/c25-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 180); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8050/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:5300/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"

env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run25c_col_toggle.py "http://127.0.0.1:5300" "http://127.0.0.1:8050" "$DB"
rc=$?

# 收尾：杀掉本次启动的服务 + 清理临时库与 preview 配置
for port in 8050 5300; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
rm -f "$DB" frontend/c25-preview.config.ts
echo "e2e exit=$rc"
exit $rc
