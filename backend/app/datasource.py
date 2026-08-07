"""数据源连接管理：根据 ORM 记录构建 SQLAlchemy Engine。"""
from __future__ import annotations

from sqlalchemy import create_engine, text

from .security import decrypt_secret


def build_engine_from_record(ds) -> object:
    """根据 DataSource ORM 记录构建 engine。db_type: mysql / postgresql / sqlite"""
    pwd = decrypt_secret(ds.password_encrypted) if ds.password_encrypted else ""
    if ds.db_type == "mysql":
        url = f"mysql+pymysql://{ds.username}:{pwd}@{ds.host}:{ds.port or 3306}/{ds.database}?charset=utf8mb4"
    elif ds.db_type == "postgresql":
        url = f"postgresql+psycopg://{ds.username}:{pwd}@{ds.host}:{ds.port or 5432}/{ds.database}"
    elif ds.db_type == "sqlite":
        url = f"sqlite:///{ds.options.get('path', ds.database)}"
    else:
        raise ValueError(f"不支持的数据库类型: {ds.db_type}")
    return create_engine(url, pool_pre_ping=True)


def test_connection(ds) -> tuple[bool, str]:
    """测试连接：执行 SELECT 1。"""
    try:
        engine = build_engine_from_record(ds)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, "连接成功"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def build_engine_map(datasource_records: list) -> dict[int, object]:
    """批量构建 {ds_id: engine}，供引擎使用。"""
    return {ds.id: build_engine_from_record(ds) for ds in datasource_records}
