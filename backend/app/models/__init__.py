"""SQLAlchemy ORM 模型。"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean, DateTime, ForeignKey, Index, Integer, JSON, LargeBinary, String, Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    nickname: Mapped[str | None] = mapped_column(String(64), nullable=True)  # 设置页：昵称
    email: Mapped[str | None] = mapped_column(String(128), nullable=True)  # 设置页：邮箱（应用层唯一性校验）
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)  # 禁用后不能登录
    # O4：强制改密标志。仅新建的默认管理员置位；改密成功后清零。
    # 存量库迁移默认 False（不强制老部署）；管理员重置他人密码不清零（被重置者下次登录仍需改密）。
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # W2 最后登录时间：登录成功时更新；NULL = 从未登录（管理员可在用户列表识别僵尸账号）
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # W2 用户零登录追踪：最近一次登录成功时间（NULL = 从未登录，僵尸账号排查）
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Run30-D 最后登录来源 IP：登录成功时更新（NULL = 从未登录）；管理员可在用户列表识别异地/异常登录
    last_login_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Run29-A 登录失败锁定：连续失败计数（成功登录/锁定期满清零）与锁定截止时间
    # （NULL = 未锁定；锁定期内即使密码正确也拒绝 423）。DB 持久化，重启不丢。
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Run36-A token 撤销版本号：管理员强制下线时 +1，JWT 签发把当时版本编码进
    # 自定义 claim tv，get_current_user 解码时比对不一致即 401——被踢用户的所有
    # 旧 token（含未过期）立即失效；重新登录签发新版本 token 恢复访问。
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    # Run41-A 两步验证（TOTP）：totp_secret 为 base32 无填充 secret（NULL = 未设置），
    # totp_enabled 为是否已绑定生效。两者分开：setup 生成 secret 后先落库（未启用），
    # enable 用验证码确认后才置位；disable 需验证当前验证码并清空两者。
    totp_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # Run42-B 一次性恢复码：sha256 哈希列表（明文绝不落库），仅 2fa/verify 校验时
    # 命中即删（一次性）；重新生成整体替换（旧码全部作废）。空/None = 未生成或用尽。
    totp_backup_codes: Mapped[list] = mapped_column(JSON, default=list)
    # Run41-F 通知按流程订阅：flow_id 数组（只收这些流程的失败通知）。
    # 空/None = 兼容语义「全收」（存量用户行为不变）；存量库由 db._migrate_columns 补列。
    notify_subscriptions: Mapped[list] = mapped_column(JSON, default=list)
    # Run52-E 通知免打扰时段：一天内分钟数 [0,1439]，成对设置（都 NULL = 关闭）。
    # start > end 表示跨午夜（如 22:00-07:00 = 夜间免打扰）；仅本人可读写。
    # 存量库由 db._migrate_columns 补列（NULL = 未设置 = 现状不变）。
    quiet_start_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quiet_end_min: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # P9-3 企业 SSO 集成：SSO 登录用户的身份关联字段。
    # sso_provider: SSO 登录时的 provider_name（如 "Azure AD"），本地密码登录为 NULL。
    # sso_subject: SSO IdP 返回的唯一用户标识（sub claim），用于关联外部身份。
    # SSO-only 用户的 password_hash 填充哨兵值 "sso$no_password"（verify_password 返回 False）。
    sso_provider: Mapped[str | None] = mapped_column(String(128), nullable=True)
    sso_subject: Mapped[str | None] = mapped_column(String(256), nullable=True, index=True)

    sessions: Mapped[list["UserSession"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class UserSession(Base):
    """登录会话行（Run41-A「我的活跃会话」）：每个已签发 JWT 对应一行。

    - 登录 / 2FA 换发成功时插入（session_token_hash = JWT 的 sha256，仅哈希不落明文）；
    - 登出删除本会话行；用户自助下线删除指定行；
    - JWT 载荷带 sid claim（会话行 id），get_current_user 校验时查行存在——
      行被删 = 该设备下线（无状态 JWT + 轻量查表，SQLite 本地开销可接受）；
    - 无 sid 的旧格式 token（升级前签发）不查表，保持兼容；
    - 管理员 revoke_user_sessions（token_version+1 全失效）顺带清空该用户全部会话行。
    """

    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    session_token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    ip: Mapped[str] = mapped_column(String(64), default="")
    user_agent: Mapped[str] = mapped_column(String(256), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    user: Mapped[User] = relationship(back_populates="sessions")


def _owner_fk() -> Mapped[int | None]:
    """资源归属：owner_id 为 NULL 表示存量数据（迁移后回填首个管理员）。"""
    return mapped_column(ForeignKey("users.id"), nullable=True, index=True)


def _org_fk() -> Mapped[int | None]:
    """组织归属（orgspace P1-A）：NULL=个人空间（现状语义完全不变），非空=组织资源。

    存量库由 db._MIGRATE_COLUMNS 幂等补列；SQLite ADD COLUMN 不携带外键约束
    （同 downstream_flow_id 先例），引用完整性由应用层保证。不建 index——
    组织资源列表走「org_id IN (成员组织集合)」查询，等 org_id 选择性上来再评估。
    """
    return mapped_column(Integer, nullable=True)


class DataSource(Base):
    __tablename__ = "datasources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    db_type: Mapped[str] = mapped_column(String(16))  # mysql / postgresql / sqlite / mssql
    host: Mapped[str] = mapped_column(String(128), default="")
    port: Mapped[int] = mapped_column(Integer, default=0)
    database: Mapped[str] = mapped_column(String(128), default="")
    username: Mapped[str] = mapped_column(String(128), default="")
    password_encrypted: Mapped[str] = mapped_column(Text, default="")  # Fernet
    options: Mapped[dict] = mapped_column(JSON, default=dict)  # sqlite 路径等
    tags: Mapped[list] = mapped_column(JSON, default=list)  # F4 数据源标签：字符串列表，默认 []
    # Run40-E 结果列脱敏：数据源级脱敏配置——敏感字段名（精确列名或 glob，如 "phone*"），
    # 查询结果在输出层打码（手机号/身份证/邮箱模式），计算链保持原始值（防 join 键/transform 被破坏）
    mask_fields: Mapped[list] = mapped_column(JSON, default=list)
    # H3 数据源健康状态：最近一次「测试连接」结果（None = 从未测试；失败也记录，便于发现持续故障）
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    owner_id: Mapped[int | None] = _owner_fk()
    org_id: Mapped[int | None] = _org_fk()  # orgspace P1-A 组织归属
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    owner: Mapped[User | None] = relationship()
    # Run42-D 测试连接历史：每次测试落一条 log 行（只增不删，无 DELETE 端点），
    # 数据源删除时 ORM 级联清理（与 Flow.webhook/deliveries 同级联模式；SQLite
    # 默认不启用 FK 级联，必须靠 relationship cascade 保证）
    test_logs: Mapped[list["DataSourceTestLog"]] = relationship(
        back_populates="datasource", cascade="all, delete-orphan"
    )


class DataSourceTestLog(Base):
    """数据源测试连接历史（Run42-D）：每次测试成功/失败落一条，运维可追溯。

    解决「只有最近一次测试单值、失败原因/历史波动不可追」的排查断点：
    - 成功/失败都插入（复用现有 test 端点写库处，同事务提交）；
    - detail 为失败错误摘要（成功为空串），落库前截断到 500 字符防超长错误撑爆行；
    - ip 为调用来源（X-Forwarded-For 优先，直连地址兜底，同审计日志约定）；
    - 历史只增不删（不提供 DELETE 端点），随数据源删除由 ORM 级联清理。
    """

    __tablename__ = "datasource_test_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    datasource_id: Mapped[int] = mapped_column(ForeignKey("datasources.id"), index=True)
    tested_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    ok: Mapped[bool] = mapped_column(Boolean)
    detail: Mapped[str] = mapped_column(String(500), default="")  # 失败错误摘要（截断保护）
    ip: Mapped[str] = mapped_column(String(64), default="")  # 调用来源
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    datasource: Mapped[DataSource] = relationship(back_populates="test_logs")


def _reusable_file_node(node: Any) -> bool:
    """与前端 getReusableFileConfig 一致。仅判断草稿配置，不读取文件或代替文件权限检查。"""
    if not isinstance(node, dict) or node.get("type") != "excel_source":
        return False
    cfg = node.get("config")
    if not isinstance(cfg, dict) or cfg.get("has_header") is False:
        return False

    def valid_index(value: Any, minimum: int = 0) -> bool:
        # bool 也是 Python int，但不是前端 Number.isSafeInteger 接受的文件编号。
        return type(value) is int and minimum <= value <= 2**53 - 1

    if not valid_index(cfg.get("file_id"), 1):
        return False
    spec = cfg.get("import_spec")
    if spec is None:
        return True  # 旧文件节点保留首次设置映射的入口
    if not isinstance(spec, dict) or spec.get("mode") not in ("custom", "sales", "inventory"):
        return False
    columns = spec.get("columns")
    if not isinstance(columns, list) or not 1 <= len(columns) <= 512:
        return False
    for col in columns:
        if (
            not isinstance(col, dict) or not valid_index(col.get("index"))
            or not isinstance(col.get("source"), str) or not isinstance(col.get("target"), str)
            or col.get("kind") not in (None, "auto", "text", "number")
        ):
            return False
    if spec["mode"] == "sales" and (
        len(columns) != 3 or {col["target"] for col in columns} != {"商品", "销量", "单价"}
    ):
        return False
    if spec["mode"] == "inventory":
        targets = {col["target"]: col.get("kind") for col in columns}
        if len(targets) != len(columns) or not {"商品", "当前库存"} <= targets.keys():
            return False
        expected = {"商品": "text", "当前库存": "number", "门店": "text", "SKU": "text"}
        if not targets.items() <= expected.items():
            return False
    fixes = spec.get("fixes")
    return fixes is None or (isinstance(fixes, list) and all(
        isinstance(fix, dict) and valid_index(fix.get("row"), 1)
        and valid_index(fix.get("index")) and isinstance(fix.get("value"), str)
        for fix in fixes
    ))


class Flow(Base):
    __tablename__ = "flows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    dsl: Mapped[dict] = mapped_column(JSON)  # {nodes, edges}
    current_version: Mapped[str] = mapped_column(String(16), default="")
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    # F9：星标收藏（列表置顶），仅 UI 状态，不影响权限/运行语义
    starred: Mapped[bool] = mapped_column(Boolean, default=False)
    # H6：软删除（回收站）——deleted_at 非空表示已删除（列表/详情/运行均按 404 处理），
    # 可恢复（清空 deleted_at）；彻底删除（permanent）才物理删行
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    # Run27-E：开放端口下架开关（flow 级生命周期治理）——True = 已下架，开放端口触发
    # 路径（POST/GET /api/open/{id}/{version}）统一返回 409；定时任务/Webhook/试运行不受影响
    open_disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # Run31-D 流程标签：字符串列表，默认 []（主题归类：报表/订单/日志…，列表筛选用；
    # 与 F4 数据源标签同构；存量库由 db._migrate_columns 补列，NULL 在 FlowOut 序列化为 []）
    tags: Mapped[list] = mapped_column(JSON, default=list)
    owner_id: Mapped[int | None] = _owner_fk()
    org_id: Mapped[int | None] = _org_fk()  # orgspace P1-A 组织归属
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    owner: Mapped[User | None] = relationship()

    # M1：列表摘要行「N 个节点」由 DSL 实时推导（不新增存储字段）
    @property
    def node_count(self) -> int:
        return len((self.dsl or {}).get("nodes") or [])

    @property
    def can_reuse_file(self) -> bool:
        if self.archived or self.deleted_at is not None:
            return False
        return any(_reusable_file_node(node) for node in (self.dsl or {}).get("nodes") or [])

    versions: Mapped[list["FlowVersion"]] = relationship(
        back_populates="flow", cascade="all, delete-orphan"
    )
    runs: Mapped[list["FlowRun"]] = relationship(
        back_populates="flow", cascade="all, delete-orphan"
    )
    api_keys: Mapped[list["ApiKey"]] = relationship(
        back_populates="flow", cascade="all, delete-orphan"
    )
    schedules: Mapped[list["FlowSchedule"]] = relationship(
        # Run41-B：调度链新增 downstream_flow_id 外键 → 必须显式指定 flow_id 才能
        # 消除「多条外键路径」歧义（flow_schedules 现在有 flow_id 与 downstream_flow_id 两条到 flows 的 FK）
        back_populates="flow", cascade="all, delete-orphan",
        foreign_keys="FlowSchedule.flow_id",
    )
    testcases: Mapped[list["FlowTestCase"]] = relationship(
        back_populates="flow", cascade="all, delete-orphan"
    )
    webhook: Mapped["FlowWebhook | None"] = relationship(
        back_populates="flow", cascade="all, delete-orphan", uselist=False
    )
    share: Mapped["FlowShare | None"] = relationship(
        back_populates="flow", cascade="all, delete-orphan", uselist=False
    )


class FlowShare(Base):
    """流程只读分享（C2）：token 只存哈希，可撤销，默认 7 天过期。

    token 明文仅在创建时返回一次；GET /share/{token} 公开只读（不鉴权），
    返回脱敏后的流程视图（不含数据源引用等敏感配置）。
    """

    __tablename__ = "flow_shares"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    flow_id: Mapped[int] = mapped_column(ForeignKey("flows.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)  # sha256
    token_prefix: Mapped[str] = mapped_column(String(16))  # 展示用前缀（前 8 位）
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[int | None] = _owner_fk()
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # Run29-D 访问统计：每次成功查看公开分享视图 +1（404/过期不计数）；创建/重发不归零
    view_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Run30-E 访问码保护：可选访问码的 sha256（明文不落库，同 token_hash 约定）；NULL = 未设访问码
    access_code_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Run52-C 分享链接密码保护：可选密码的 PBKDF2 哈希（复用 security.hash_password，
    # salt$hexdigest 格式，明文不落库；存量库经 db.py _MIGRATE_COLUMNS 补列，NULL = 未设密码）
    password_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)
    # Run37-D 最后访问时间：公开视图成功返回时更新（与 view_count 同一时刻，统计口径一致）；
    # NULL = 从未被成功查看（前端显示「—」）
    last_viewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    flow: Mapped[Flow] = relationship(back_populates="share")
    creator: Mapped[User | None] = relationship()


class FlowVersion(Base):
    __tablename__ = "flow_versions"
    __table_args__ = (UniqueConstraint("flow_id", "version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    flow_id: Mapped[int] = mapped_column(ForeignKey("flows.id"))
    version: Mapped[str] = mapped_column(String(16))
    dsl: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # Run42-C 发布版本备注：发布/回滚时填写的说明（NULL = 未填写，前端显示「—」）；
    # 存量库经 db.py _MIGRATE_COLUMNS 补列，老版本升级后为 NULL，行为不变
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)

    flow: Mapped[Flow] = relationship(back_populates="versions")


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    key_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    key_prefix: Mapped[str] = mapped_column(String(16))  # 展示用前缀
    flow_id: Mapped[int | None] = mapped_column(ForeignKey("flows.id"), nullable=True)  # 作用域
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    rate_limit_per_minute: Mapped[int] = mapped_column(Integer, default=60)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    owner_id: Mapped[int | None] = _owner_fk()
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # H2 使用审计：最近一次成功鉴权时间与来源（open=开放端口）。空 = 从未使用（僵尸 Key 排查）
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_used_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Run29-E：来源 IP 白名单（IPv4 或 CIDR 条目，如 ["10.0.0.0/8","192.168.1.5"]）。
    # 空 / None = 不限来源（兼容存量 Key）；调用时来源 IP 不匹配 → 403 并落调用记录。
    allow_ips: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    # Run35-D：多流程白名单（JSON 列表，默认 []）。语义三档：
    #   非空 = 白名单（key 只能调这 N 个流程）；空且 flow_id 非空 = 兼容旧单流程；
    #   两者皆空 = 全部流程（None 旧语义）。flow_id 保留不迁移，存量数据不动。
    flow_ids: Mapped[list[int] | None] = mapped_column(JSON, nullable=True, default=list)
    org_id: Mapped[int | None] = _org_fk()  # orgspace P1-A 组织归属

    flow: Mapped[Flow | None] = relationship(back_populates="api_keys")
    owner: Mapped[User | None] = relationship()


class FlowSchedule(Base):
    """定时任务：按 cron 周期执行已发布的流程版本（二期「定时任务」）。

    next_run_at 由 scheduler 模块维护：创建/启用/每次执行后推进到下一个触发点。
    params 为固定 JSON 参数模板，支持 {{today}} / {{yesterday}} / {{now}} 占位符。
    max_retries / retry_delay_minutes：失败重试（Run 13）；retries_used 为当前已用重试次数。
    """

    __tablename__ = "flow_schedules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    flow_id: Mapped[int] = mapped_column(ForeignKey("flows.id"), index=True)
    version: Mapped[str] = mapped_column(String(16))  # 已发布版本号
    cron: Mapped[str] = mapped_column(String(64))  # 5 段 cron 表达式
    # Run40-C：调度时区（IANA 名，如 Asia/Shanghai）。cron 按此时区解释，
    # next_run_at 仍落库为 UTC。存量库由 db._migrate_columns 补列，
    # NOT NULL DEFAULT 'Asia/Shanghai' 保证升级后行为不变。
    tz: Mapped[str] = mapped_column(String(64), default="Asia/Shanghai")
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Run 13：失败重试。max_retries=0 表示不重试；>0 时失败后延迟 retry_delay_minutes 再试
    max_retries: Mapped[int] = mapped_column(Integer, default=0)
    retry_delay_minutes: Mapped[int] = mapped_column(Integer, default=5)
    retries_used: Mapped[int] = mapped_column(Integer, default=0)
    # Run30-F：连续失败熔断。每次「最终失败」（重试耗尽/未配置重试/执行异常）+1；
    # 成功清零；取消不计。≥ schedule_auto_pause_threshold（默认 5）→ 自动 enabled=False
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    # Run35-F：调度级失败外部通知开关。默认 true = 沿用全局通道现状（失败推送
    # 企微/钉钉/通用 Webhook）；false = 该任务失败不推外部渠道（站内通知保留）。
    # 存量库由 db._migrate_columns 补列，NOT NULL DEFAULT 1 保证升级后行为不变。
    notify_on_failure: Mapped[bool] = mapped_column(Boolean, default=True)
    # Run41-B：调度链——本调度运行成功后自动触发下游流程一次（source='schedule'，
    # 参数同名透传，链深度上限 5）。NULL = 不触发。指向自身/成环（A→B→A）由
    # 创建/更新接口 DFS 校验拒绝；存量库由 db._migrate_columns 补列（NULL = 不触发）。
    downstream_flow_id: Mapped[int | None] = mapped_column(ForeignKey("flows.id"), nullable=True)
    # Run44-B：跳过下一次运行（维护窗口/节假日单次跳过）。默认 False；标记由
    # 调度 tick 的「下次 cron 触发」消费——跳过本次执行并自动清除标记，后续周期
    # 恢复正常排程；手动「立即运行」不消费。存量库由 db._migrate_columns 补列
    # （NOT NULL DEFAULT 0，升级零行为变化）。
    skip_next_run: Mapped[bool] = mapped_column(Boolean, default=False)
    # Run46-C：调度备注（可选，导出/导入随包往返，跨实例迁移保留说明文字）。
    # 存量库由 db._migrate_columns 补列（NOT NULL DEFAULT ''，升级零行为变化）。
    description: Mapped[str] = mapped_column(String(512), default="")
    owner_id: Mapped[int | None] = _owner_fk()
    org_id: Mapped[int | None] = _org_fk()  # orgspace P1-A 组织归属
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    flow: Mapped[Flow] = relationship(back_populates="schedules", foreign_keys="FlowSchedule.flow_id")
    owner: Mapped[User | None] = relationship()


# 轮询先按启用状态和到期时间取编号，不扫描停用任务或读取参数。
SCHEDULE_DUE_INDEX = Index(
    "ix_flow_schedules_enabled_next_id", FlowSchedule.enabled, FlowSchedule.next_run_at, FlowSchedule.id
)


class FileAsset(Base):
    """上传的文件资产（Run 13：Excel/CSV 数据源节点用）。

    文件内容以二进制存库（BLOB），上限 10MB（由上传接口校验），
    解析时从库里读出字节流交给 openpyxl/csv 解析成数据帧。
    """

    __tablename__ = "file_assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    filename: Mapped[str] = mapped_column(String(256))  # 原始文件名（展示用）
    content: Mapped[bytes] = mapped_column(LargeBinary)  # 文件字节
    content_type: Mapped[str] = mapped_column(String(64), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    sheet_names: Mapped[list] = mapped_column(JSON, default=list)  # xlsx 的 sheet 名列表
    owner_id: Mapped[int | None] = _owner_fk()
    org_id: Mapped[int | None] = _org_fk()  # orgspace P1-A 组织归属
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # Run50-B：重命名 / 替换上传时间（替换刷新内容时同步更新；存量库 NULL = 从未替换过）
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    owner: Mapped[User | None] = relationship()


class FlowTestCase(Base):
    """测试用例集（Run 13）：保存参数集 + 期望输出，一键回归对比。

    params 为请求参数；expected 为期望输出（与输出节点形状一致：{records, count}
    或裸列表），运行后逐字段对比并返回差异行。
    """

    __tablename__ = "flow_testcases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    flow_id: Mapped[int] = mapped_column(ForeignKey("flows.id"), index=True)
    name: Mapped[str] = mapped_column(String(128))
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    expected: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # 期望输出
    # Run58-B 来源运行 id：从运行详情「存为测试用例」生成时记录（NULL = 手工创建 /
    # 导入 / 复制）。作为幂等键：同一运行只允许沉淀一个用例（重复点击返回已有用例，
    # 不重复创建）。存量库由 db._migrate_columns 补列，老用例为 NULL 不受影响。
    source_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    # W3 测试用例结果持久化：最近一次运行结果（NULL = 从未跑过；失败也记录，
    # 便于「上次回归全绿了吗」随时可答）
    last_pass: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    owner_id: Mapped[int | None] = _owner_fk()
    org_id: Mapped[int | None] = _org_fk()  # orgspace P1-A 组织归属
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    # Run49-D：运行历史（每次 run / run-all 落一条，只增不删；随用例删除
    # ORM 级联清理——SQLite 默认不启用 FK 级联，必须靠 relationship cascade 保证，
    # 与 DataSource.test_logs / Flow.webhook.deliveries 同级联模式）
    runs: Mapped[list["FlowTestCaseRun"]] = relationship(
        back_populates="case", cascade="all, delete-orphan"
    )

    flow: Mapped[Flow] = relationship(back_populates="testcases")
    owner: Mapped[User | None] = relationship()


class FlowTestCaseRun(Base):
    """测试用例运行历史（Run49-D）：每次 run / run-all 落一条，回归结果可追溯。

    解决「只有最近一次结果（last_pass/last_run_at，W3）、何时开始失败/失败几次/
    每次差异多少无从追」的断点，与数据源侧 datasource_test_log（Run42-D）对称：

    - 单用例 run 与 run-all 回归每次执行落一条（与写 last_pass 同一事务提交，
      成功/失败/执行异常均插入）；
    - pass 为本次结果（列名 pass 是 SQL 关键字，Python 侧属性名用 pass_ 规避）；
    - error 存失败原因：执行错误原文，或对比失败的首条差异摘要（成功为空串；
      落库前截断到 2000 字符，防超长错误撑爆行，同 Run42-D 截断保护思路）；
    - params 为执行时参数快照（JSON，回看「当时用什么参数跑的」）；
    - row_count 为输出记录数（执行异常为 0），duration_ms 为执行耗时；
    - 历史只增不删（无 DELETE 端点）。保留策略 TODO：与 settings_store retention
      体系对齐后按 created_at 清理（参考 Run48-B datasource_test_log_cleanup），
      不在 Run49-D 范围。
    """

    __tablename__ = "flow_testcase_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("flow_testcases.id"), index=True)
    flow_id: Mapped[int] = mapped_column(ForeignKey("flows.id"), index=True)
    params: Mapped[dict] = mapped_column(JSON, default=dict)  # 执行时参数快照
    pass_: Mapped[bool] = mapped_column("pass", Boolean)  # 本次结果（列名 pass）
    error: Mapped[str | None] = mapped_column(Text, nullable=True)  # 失败原因（成功为 NULL/空）
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    # Run53-A 采纳实际输出为期望：实际输出记录（records 提取失败/标量输出时存原始
    # 输出；执行错误为 NULL）。accept-actual 取「最近一次成功执行」的 records 落为
    # expected，存量库由 db._migrate_columns 补列（NULL = 旧历史无记录，不可采纳）。
    # none_as_null=True：None 存 SQL NULL 而非 JSON 文本 'null'，保证
    # `records IS NOT NULL` 查询能区分「执行错误（无记录）」与「空记录列表 []」。
    records: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)

    case: Mapped[FlowTestCase] = relationship(back_populates="runs")


class FlowWebhook(Base):
    """Webhook 触发运行（Run 13）：无鉴权 URL 即可触发流程运行。

    token 只存哈希；完整 URL 形如 {base}/api/webhook/{token}，
    POST 该 URL 以请求体为参数运行流程最新已发布版本。

    L1 投递签名（Run 19）：签名密钥 secret 为共享密钥，服务端需用它为
    响应体计算 HMAC-SHA256 签名，故以 Fernet 加密存储（secret_enc），
    明文仅创建/轮换时返回一次；secret_prefix 供展示，绝不回显明文。

    Run39-B 熔断：consecutive_failures 为连续失败计数（一次触发内多次
    重试尝试只算 1 次最终失败；任一次投递成功即清零），达阈值自动
    enabled=False + 审计 + 站内通知（webhook_auto_disable）。
    """

    __tablename__ = "flow_webhooks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    flow_id: Mapped[int] = mapped_column(ForeignKey("flows.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    token_prefix: Mapped[str] = mapped_column(String(16))  # 展示用前缀
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Run39-B：连续失败计数（0 = 无失败；任一次投递成功归零，达阈值自动停用熔断）
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[int | None] = _owner_fk()
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # L1：签名密钥（Fernet 加密存储；NULL = 未配置，投递不带签名头，向后兼容）
    secret_enc: Mapped[str | None] = mapped_column(String(512), nullable=True)
    secret_prefix: Mapped[str | None] = mapped_column(String(16), nullable=True)
    secret_created_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Run48-D：可选自定义校验请求头（URL token 防滥用加固）——要求调用方 POST
    # 触发时携带指定请求头（如 X-Hook-Token），缺失/不匹配一律 401 拦截。头值以
    # Fernet 加密存储（同 secret_enc 口径），明文仅创建/更新时返回一次；GET 状态
    # 只回名称与掩码。NULL = 未配置，触发行为与旧版完全一致。
    require_header_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    require_header_value_enc: Mapped[str | None] = mapped_column(String(512), nullable=True)
    # Run50-A：出站自定义请求头（目标系统鉴权：Authorization/Bearer 等）——
    # 该 Webhook 投递运行期间，流程内 http_source 节点的出站请求合并携带这些头
    # （用户头覆盖节点同名配置头），供目标系统鉴权。JSON dict（键值均为字符串，
    # 创建/更新时校验：键名合法 HTTP 头名、值禁止换行防头注入）。NULL/{} = 不携带。
    custom_headers: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    flow: Mapped[Flow] = relationship(back_populates="webhook")
    creator: Mapped[User | None] = relationship()
    deliveries: Mapped[list["WebhookDelivery"]] = relationship(
        back_populates="webhook", cascade="all, delete-orphan"
    )


class WebhookDelivery(Base):
    """Webhook 投递日志（I3）：每次投递尝试落一条，供调用方排查投递情况。

    attempts 为尝试序号（1 起）；status=success 表示该次尝试成功。失败按
    1s/5s/30s 指数退避重试，一次调用最多 1 + 3 = 4 条记录（成功只记 1 条）。
    response_snippet 为失败原因片段（成功为空）；response_status 为该次尝试
    若直接返回给调用方的 HTTP 状态（<400 视为成功）。

    Run36-B 手动重试：run_id 关联本次投递所属的运行（重试时复用原入参与版本，
    存量库老记录为 NULL 不可重试）；retried_at 标记该行已被手动重试（NULL =
    未重试；重试结果另落一条新投递记录，原始失败记录保留可追溯，前端据此
    隐藏「重试」按钮）。

    Run37-C 投递详情：request_body 为投递时快照的请求体（payload 原样 JSON
    序列化，截断 ~2000 字符；成功与失败都落，失败场景更要看「发的对不对」），
    ip 为调用方地址（X-Forwarded-For 优先，直连地址兜底）。两者仅详情端点
    回显，列表端点保持轻量不返回。
    """

    __tablename__ = "webhook_deliveries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    webhook_id: Mapped[int] = mapped_column(ForeignKey("flow_webhooks.id"), index=True)
    status: Mapped[str] = mapped_column(String(16))  # success / failed
    attempts: Mapped[int] = mapped_column(Integer)  # 第几次尝试（1 起）
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    response_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_snippet: Mapped[str] = mapped_column(String(500), default="")
    request_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    retried_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    webhook: Mapped[FlowWebhook] = relationship(back_populates="deliveries")


class FlowRun(Base):
    """运行历史：每次开放端口调用 / 试运行都记录（二期「运行监控」的第一块）。

    params_keys 只存参数名不存值，避免敏感数据落库；全量运行都存 node_outputs
    （M4：节点级输出——试运行存全量帧，schedule/webhook/open 存摘要+失败节点定位）。
    Run 13：新增 params（完整入参，供运行详情页展示）与 node_durations（节点耗时瀑布）。
    """

    __tablename__ = "flow_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    flow_id: Mapped[int | None] = mapped_column(
        ForeignKey("flows.id"), nullable=True, index=True
    )
    version: Mapped[str] = mapped_column(String(16), default="")  # open 调用为版本号，试运行为 "draft"
    api_key_id: Mapped[int | None] = mapped_column(
        ForeignKey("api_keys.id"), nullable=True
    )
    # L3：定时任务归属（source=schedule 时非空），调度列表「上次运行」按任务精确关联；
    # 存量库由 db._migrate_columns 补列（旧定时运行记录为 NULL，不回填）
    schedule_id: Mapped[int | None] = mapped_column(
        ForeignKey("flow_schedules.id"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(16), default="open")  # open / debug / schedule / webhook
    status: Mapped[str] = mapped_column(String(16), default="ok")  # ok / error / rate_limited / running / cancelled
    # L2 运行取消：cancel 端点落库的持久标记（内存登记表为引擎侧快路径，双保险）。
    # 残留 running 行（进程重启中断）cancel 时据此识别并直接落终态。
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    row_count: Mapped[int] = mapped_column(Integer, default=0)  # 输出行数（列表输出时）
    params_keys: Mapped[list] = mapped_column(JSON, default=list)  # 参数名列表
    params: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # 完整入参（Run 13 运行详情页）
    output: Mapped[Any | None] = mapped_column(JSON, nullable=True)  # 最终输出（Run 13 运行详情页）
    node_outputs: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # 节点级输出：试运行存全量，其余存摘要（M4）
    node_sqls: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # Run32-B：node_id -> 参数渲染后的最终 SQL（含参数真实值，敏感，仅 owner/管理员可见；存量库由 db._migrate_columns 补列，老记录为 NULL）
    node_durations: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # 节点耗时瀑布（Run 13）
    result_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # 结果摘要（D2 对比用）
    request_params_masked: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # S2 脱敏后入参快照
    output_preview: Mapped[Any | None] = mapped_column(JSON, nullable=True)  # S2 输出预览（前 10 行/摘要）
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)

    flow: Mapped[Flow | None] = relationship(back_populates="runs")


# 监控页按状态和时间窗口查失败记录，节点钻取还要按同一时刻的 id 排序。
RUN_STATUS_INDEX = Index("ix_flow_runs_status_created_id", FlowRun.status, FlowRun.created_at, FlowRun.id)
# 沿用原 index=True 的名称，让后补 schedule_id 列的旧 SQLite 库也可补建。
RUN_SCHEDULE_INDEX = Index("ix_flow_runs_schedule_id", FlowRun.schedule_id)
# SQLite 的现有 flow_id 索引已用 rowid（即 id）打破平局，避免重复建索引。
Index("ix_flow_runs_flow_latest", FlowRun.flow_id, FlowRun.id).ddl_if(dialect="postgresql")


class FlowRunLock(Base):
    """运行互斥锁（Run27-A）：DB 级同流程并发运行互斥。

    flow_id 为主键——一行 = 一个流程当前被某实例认领的锁。claimed_by 为认领
    实例标识（进程 uuid，可用 DATASAIL_INSTANCE_ID 固定），claimed_at 为认领
    时刻；claimed_at 超过 multi_instance_lock_timeout_seconds（默认 600s）的锁
    视为孤儿（进程崩溃残留），可被其它实例原子强占（见 runner._db_claim）。
    新表由 init_db 的 create_all 幂等建表，无需登记迁移。
    """

    __tablename__ = "flow_run_locks"

    flow_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claimed_by: Mapped[str] = mapped_column(String(64), default="")
    claimed_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Notification(Base):
    """站内通知（F7）：失败/预警事件在站内留痕，顶栏铃铛红点提醒。

    kind：schedule_failed（定时任务重试耗尽仍失败）/ key_expiring（API Key
    即将过期或用量接近上限）/ run_failed（开放端口调用失败，仅已发布流程）。
    read_at 为 NULL 表示未读；flow_id / schedule_id 供前端点击跳转。
    """

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24), index=True)
    title: Mapped[str] = mapped_column(String(128))
    body: Mapped[str] = mapped_column(Text, default="")
    flow_id: Mapped[int | None] = mapped_column(
        ForeignKey("flows.id"), nullable=True, index=True
    )
    schedule_id: Mapped[int | None] = mapped_column(
        ForeignKey("flow_schedules.id"), nullable=True, index=True
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)

    user: Mapped[User | None] = relationship()


class AuditLog(Base):
    """审计日志（D4/E2）：关键操作留痕，管理员可查。

    在 routers 的关键写操作处显式写入（不做全局中间件，避免误伤开放端口调用）。
    detail 只存名称/ID 级别信息：密码、API Key 明文、参数值、SQL/DSL 一律不落库。
    user_id 可空：登录失败（用户不存在）等匿名场景；username 冗余进 detail，
    便于用户被删除后仍可追溯。
    """

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(32), index=True)  # login/login_failed/logout/create/update/publish/delete/...
    resource_type: Mapped[str] = mapped_column(String(32), index=True)  # auth/flow/datasource/api_key/user/schedule/...
    resource_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)  # 名称/ID 级别信息，不含敏感值
    ip: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)

    user: Mapped[User | None] = relationship()


class AppSetting(Base):
    """应用级键值设置（Run22-B）：DB 持久化的运行时覆盖值。

    config.py 是 pydantic-settings env 只读（进程启动即定格），需要运行时
    可改的配置（如数据保留策略）走本表：key 为主键，value 存字符串，
    读取方负责类型转换，未设置时回落到 config/env 默认（见 settings_store）。
    新表由 init_db 的 create_all 幂等建表，无需登记迁移。
    """

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(512), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


# ── Run65 收集模块（Form Collection）──
from .forms import Form, FormFile, FormResponse, FormShare, FormTemplate  # noqa: E402, F401
from .api_key import FormApiKey  # noqa: E402, F401

# ── P5-4 表单 Webhook 回调 ──
from .webhook_config import WebhookConfig  # noqa: E402, F401

# ── Run65-P6-5 表单审计日志 ──
from .audit_log import FormAuditLog  # noqa: E402, F401

# ── P7-2 入站 Webhook 映射 / P7-5 外部同步配置 ──
from .form_webhook import ExternalFormMapping  # noqa: E402, F401
from .form_sync import FormSyncConfig, FormSyncLog  # noqa: E402, F401

# ── Run65 Phase 9 企业推送配置 ──
from .form_push_config import FormPushConfig  # noqa: E402, F401
from .sso_config import SSOConfig  # noqa: E402, F401
from .department import Department  # noqa: E402, F401  # Phase 9-5

# ── orgspace P1-A 组织空间四表 ──
from .organize import (  # noqa: E402, F401
    Organization,
    OrgMember,
    OrgInvite,
    ChangeLog,
    ORG_ROLES,
    ASSIGNABLE_ROLES,
    INVITE_STATUSES,
    CHANGE_ACTIONS,
)
