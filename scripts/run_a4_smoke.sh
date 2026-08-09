#!/bin/bash
# A4 冒烟一键脚本：独占端口起服务 → 等就绪 → 跑 e2e → 杀服务（单 shell 内完成，避免子进程被回收）
set -u
cd /Users/litz/codespace/DataSail/.worktrees/t_4a32fc61

# 清理可能占用目标端口的残留（别的 worktree 的 dev 服务会乱占端口）
for port in 8012 5178; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

(cd backend && env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8012 --log-level warning >/tmp/a4-backend.log 2>&1 &)
(cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:8012 npm run dev -- --host 127.0.0.1 --port 5178 --strictPort >/tmp/a4-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 40); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8012/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:5178/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"

env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run17_a4.py
rc=$?

# 收尾：杀掉本次启动的服务
for port in 8012 5178; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "e2e exit=$rc"
exit $rc
