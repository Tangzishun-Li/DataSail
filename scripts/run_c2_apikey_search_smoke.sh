#!/bin/bash
# Run20-C API Key 列表「搜索 + 状态筛选」冒烟一键脚本：独占端口起服务 → 等就绪 → 跑 e2e_run20_c_apikey_search.py → 杀服务
set -u
cd "$(dirname "$0")/.."

BE=8044
FE=5208
DB=/tmp/datasail_run20c.db

for port in $BE $FE; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
rm -f "$DB"
sleep 1

(cd backend && env -u PYTHONPATH DATASAIL_DATABASE_URL="sqlite:///$DB" DATASAIL_JWT_SECRET=run20c-smoke-secret /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port $BE --log-level warning >/tmp/c2-backend.log 2>&1 &)
(cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:$BE npm run dev -- --host 127.0.0.1 --port $FE --strictPort >/tmp/c2-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 60); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:$BE/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:$FE/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"

env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_c_apikey_search.py http://127.0.0.1:$FE http://127.0.0.1:$BE
rc=$?

# 杀服务（按端口，避免误杀其他 worktree）
for port in $BE $FE; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill $pid 2>/dev/null
done
exit $rc
