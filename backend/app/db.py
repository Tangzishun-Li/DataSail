"""元数据库：SQLAlchemy 2.x。生产 PostgreSQL，测试/本地 SQLite。"""
from __future__ import annotations

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.schema import CreateIndex

from .config import settings


class Base(DeclarativeBase):
    pass


def build_engine(url: str | None = None):
    url = url or settings.database_url
    kwargs: dict = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        # Run27-A：DB 级运行互斥（flow_run_locks 认领）依赖 SQLite WAL——
        # 认领用独立连接即时提交，WAL 下读者（请求会话）不阻塞写者提交；
        # 写锁等待放宽到 30s（默认 5s 在多 worker/多副本竞争认领时易误报
        # database is locked）。WAL 对 :memory: 库为 no-op，不会报错。
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, connection_record):  # noqa: ARG001
            dbapi_connection.execute("PRAGMA journal_mode=WAL")
            dbapi_connection.execute("PRAGMA synchronous=NORMAL")

    return engine


engine = build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def configure(url: str | None = None):
    """运行时切换元数据库（测试用）。重建 engine 与 SessionLocal。"""
    global engine, SessionLocal
    # 先建立新引擎，再释放旧连接池占用的 SQLite 文件句柄。
    next_engine = build_engine(url)
    engine.dispose()
    engine = next_engine
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """建表 + 轻量迁移（存量库补列）+ 默认管理员。"""
    from . import models  # noqa: F401  # 注册 ORM
    from .security import hash_password

    Base.metadata.create_all(bind=engine)
    _migrate_columns()
    # Run27-A：进程启动即回收孤儿运行锁（本实例遗留锁 + 超时锁），
    # 进程崩溃残留的 running 互斥不阻塞流程重新触发（见 runner.reclaim_orphan_locks）
    from .runner import reclaim_orphan_locks

    reclaim_orphan_locks()
    with SessionLocal() as db:
        if db.query(models.User).count() == 0:
            # O4：默认管理员用默认/配置密码创建，必须强制首登改密（默认口令漏洞基线）。
            # 无论 admin_password 是否被显式覆盖都置位：新建部署统一走「首登改密」流程。
            db.add(models.User(
                username=settings.admin_username,
                password_hash=hash_password(settings.admin_password),
                is_admin=True,
                must_change_password=True,
            ))
            db.commit()
        _backfill_owners(db)
        # F7：启动即做一次 Key 预警扫描（即将过期/已过期/用量接近上限），
        # 无 Celery beat 的部署也能在进程启动时收到站内通知
        from .notify import scan_key_warnings

        scan_key_warnings(db)
        db.commit()


# 二期「多用户权限」新增列：存量库 create_all 不会补列，需要 ALTER TABLE
# 注：新增「表」（如 I3 的 webhook_deliveries）无需在此登记——init_db 的
# create_all 对新表幂等建表（models 注册即建）；此表仅用于存量库补列。
_MIGRATE_COLUMNS = {
    "users": {
        "is_active": "BOOLEAN NOT NULL DEFAULT 1",
        # S1 设置页：昵称 / 邮箱（存量库补列；邮箱唯一性走应用层校验，SQLite 无法 ADD COLUMN 带 UNIQUE）
        "nickname": "VARCHAR(64)",
        "email": "VARCHAR(128)",
        # W2 用户零登录追踪：存量库补列（NULL = 从未登录，不回填）
        "last_login_at": "DATETIME",
        # Run30-D 最后登录来源 IP：存量库补列（NULL = 从未登录，不回填）
        "last_login_ip": "VARCHAR(64)",
        # O4：强制改密标志。存量库默认 0（不强制老部署改密），仅新建默认管理员置位
        "must_change_password": "BOOLEAN NOT NULL DEFAULT 0",
        # Run29-A 登录失败锁定：连续失败计数 / 锁定截止时间（存量库补列；
        # 默认 0 = 无失败、NULL = 未锁定，升级不误伤存量账号）
        "failed_login_count": "INTEGER NOT NULL DEFAULT 0",
        "locked_until": "DATETIME",
        # Run36-A token 撤销版本号：存量库补列（默认 0 = 未撤销过，升级不踢人）
        "token_version": "INTEGER NOT NULL DEFAULT 0",
        # Run41-A 两步验证：存量库补列（默认未启用，升级不改变任何账号行为）
        "totp_secret": "VARCHAR(64)",
        "totp_enabled": "BOOLEAN NOT NULL DEFAULT 0",
        # Run42-B 一次性恢复码：存量库补列（NULL → 读取为 [] = 未生成，升级零行为变化）
        "totp_backup_codes": "JSON",
        # Run41-F 通知按流程订阅：存量库补列（NULL → 序列化/读取为 [] = 全收，行为不变）
        "notify_subscriptions": "JSON",
        # Run52-E 通知免打扰时段：存量库补列（NULL = 未设置 = 免打扰关闭，行为不变）
        "quiet_start_min": "INTEGER",
        "quiet_end_min": "INTEGER",
        # P9-3 企业 SSO：存量库补列（NULL = 本地密码登录，升级零行为变化）
        "sso_provider": "VARCHAR(128)",
        "sso_subject": "VARCHAR(255)",
    },
    # F4 数据源标签：存量库补列（JSON 列表，默认 []）
    # H3 数据源健康状态：存量库补列（NULL = 从未测试）
    # Run40-E 数据源级脱敏配置：存量库补列（JSON 字符串数组，NULL → DataSourceOut 序列化为 []）
    "datasources": {
        "owner_id": "INTEGER",
        "tags": "JSON",
        "last_tested_at": "DATETIME",
        "last_test_ok": "BOOLEAN",
        "mask_fields": "JSON",
        # orgspace P1-A 组织归属（NULL=个人空间，现状语义完全不变；非空=组织资源；
        # 外键约束不随补列携带，SQLite ADD COLUMN 限制，引用完整性由应用层保证）
        "org_id": "INTEGER",
    },
    # F9：流程星标收藏（列表置顶）
    # H6：软删除回收站（deleted_at 非空 = 已删除，存量库补列）
    # Run27-E：开放端口下架开关（存量库补列；默认 0 = 开放端口可用）
    # Run31-D：流程标签（存量库补列；JSON 列表，默认 NULL → FlowOut 序列化为 []）
    "flows": {"owner_id": "INTEGER", "starred": "BOOLEAN NOT NULL DEFAULT 0", "deleted_at": "DATETIME", "open_disabled": "BOOLEAN NOT NULL DEFAULT 0", "tags": "JSON", "org_id": "INTEGER"},
    "api_keys": {
        "owner_id": "INTEGER",
        # H2 使用审计：存量库补列（空 = 从未使用）
        "last_used_at": "DATETIME",
        "last_used_source": "VARCHAR(16)",
        # Run29-E 来源 IP 白名单：存量库补列（NULL = 不限来源，与空数组同语义）
        "allow_ips": "JSON",
        # Run35-D 多流程白名单：存量库补列（NULL = 未设置，按 flow_id 旧字段语义兜底）
        "flow_ids": "JSON",
        # orgspace P1-A 组织归属（NULL=个人空间；同上应用层保证外键）
        "org_id": "INTEGER",
    },
    # Run 13：定时任务失败重试
    # Run30-F：连续失败熔断计数（存量库补列；默认 0 = 无失败，升级不误伤在跑任务）
    "flow_schedules": {
        "owner_id": "INTEGER",
        "max_retries": "INTEGER NOT NULL DEFAULT 0",
        "retry_delay_minutes": "INTEGER NOT NULL DEFAULT 5",
        "retries_used": "INTEGER NOT NULL DEFAULT 0",
        "consecutive_failures": "INTEGER NOT NULL DEFAULT 0",
        # Run35-F：调度级失败外部通知开关（存量库补列；默认 1 = 沿用全局推送现状）
        "notify_on_failure": "BOOLEAN NOT NULL DEFAULT 1",
        # Run40-C：调度时区（存量库补列；默认 'Asia/Shanghai' = 升级后行为不变）
        "tz": "VARCHAR(64) NOT NULL DEFAULT 'Asia/Shanghai'",
        # Run41-B：调度链下游流程（存量库补列；NULL = 不触发下游，升级零行为变化）
        "downstream_flow_id": "INTEGER",
        # Run44-B：跳过下一次运行（存量库补列；默认 0 = 不跳过，升级零行为变化）
        "skip_next_run": "BOOLEAN NOT NULL DEFAULT 0",
        # Run46-C：调度备注（存量库补列；默认 '' = 无备注，升级零行为变化）
        "description": "VARCHAR(512) NOT NULL DEFAULT ''",
        # orgspace P1-A 组织归属（NULL=个人空间；同上应用层保证外键）
        "org_id": "INTEGER",
    },
    # L1（Run 19）：Webhook 投递签名密钥（Fernet 加密存储 + 展示前缀）
    # Run39-B：连续失败熔断计数（存量库补列；默认 0 = 无失败，升级不误伤存量 Webhook）
    "flow_webhooks": {
        "secret_enc": "VARCHAR(512)",
        "secret_prefix": "VARCHAR(16)",
        "secret_created_at": "DATETIME",
        "consecutive_failures": "INTEGER NOT NULL DEFAULT 0",
        # Run48-D：可选自定义校验请求头（存量库补列；NULL = 未配置，升级零行为变化）
        "require_header_name": "VARCHAR(64)",
        "require_header_value_enc": "VARCHAR(512)",
        # Run50-A：出站自定义请求头（存量库补列；NULL → 读取为 {} = 不携带，升级零行为变化）
        "custom_headers": "JSON",
    },
    # Run36-B：Webhook 投递手动重试——关联运行 + 重试标记（存量库补列；
    # 老记录 run_id/retried_at 为 NULL：不可重试，前端不显示「重试」按钮）
    # Run37-C：投递请求体快照 + 调用方 IP（存量库补列，老记录为 NULL：
    # 无快照，详情弹窗显示「无请求体快照」）
    "webhook_deliveries": {
        "run_id": "INTEGER",
        "retried_at": "DATETIME",
        "request_body": "TEXT",
        "ip": "VARCHAR(64)",
    },
    # Run 13：运行详情页（完整入参 / 节点耗时瀑布）+ S2 运行详情快照 + D2 数据对账快照
    # L2：运行取消标记（取消端点落库双保险）
    # L3：定时任务归属列（存量库补列；旧定时运行记录为 NULL，不回填）
    "flow_runs": {
        "schedule_id": "INTEGER",
        "params": "JSON",
        "output": "JSON",
        "node_durations": "JSON",
        # S2：运行详情快照（脱敏入参 / 输出预览），存量库补列
        "request_params_masked": "JSON",
        "output_preview": "JSON",
        # Run32-B：节点最终 SQL 回显（参数渲染后，含真实值——敏感，仅 owner/管理员可见）
        "node_sqls": "JSON",
        # D2：结果快照（≤100 行全量 / 超限摘要），存量库补列
        "result_snapshot": "JSON",
        # L2：取消请求标记（存量库补列；默认 0 = 未请求取消）
        "cancel_requested": "BOOLEAN NOT NULL DEFAULT 0",
    },
    # W3 测试用例结果持久化：最近一次运行结果（存量库补列；NULL = 从未跑过）
    "flow_testcases": {
        "last_pass": "BOOLEAN",
        "last_run_at": "DATETIME",
        # Run58-B 来源运行 id（从运行详情「存为测试用例」生成时记录；NULL = 手工创建；幂等键）
        "source_run_id": "INTEGER",
        # orgspace P1-A 组织归属（NULL=个人空间；同上应用层保证外键）
        "org_id": "INTEGER",
    },
    # Run53-A 采纳实际输出为期望：运行历史补实际输出 records 列（存量库补列；
    # NULL = 旧历史无记录，accept-actual 返回 409 引导先运行一次）
    "flow_testcase_runs": {"records": "JSON"},
    # Run29-D 分享访问统计：存量库补列（默认 0 = 未被访问；与 Run29-E apikeys 加列不同表）
    # Run30-E 分享访问码保护：存量库补列（NULL = 未设访问码，行为不变）
    # Run37-D 分享最后访问时间：存量库补列（NULL = 从未被成功查看，不回填）
    # Run52-C 分享链接密码保护：存量库补列（NULL = 未设密码，行为不变）
    "flow_shares": {
        "view_count": "INTEGER NOT NULL DEFAULT 0",
        "access_code_hash": "VARCHAR(128)",
        "last_viewed_at": "DATETIME",
        "password_hash": "VARCHAR(256)",
    },
    # Run42-C 发布版本备注：存量库补列（NULL = 老版本无说明，前端显示「—」，行为不变）
    "flow_versions": {"note": "VARCHAR(500)"},
    # Run50-B：文件重命名 / 替换上传——替换时间（存量库补列 NULL = 从未替换过，行为不变）
    "file_assets": {"updated_at": "DATETIME", "org_id": "INTEGER"},
    # P5-6：回复数据归档——归档时间标记（存量库补列 NULL = 未归档，查询默认排除）
    # P5-3 回复软删除：存量库补列（NULL = 未删除，升级零行为变化）
    # P8-2 离线填写幂等键：存量库补列（NULL = 非离线提交，升级零行为变化）
    # P9-5 部门关联（存量库补列；NULL = 未关联部门，升级零行为变化）
    "form_responses": {"archived_at": "DATETIME", "deleted_at": "DATETIME", "client_nonce": "VARCHAR(64)", "department_id": "INTEGER"},
    # P7-1：表单 OpenAPI 文档开关（存量库补列 NULL = 启用，升级零行为变化）
    # P7-1：表单 OpenAPI 文档开关（存量库补列 NULL = 启用，升级零行为变化）
    # P11-4 表单回收站：软删除标记 + 彻底删除时间点（存量库补列 NULL = 未删除，升级零行为变化）
    "forms": {"openapi_enabled": "BOOLEAN", "deleted_at": "DATETIME", "purge_at": "DATETIME", "org_id": "INTEGER"},
    # P11-1 模板市场：模板发布三列（存量库补列；默认 is_public=0/downloads=0/
    # published_at NULL = 未发布，升级零行为变化；幂等 ALTER，跑两次不炸）
    "form_templates": {
        "is_public": "INTEGER NOT NULL DEFAULT 0",
        "published_at": "DATETIME",
        "downloads": "INTEGER NOT NULL DEFAULT 0",
    },
}


def _existing_columns(conn, table: str) -> set[str]:
    if engine.dialect.name == "postgresql":
        rows = conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = :t"
            ),
            {"t": table},
        )
        return {r[0] for r in rows}
    rows = conn.execute(text(f"PRAGMA table_info({table})"))
    return {r[1] for r in rows}


def _migrate_columns() -> None:
    """为存量库补充二期新增列（幂等；新库 create_all 已含这些列，自动跳过）。"""
    with engine.begin() as conn:
        tables_sql = (
            "SELECT name FROM sqlite_master WHERE type='table'"
            if engine.dialect.name != "postgresql"
            else "SELECT tablename AS name FROM pg_tables WHERE schemaname='public'"
        )
        tables = {r[0] for r in conn.execute(text(tables_sql))}
        for table, cols in _MIGRATE_COLUMNS.items():
            if table not in tables:
                continue
            existing = _existing_columns(conn, table)
            for col, ddl in cols.items():
                if col not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}"))
        # 新表随 create_all 建索引。旧 PostgreSQL 库由部署方按需在线建索引，
        # 不让多个应用进程在启动时抢锁，具体操作见 docs/database-indexes.md。
        if engine.dialect.name == "sqlite":
            from .models import RUN_SCHEDULE_INDEX, RUN_STATUS_INDEX, SCHEDULE_DUE_INDEX

            for index in (RUN_STATUS_INDEX, RUN_SCHEDULE_INDEX, SCHEDULE_DUE_INDEX):
                table = index.table.name
                if table not in tables:
                    continue
                exists = conn.scalar(
                    text("SELECT 1 FROM sqlite_master WHERE type='index' AND name=:name"),
                    {"name": index.name},
                )
                if not exists and set(index.columns.keys()) <= _existing_columns(conn, table):
                    conn.execute(CreateIndex(index, if_not_exists=True))


def _backfill_owners(db) -> None:
    """存量资源（owner_id IS NULL）归属首个管理员，保证升级后仍可见、可管理。"""
    from . import models

    admin = db.query(models.User).filter(models.User.is_admin.is_(True)).order_by(models.User.id).first()
    if admin is None:
        return
    for model in (models.DataSource, models.Flow, models.ApiKey, models.FlowSchedule):
        db.query(model).filter(model.owner_id.is_(None)).update(
            {model.owner_id: admin.id}, synchronize_session=False
        )
    db.commit()
