#!/bin/bash
# Run24-C API Key 调用量统计冒烟一键脚本：独占端口起服务 → 等就绪 → 跑 e2e_run24c_apikey_usage.py → 杀服务
# 注意：Run24-A/B 并行占用 5274/8050/8074，本脚本用 8053/5303 避开端口冲突
set -u
cd "$(dirname "$0")/.."

BE=8053
FE=5303
DB=/tmp/datasail_run24c.db

for port in $BE $FE; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
rm -f "$DB"
sleep 1

(cd backend && env -u PYTHONPATH DATASAIL_DATABASE_URL="sqlite:///$DB" DATASAIL_JWT_SECRET=run24c-smoke-secret /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port $BE --log-level warning >/tmp/run24c-backend.log 2>&1 &)
(cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:$BE npm run dev -- --host 127.0.0.1 --port $FE --strictPort >/tmp/run24c-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 60); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:$BE/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:$FE/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"

env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run24c_apikey_usage.py http://127.0.0.1:$FE http://127.0.0.1:$BE "$DB"
rc=$?

# 杀服务（按端口，避免误杀其他 worktree）
for port in $BE $FE; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill $pid 2>/dev/null
done
exit $rc
