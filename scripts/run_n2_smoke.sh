#!/bin/bash
# N2 冒烟一键脚本：独占端口起服务 → 等就绪 → 跑 e2e_runN2_openflow.py → 杀服务
set -u
cd /Users/litz/codespace/DataSail/.worktrees/t_90f1e04d

# 清理可能占用目标端口的残留（别的 worktree 的 dev 服务会乱占端口）
for port in 8026 5186; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
rm -f /tmp/datasail_n2_openflow.db
sleep 2

(cd backend && env -u PYTHONPATH DATASAIL_DATABASE_URL=sqlite:////tmp/datasail_n2_openflow.db /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8026 --log-level warning >/tmp/n2-backend.log 2>&1 &)
# 前端用 vite preview（静态 dist + proxy）：机器过载时 dev server 的 dep optimizer 会卡死，
# preview 无 optimizer，起得快且稳；dist 由「tsc -b && vite build」产出，内容与本分支一致。
(cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:8026 npx vite preview --config vite.n2.config.ts --host 127.0.0.1 --port 5186 --strictPort >/tmp/n2-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 40); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8026/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:5186/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"

env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runN2_openflow.py
rc=$?

# 收尾：杀掉本次启动的服务
for port in 8026 5186; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "e2e exit=$rc"
exit $rc
