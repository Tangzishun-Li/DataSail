#!/bin/bash
# 进程级自证（不起容器）：
# 1) 生产形态（environment=production + postgres）未配置密钥 → import 时打印醒目警告
# 2) 显式配置密钥 → 不告警，且 backend/worker 两个独立进程用同一密钥可跨进程加解密
set -e
cd "$(dirname "$0")/backend"
VENV=/Users/litz/codespace/DataSail/.venv/bin/python3

echo "=== 1) 生产环境未配置密钥：启动告警 ==="
OUT=$(env -u PYTHONPATH DATASAIL_ENVIRONMENT=production \
  DATASAIL_DATABASE_URL=postgresql+psycopg://u:p@db:5432/datasail \
  $VENV -c "import app.config; print('import ok')" 2>&1)
echo "$OUT" | grep -E "WARNING|未配置 DATASAIL_SECRET_KEY" && echo "PASS: 告警已打印" || { echo "FAIL: 无告警"; exit 1; }

echo ""
echo "=== 2) 显式配置密钥：不告警 + 跨进程加解密 ==="
KEY=$($VENV -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
OUT2=$(env -u PYTHONPATH DATASAIL_ENVIRONMENT=production \
  DATASAIL_DATABASE_URL=postgresql+psycopg://u:p@db:5432/datasail \
  DATASAIL_SECRET_KEY="$KEY" $VENV -c "import app.config; print('import ok')" 2>&1)
if echo "$OUT2" | grep -q "未配置 DATASAIL_SECRET_KEY"; then
  echo "FAIL: 显式配置仍告警"; exit 1
fi
echo "PASS: 显式配置不告警"

# 模拟 backend 加密 → worker 解密（同一 KEY 环境变量注入两个独立进程，
# 与 docker-compose 两服务注入 ${DATASAIL_SECRET_KEY:-} 的形态一致）
ENC=$(env -u PYTHONPATH DATASAIL_SECRET_KEY="$KEY" $VENV -c "
from app import config
from cryptography.fernet import Fernet
print(Fernet(config.get_fernet_key()).encrypt(b's3cret-pw').decode())
" )
DEC=$(env -u PYTHONPATH DATASAIL_SECRET_KEY="$KEY" $VENV -c "
from app import config
from cryptography.fernet import Fernet
print(Fernet(config.get_fernet_key()).decrypt('$ENC').decode())
" )
echo "encrypt->decrypt roundtrip: $DEC"
[ "$DEC" = "s3cret-pw" ] && echo "PASS: 两进程同一密钥加解密往返成功" || { echo "FAIL"; exit 1; }

echo ""
echo "=== ALL PASS ==="
