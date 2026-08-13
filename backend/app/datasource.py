"""数据源连接管理：根据 ORM 记录构建 SQLAlchemy Engine。"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote_plus

from sqlalchemy import Engine, create_engine, inspect, text

from .security import decrypt_secret

# W1 SQL 护栏：网络型数据库连接超时（秒）。数据库挂起时开放端口请求不再无限挂死。
DEFAULT_CONNECT_TIMEOUT = 10

# Run43-A SSL/TLS：数据源连接加密模式（走 options JSON，默认 none 行为不变）
SSL_MODES = ("none", "require", "verify-ca")


def _effective_connect_timeout(ds) -> int:
    """Run39-E 连接超时（秒）：options.connect_timeout 优先，缺省/非法值回退默认。

    API 层已校验 1-300 正整数；此处防御存量/直写库的脏值（与 API 同语义：仅 int
    有效，bool 是 int 子类需排除，float/str 一律回退默认）。
    """
    raw = (ds.options or {}).get("connect_timeout")
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        return DEFAULT_CONNECT_TIMEOUT
    return raw


def _ssl_query_params(ds) -> str:
    """Run43-A SSL/TLS：按 options.ssl_mode 生成 URL query 参数（& 前缀，空 = 不追加）。

    ssl_mode: none（默认，不加密，行为与旧版一致）/ require（必须加密）/ verify-ca
    （加密 + 用 ssl_ca 指定的 CA 校验证书链）。sqlite 本地文件一律忽略。
    安全说明：verify-ca 时 ssl_ca 必须是后端进程所在容器/服务器上可读的 CA 证书
    文件路径（Docker 部署挂载方式见 docs/build-docker.md），不是前端浏览器路径。

    各驱动实测语义（SQLAlchemy 2.0.51 方言行为）：
    - mysql+pymysql：SQLAlchemy 会把 ssl_ca / ssl_check_hostname 等 query 参数转成
      ssl={...} dict 传给 pymysql.connect()。verify-ca → ssl_ca=路径&ssl_check_hostname=false
      （CERT_REQUIRED 校验证书链、不校验主机名，与 PostgreSQL verify-ca 语义一致，
      适配内网自签 CA 证书 CN 与连接地址不一致的场景）；require → ssl_verify_cert=0
      （mysqlclient 兼容参数，pymysql 据此落到 CERT_NONE：加密但不校验证书）。
      注意：ssl_verify_cert 不能与 ssl_ca 同传——pymysql 收到 ssl_verify_cert 时会
      用 {"ca": None, ...} 覆盖整个 ssl dict，自定义 CA 会被静默丢弃（实测验证）。
    - postgresql+psycopg：sslmode=require / verify-ca，verify-ca 时带 sslrootcert=ssl_ca。
    - mssql+pymssql：encrypt=yes（SQL Server 强制 TLS；FreeTDS 走系统 CA 存储，
      无自定义 CA 参数，verify-ca 与 require 的 URL 相同）。
    """
    mode = (ds.options or {}).get("ssl_mode") or "none"
    if mode == "none" or ds.db_type == "sqlite":
        return ""
    ssl_ca = (ds.options or {}).get("ssl_ca") or ""
    if ds.db_type == "mysql":
        if mode == "verify-ca":
            # API 层已强制 verify-ca 必须带非空 ssl_ca；此处兜底直写库的脏值：
            # 空 CA 若照常拼 ssl_ca= 会被 SQLAlchemy 丢弃（CERT_NONE 静默降级），
            # 退化为 require（加密不校验）至少不误导用户以为在校验。
            if not ssl_ca:
                return "&ssl_verify_cert=0"
            return f"&ssl_ca={quote_plus(ssl_ca)}&ssl_check_hostname=false"
        return "&ssl_verify_cert=0"
    if ds.db_type == "postgresql":
        if mode == "verify-ca":
            return f"&sslmode=verify-ca&sslrootcert={quote_plus(ssl_ca)}"
        return "&sslmode=require"
    if ds.db_type == "mssql":
        return "&encrypt=yes"
    return ""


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
    # Run43-A SSL/TLS：按 options.ssl_mode 追加连接加密参数（none 时为空串，行为与旧版一致）
    ssl_query = _ssl_query_params(ds)
    if ds.db_type == "mysql":
        url = f"mysql+pymysql://{user}:{passwd}@{ds.host}:{ds.port or 3306}/{quote_plus(ds.database)}?charset=utf8mb4&connect_timeout={connect_timeout}{ssl_query}"
    elif ds.db_type == "postgresql":
        url = f"postgresql+psycopg://{user}:{passwd}@{ds.host}:{ds.port or 5432}/{quote_plus(ds.database)}?connect_timeout={connect_timeout}{ssl_query}"
    elif ds.db_type == "mssql":
        # Run40-D SQL Server：pymssql 无 connect_timeout 参数名，等价语义是 login_timeout
        # （覆盖 TCP 握手/登录阶段，秒）；charset=utf8 让 FreeTDS 走 UTF-8 收发中文。
        # SQLAlchemy mssql+pymssql 方言会把 URL query 原样并入 pymssql.connect() 参数。
        url = f"mssql+pymssql://{user}:{passwd}@{ds.host}:{ds.port or 1433}/{quote_plus(ds.database)}?charset=utf8&login_timeout={connect_timeout}{ssl_query}"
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


def explain_plan(ds, sql: str) -> dict[str, Any]:
    """Run52-A：执行 EXPLAIN 并返回 {columns, rows}（只走优化器，不执行查询本身）。

    sqlite → EXPLAIN QUERY PLAN（4 列 id/parent/notused/detail，计划树信息在 detail 列）；
    postgresql / mysql → EXPLAIN <sql>（原生列）。调用方已保证 sql 通过只读校验
    （SELECT/WITH 系、无写关键字）。EXPLAIN 无数据扫描，超时风险仅限连接阶段
    （建引擎时已带 connect_timeout，见 build_engine_from_record）。
    返回值 JSON 安全：非标量单元格（bytes/Decimal 等）统一转 str。
    """
    engine = build_engine_from_record(ds)
    if ds.db_type == "sqlite":
        stmt = f"EXPLAIN QUERY PLAN {sql}"
    else:
        stmt = f"EXPLAIN {sql}"
    with engine.connect() as conn:
        result = conn.execute(text(stmt))
        columns = list(result.keys())
        rows = [[_json_safe(v) for v in row] for row in result]
    return {"columns": columns, "rows": rows}


def _json_safe(v: Any) -> Any:
    """EXPLAIN 单元格 JSON 安全化：None/标量原样，其余（bytes/Decimal/date…）转 str。"""
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    return str(v)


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


class TableNotListedError(ValueError):
    """Run52-B：表名不在数据源表清单白名单中（422）。"""


class TableMissingError(RuntimeError):
    """Run52-B：白名单命中但查询时表已不存在（404，表被并发删除的竞态）。"""


def _json_scalar(value: Any) -> Any:
    """Run52-B：预览单元格值转 JSON 可序列化标量。

    None/str/int/float/bool 原样返回；bytes 按 UTF-8 解码（失败兜底 str）；
    其余（datetime/date/Decimal/UUID 等）统一 str()。与引擎缓存层
    _json_default 同思路，保证 FastAPI JSON 响应不因非标量值 500。
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (bytes, bytearray)):
        try:
            return bytes(value).decode("utf-8")
        except UnicodeDecodeError:
            return str(value)
    if isinstance(value, memoryview):
        return _json_scalar(value.tobytes())
    return str(value)


def _like_pattern(s: str) -> str:
    """Run53-D：LIKE 模糊模式——转义通配符 %/_ 与转义符本身，按字面量匹配。

    与 Run51-B shares 同款实现（files/runs/notifications 亦同）：关键词含
    %/_/\\ 时按字面量匹配，防通配符注入（搜「100%」不会退化成匹配全部行），
    配合 SQL 层 ESCAPE '\\' 生效。
    """
    escaped = s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def preview_table_rows(
    ds, table_name: str, limit: int = 50, keyword: str | None = None
) -> dict[str, Any]:
    """Run52-B：表数据预览——前 limit 行 + 总行数，纯 SELECT 不落任何历史。

    Run53-D：新增可选 keyword 过滤——非空（strip 后）时在 SQL 层加 WHERE 子句，
    对该表全部列做 LIKE 子串匹配（列名取自表结构信息后逐一参数化绑定，
    关键字含 %/_/\\ 按字面量转义，严禁字符串拼接）。total 同步为过滤后行数
    （与过滤语义一致）；空串/纯空白 = 不过滤（与缺省行为一致）。

    方言：postgresql 用 ILIKE（大小写不敏感）；sqlite 用 LIKE（原生对 ASCII
    大小写不敏感，等效 ILIKE 语义）；mysql / mssql 用 LIKE（默认 collation
    大小写不敏感）；mssql 保持 SELECT TOP n 分支。ESCAPE 字面量注意 MySQL
    字符串转义差异：mysql 需 '\\\\'（文本两个反斜杠 = 一个转义符），其余
    方言 '\\' 即单个反斜杠。

    安全：表名白名单 = list_table_structure 返回的表名（同一 inspector 来源，
    仅列出的表可预览，杜绝注入）；SQL 中的表名/列名一律用方言
    identifier_preparer 引号转义（含空格/保留字的表名可正确执行）。
    total 复用 /tables 的 COUNT 口径（list_table_structure 的 row_count，
    失败时为 None 不阻断）；过滤时改为执行同 WHERE 的 COUNT(*)。
    """
    engine = build_engine_from_record(ds)
    structure = list_table_structure(ds)
    by_name = {t["name"]: t for t in structure}
    if table_name not in by_name:
        raise TableNotListedError(f"表「{table_name}」不在该数据源的表清单中（请先刷新表结构）")
    quote = engine.dialect.identifier_preparer.quote
    qname = quote(table_name)
    kw = (keyword or "").strip()
    where_sql = ""
    params: dict[str, Any] = {}
    if kw:
        cols = [c["name"] for c in by_name[table_name]["columns"]]
        op = "ILIKE" if engine.dialect.name == "postgresql" else "LIKE"
        escape_lit = "\\\\" if engine.dialect.name == "mysql" else "\\"
        if cols:
            where_sql = " OR ".join(f"{quote(c)} {op} :kw ESCAPE '{escape_lit}'" for c in cols)
        else:  # 无列表（SQL 中理论上不存在）防御：过滤结果恒为空
            where_sql = "1=0"
        params = {"kw": _like_pattern(kw)}
    if engine.dialect.name == "mssql":
        sql = f"SELECT TOP {limit} * FROM {qname}" + (f" WHERE {where_sql}" if where_sql else "")
    else:
        sql = f"SELECT * FROM {qname}" + (f" WHERE {where_sql}" if where_sql else "") + f" LIMIT {limit}"
    columns = [{"name": c["name"], "type": c["type"]} for c in by_name[table_name]["columns"]]
    try:
        with engine.connect() as conn:
            rows = [[_json_scalar(v) for v in row] for row in conn.execute(text(sql), params).fetchall()]
            if where_sql:
                total = conn.execute(
                    text(f"SELECT COUNT(*) FROM {qname} WHERE {where_sql}"), params
                ).scalar_one()
            else:
                total = by_name[table_name]["row_count"]
    except Exception as exc:  # noqa: BLE001 —— 白名单命中但表已被并发删除等竞态
        lowered = str(exc).lower()
        if "no such table" in lowered or "doesn't exist" in lowered or "does not exist" in lowered:
            raise TableMissingError(f"表「{table_name}」不存在或已被删除") from exc
        raise
    return {"columns": columns, "rows": rows, "total": total}
