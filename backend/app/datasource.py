"""数据源连接管理：根据 ORM 记录构建 SQLAlchemy Engine。"""
from __future__ import annotations

from urllib.parse import quote_plus

from sqlalchemy import create_engine, text

from .security import decrypt_secret


def build_engine_from_record(ds) -> object:
    """根据 DataSource ORM 记录构建 engine。db_type: mysql / postgresql / sqlite

    用户名/密码/库名一律 URL 编码：密码含 @ : / % 等特殊字符时，
    不编码会让 SQLAlchemy 解析错位（报 ValueError 并把密码片段带进错误信息），
    编码后连接串才是合法的。
    """
    pwd = decrypt_secret(ds.password_encrypted) if ds.password_encrypted else ""
    user = quote_plus(ds.username)
    passwd = quote_plus(pwd)
    if ds.db_type == "mysql":
        url = f"mysql+pymysql://{user}:{passwd}@{ds.host}:{ds.port or 3306}/{quote_plus(ds.database)}?charset=utf8mb4"
    elif ds.db_type == "postgresql":
        url = f"postgresql+psycopg://{user}:{passwd}@{ds.host}:{ds.port or 5432}/{quote_plus(ds.database)}"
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


def safe_connection_provider(engine_map: dict[int, object]):
    """把 {ds_id: engine} 包装成 ConnectionProvider：引用已删除/不可见的数据源时
    给出友好报错（而不是 KeyError 裸崩/500）。

    流程发布后数据源被删除是常见场景：开放端口 / webhook / 定时 / 回归
    统一走这里，错误会以「数据源 #N 不存在或无权访问」返回给调用方。
    """

    def provider(ds_id: int):
        engine = engine_map.get(ds_id)
        if engine is None:
            raise RuntimeError(
                f"数据源 #{ds_id} 不存在或无权访问，请先在「数据源」页创建/检查"
            )
        return engine

    return provider
