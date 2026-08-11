#!/bin/bash
# Run26 INTEG 统一冒烟：主树合并后产物 + 隔离库逐脚本全新后端
# 用法: bash scripts/run26_integ_smoke.sh
set -u
cd /Users/litz/codespace/DataSail

# 0. 清理端口残留（只动 5300/8050，绝不动用户 :8000）
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
sleep 1

# 1. 生成 preview 配置（gitignored，用主树 dist 静态产物）
cat > frontend/d26i-preview.config.ts <<'EOF'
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

FAIL=0
for name in a_notif_delete b_delivery_paging c_cron_human d_skeleton e_schedule_params_json; do
  # 每脚本全新隔离库 + 全新后端（约定：逐脚本独立数据库）
  DB="/tmp/datasail_run26i-${name}-$(date +%s).db"
  echo "===== SMOKE ${name} ====="
  (cd backend && DATASAIL_DATABASE_URL="sqlite:///${DB}" DATASAIL_JWT_SECRET="run26i-${name}-secret-0123456789abcdef" env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 5300 --log-level warning >/tmp/d26i-${name}-backend.log 2>&1 &)
  (cd frontend && env VITE_PROXY_TARGET=http://127.0.0.1:5300 npx vite preview --config d26i-preview.config.ts >/tmp/d26i-${name}-frontend.log 2>&1 &)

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

  case $name in
    a_notif_delete)          script=scripts/e2e_run26a_notif_delete.py ;;
    b_delivery_paging)       script=scripts/e2e_run26b_delivery_paging.py ;;
    c_cron_human)            script=scripts/e2e_run26c_cron_human.py ;;
    d_skeleton)              script=scripts/e2e_run26d_skeleton.py ;;
    e_schedule_params_json)  script=scripts/e2e_run26e_schedule_params_json.py ;;
  esac
  # 第三个参数 META_DB：直写隔离库所需，必须覆盖为本次实际库
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 "$script" http://127.0.0.1:8050 http://127.0.0.1:5300 "$DB"
  rc=$?
  [ $rc -ne 0 ] && FAIL=1

  # 杀本次服务，等端口释放，再起下一个
  for port in 5300 8050; do
    pid=$(lsof -ti tcp:$port 2>/dev/null)
    [ -n "$pid" ] && kill -9 $pid 2>/dev/null
  done
  sleep 2
  echo "===== SMOKE ${name} exit=$rc ====="
done

rm -f frontend/d26i-preview.config.ts
for port in 5300 8050; do
  pid=$(lsof -ti tcp:$port 2>/dev/null)
  [ -n "$pid" ] && kill -9 $pid 2>/dev/null
done
echo "SMOKE_TOTAL_FAIL=$FAIL"
exit $FAIL
