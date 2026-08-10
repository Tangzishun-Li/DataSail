#!/bin/bash
# K2 冒烟一键脚本：mock LLM(17998，由 e2e 脚本内起) + 后端(8033，配 AI 环境变量) +
# 静态 dist + /api 反代(5203) → 跑 e2e_run_k2_ai_explain.py → 杀服务（单 shell 内完成）
set -u
cd /Users/litz/codespace/DataSail/.worktrees/t_011d87d5

# 清理可能占用目标端口的残留（别的 worktree 的 dev 服务会乱占端口）
for port in 8033 5203 17998; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

# 后端：AI_* 指向 mock LLM（e2e 脚本内起 17998）
(cd backend && env -u PYTHONPATH \
  AI_BASE_URL=http://127.0.0.1:17998/v1 AI_API_KEY=sk-mock AI_MODEL=mock-model \
  /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app \
  --host 127.0.0.1 --port 8033 --log-level warning >/tmp/k2-backend.log 2>&1 &)
# 前端：静态 dist + /api 反代到 8033
(/Users/litz/codespace/DataSail/.venv/bin/python3 scripts/k2_static_proxy.py \
  frontend/dist 8033 5203 >/tmp/k2-frontend.log 2>&1 &)

b=000; f=000
for i in $(seq 1 40); do
  b=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8033/api/health)
  f=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:5203/)
  [ "$b" = "200" ] && [ "$f" = "200" ] && break
  sleep 1
done
echo "backend=$b frontend=$f"

env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \
  scripts/e2e_run_k2_ai_explain.py http://localhost:5203 http://127.0.0.1:8033
rc=$?

# 收尾：杀掉本次启动的服务
for port in 8033 5203 17998; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "e2e exit=$rc"
exit $rc
