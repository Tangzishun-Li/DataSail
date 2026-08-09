FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

COPY pyproject.toml ./
# --only-binary=:all: 强制只装预编译 wheel，避免 arm64 交叉构建时源码编译
# （psycopg[binary]/cryptography/pydantic-core 等均有 cp312 manylinux wheel；
#  若某包缺 arm64 wheel 会在此显式报错而非静默源码编译）。
# 依赖清单与 pyproject.toml dependencies 保持一致；croniter 为 scheduler.py 所需
# （celery beat 调度），早期镜像漏装会导致 import app.main 时 ModuleNotFoundError。
# httpx 为 app/routers/ai.py（E4 AI 辅助生成）运行时依赖，漏装同样会导致导入失败。
RUN pip install --no-cache-dir --only-binary=:all: fastapi "uvicorn[standard]" "sqlalchemy>=2.0" "pydantic>=2.7" \
    "pydantic-settings" "cryptography" "PyJWT" "celery[redis]" "redis" "sqlparse" "croniter>=2.0" \
    "psycopg[binary]" "PyMySQL" "python-multipart" "email-validator" "openpyxl>=3.1" "httpx"

COPY app ./app

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
