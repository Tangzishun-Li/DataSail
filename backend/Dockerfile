FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

COPY pyproject.toml ./
RUN pip install --no-cache-dir fastapi "uvicorn[standard]" "sqlalchemy>=2.0" "pydantic>=2.7" \
    "pydantic-settings" "cryptography" "PyJWT" "celery[redis]" "redis" "sqlparse" \
    "psycopg[binary]" "PyMySQL" "python-multipart" "email-validator" "openpyxl>=3.1"

COPY app ./app

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
