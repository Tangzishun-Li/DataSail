"""数据源连接管理：根据 ORM 记录构建 SQLAlchemy Engine。"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote_plus

from sqlalchemy import Engine, create_engine, inspect, text

from .security import decrypt_secret

# W1 SQL 护栏：网络型数据库连接超时（秒）。数据库挂起时开放端口请求不再无限挂死。
DEFAULT_CONNECT_TIMEOUT = 10


def _effective_connect_timeout(ds) -> int:
    """Run39-E 连接超时（秒）：options.connect_timeout 优先，缺省/非法值回退默认。

    API 层已校验 1-300 正整数；此处防御存量/直写库的脏值（与 API 同语义：仅 int
    有效，bool 是 int 子类需排除，float/str 一律回退默认）。
    """
    raw = (ds.options or {}).get("connect_timeout")
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        return DEFAULT_CONNECT_TIMEOUT
    return raw


def build_engine_from_record(ds) -> Engine:
    """根据 DataSource ORM 记录构建 engine。db_type: mysql / postgresql / sqlite / mssql

    用户名/密码/库名一律 URL 编码：密码含 @ : / % 等特殊字符时，
    不编码会让 SQLAlchemy 解析错位（报 ValueError 并把密码片段带进错误信息），
    编码后连接串才是合法的。
    """
    pwd = decrypt_secret(ds.password_encrypted) if ds.password_encrypted else ""
    user = quote_plus(ds.username)
    passwd = quote_plus(pwd)
    # W1 SQL 护栏：连接超时（秒）走 URL query 参数——pymysql/psycopg 都会把 query
    # 并入连接参数（connect_timeout 覆盖 TCP 握手/认证阶段）。SQLite 本地文件无连接超时。
    connect_timeout = _effective_connect_timeout(ds)
    if ds.db_type == "mysql":
        url = f"mysql+pymysql://{user}:{passwd}@{ds.host}:{ds.port or 3306}/{quote_plus(ds.database)}?charset=utf8mb4&connect_timeout={connect_timeout}"
    elif ds.db_type == "postgresql":
        url = f"postgresql+psycopg://{user}:{passwd}@{ds.host}:{ds.port or 5432}/{quote_plus(ds.database)}?connect_timeout={connect_timeout}"
    elif ds.db_type == "mssql":
        # Run40-D SQL Server：pymssql 无 connect_timeout 参数名，等价语义是 login_timeout
        # （覆盖 TCP 握手/登录阶段，秒）；charset=utf8 让 FreeTDS 走 UTF-8 收发中文。
        # SQLAlchemy mssql+pymssql 方言会把 URL query 原样并入 pymssql.connect() 参数。
        url = f"mssql+pymssql://{user}:{passwd}@{ds.host}:{ds.port or 1433}/{quote_plus(ds.database)}?charset=utf8&login_timeout={connect_timeout}"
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


def build_engine_map(datasource_records: list) -> dict[int, Engine]:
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


def list_table_structure(ds) -> list[dict[str, Any]]:
    """列出数据源的表结构：表名 + 每表字段（名称/类型/可空/主键/默认值）+ 行数。

    用 SQLAlchemy Inspector 统一四种方言（mysql/pg 走 information_schema，
    sqlite 走 sqlite_master + PRAGMA table_info，mssql 走 sys 目录视图），
    单条代码路径无需分叉。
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
