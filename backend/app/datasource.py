"""数据源连接管理：根据 ORM 记录构建 SQLAlchemy Engine。"""
from __future__ import annotations

from typing import Any

from sqlalchemy import create_engine, inspect, text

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


def list_table_structure(ds) -> list[dict[str, Any]]:
    """列出数据源的表结构：表名 + 每表字段（名称/类型/可空/主键/默认值）+ 行数。

    用 SQLAlchemy Inspector 统一三种方言（mysql/pg 走 information_schema，
    sqlite 走 sqlite_master + PRAGMA table_info），单条代码路径无需分叉。
    行数用 COUNT(*) 统计，单表失败时置 null 不阻断整体返回。
    """
    engine = build_engine_from_record(ds)
    quote = engine.dialect.identifier_preparer.quote
    inspector = inspect(engine)
    tables: list[dict[str, Any]] = []
    for name in inspector.get_table_names():
        columns = [
            {
                "name": col["name"],
                "type": str(col["type"]),
                "nullable": bool(col.get("nullable", True)),
                "primary_key": bool(col.get("primary_key", False)),
                "default": col.get("default"),
            }
            for col in inspector.get_columns(name)
        ]
        row_count: int | None = None
        try:
            with engine.connect() as conn:
                row_count = conn.execute(text(f"SELECT COUNT(*) FROM {quote(name)}")).scalar_one()
        except Exception:  # noqa: BLE001 —— 行数失败不阻断表结构
            row_count = None
        tables.append({"name": name, "row_count": row_count, "columns": columns})
    return tables
