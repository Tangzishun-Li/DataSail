#!/bin/bash
# M4 冒烟一键脚本：独占端口起服务 → 等就绪 → 跑 e2e_runM4_node_outputs.py → 杀服务
set -u
cd /Users/litz/codespace/DataSail/.worktrees/t_4f1e7ee4

BE=8031
FE=5195
DB=/tmp/datasail_m4_node_outputs.db

# 清理可能占用目标端口的残留（别的 worktree 的 dev 服务会乱占端口）
for port in $BE $FE; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
rm -f "$DB"
sleep 1

(cd backend && env -u PYTHONPATH DATASAIL_DATABASE_URL="sqlite:///$DB" DATASAIL_JWT_SECRET=m4-smoke-secret /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port $BE --log-level warning >/tmp/m4-backend.log 2>&1 &)
(cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:$BE npm run dev -- --host 127.0.0.1 --port $FE --strictPort >/tmp/m4-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 60); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:$BE/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:$FE/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"

env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runM4_node_outputs.py http://127.0.0.1:$FE http://127.0.0.1:$BE $DB
rc=$?

# 收尾：杀掉本次启动的服务
for port in $BE $FE; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "e2e exit=$rc"
exit $rc
