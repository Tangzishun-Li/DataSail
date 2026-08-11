#!/bin/bash
# Run26-B 投递日志分页「加载更早」冒烟一键脚本：独占端口起服务 → 等就绪 → O4 改密 → 跑 e2e_run26b_delivery_paging.py → 杀服务
set -u
cd "$(dirname "$0")/.."

BE=5300
FE=8050
DB=/tmp/datasail_run26b.db

for port in $BE $FE; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
rm -f "$DB"
sleep 1

(cd backend && env -u PYTHONPATH DATASAIL_DATABASE_URL="sqlite:///$DB" DATASAIL_JWT_SECRET=run26b-secret-0123456789abcdef /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port $BE --log-level warning >/tmp/run26b-backend.log 2>&1 &)
(cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:$BE npm run dev -- --host 127.0.0.1 --port $FE --strictPort >/tmp/run26b-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 90); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:$BE/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:$FE/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"

# O4（Run25 backlog 合并引入）：新建库默认管理员 must_change_password=True，
# 登录后强制跳 /settings?tab=security。冒烟层统一先改密清标志（admin123→admin123）。
TOKEN=$(curl -s -X POST http://127.0.0.1:$BE/api/auth/login -H 'Content-Type: application/json' -d '{"username":"admin","password":"admin123"}' | /Users/litz/codespace/DataSail/.venv/bin/python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])' 2>/dev/null)
if [ -n "$TOKEN" ]; then
  curl -s -X POST http://127.0.0.1:$BE/api/me/password -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"old_password":"admin123","new_password":"admin123"}' >/dev/null
  echo "O4 must_change_password cleared"
else
  echo "WARN: token fetch failed"
fi

env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run26b_delivery_paging.py http://127.0.0.1:$FE http://127.0.0.1:$BE "$DB"
rc=$?

# 杀服务（按端口 kill -9，npm/vite 子进程 SIGTERM 常不退出会残留）
for port in $BE $FE; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
exit $rc
