#!/bin/bash
# Run25-A 分支「是/否」连线标签冒烟一键脚本：隔离库起服务 → 等就绪 → 跑 e2e_run25a_branch_labels.py → 杀服务
set -u
cd /Users/litz/codespace/DataSail/.worktrees/t_ef2a9439

# 清理可能占用目标端口的残留（Run25 兄弟卡端口互不相同）
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

export DATASAIL_DATABASE_URL="sqlite:////tmp/datasail_run25a-$(date +%s).db"
export DATASAIL_JWT_SECRET="run25a-smoke-secret-0123456789abcdef"

# 生成 gitignored 的 preview 配置（不入库；用 dist 静态产物避开 dev 按需编译负载）
cat > frontend/run25a-preview.config.ts <<'EOF'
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

(cd backend && env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 5300 --log-level warning >/tmp/run25a-backend.log 2>&1 &)
(cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:5300 npx vite preview --config run25a-preview.config.ts >/tmp/run25a-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 180); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:5300/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8050/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"
if [ "$b" != "200" ] || [ "$f" != "200" ]; then
  echo "服务未就绪，见日志：/tmp/run25a-backend.log /tmp/run25a-frontend.log"
  exit 1
fi

set +e
env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run25a_branch_labels.py http://127.0.0.1:8050 http://127.0.0.1:5300
rc=$?
set -e

# 清理（保留日志供排查；端口释放）
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
rm -f frontend/run25a-preview.config.ts

echo "== e2e_run25a exit=$rc =="
exit $rc
