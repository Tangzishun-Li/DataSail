#!/bin/bash
# Run27-D 结果全屏冒烟一键脚本：隔离库起服务 → 等就绪 → 跑 e2e → 杀服务
set -u
cd /Users/litz/codespace/DataSail/.worktrees/t_1b621658

# 清理可能占用目标端口的残留（Run27 兄弟卡端口互不相同：8050/5300…）
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

export DATASAIL_DATABASE_URL="sqlite:////tmp/datasail_run27d-$(date +%s).db"
export DATASAIL_JWT_SECRET="run27d-smoke-secret-0123456789abcdef"

# 生成 gitignored 的 preview 配置（不入库；用 dist 静态产物避开 dev 按需编译负载）
cat > frontend/d27d-preview.config.ts <<'EOF'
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

(cd backend && env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 5300 --log-level warning >/tmp/d27d-backend.log 2>&1 &)
(cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:5300 npx vite preview --config d27d-preview.config.ts >/tmp/d27d-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 180); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:5300/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8050/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"

# O4（t_2889c12a backlog 合并引入）：新建库默认管理员 must_change_password=True，
# 登录后强制跳 /settings?tab=security，会卡住 e2e 的 wait_for_url(dashboard)。
# 冒烟层统一先改密清标志（admin123→admin123，token 不吊销），e2e 脚本保持原样。
TOKEN=$(curl -s -X POST http://127.0.0.1:5300/api/auth/login -H 'Content-Type: application/json' -d '{"username":"admin","password":"admin123"}' | /Users/litz/codespace/DataSail/.venv/bin/python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])' 2>/dev/null)
if [ -n "$TOKEN" ]; then
  curl -s -X POST http://127.0.0.1:5300/api/me/password -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"old_password":"admin123","new_password":"admin123"}' >/dev/null
  echo "O4 must_change_password cleared"
else
  echo "WARN: token fetch failed"
fi

env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run27d_result_fullscreen.py
rc=$?

# 收尾：杀掉本次启动的服务
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
rm -f frontend/d27d-preview.config.ts
echo "e2e exit=$rc"
exit $rc
