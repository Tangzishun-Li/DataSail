#!/bin/bash
# 静态校验：docker compose 渲染后 backend 与 worker 注入同一把 DATASAIL_SECRET_KEY
set -e
cd "$(dirname "$0")"

KEY=$(/Users/litz/codespace/DataSail/.venv/bin/python3 -c \
  "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
echo "KEY=$KEY"

OUT=$(DATASAIL_SECRET_KEY="$KEY" docker compose config 2>/dev/null)
echo "$OUT" | grep "DATASAIL_SECRET_KEY"

COUNT=$(echo "$OUT" | grep -c "DATASAIL_SECRET_KEY: $KEY" || true)
echo "--- 匹配次数: $COUNT (期望 2) ---"
if [ "$COUNT" -eq 2 ]; then
  echo "PASS: backend+worker 注入同一密钥"
else
  echo "FAIL"
  exit 1
fi
