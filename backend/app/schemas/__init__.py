"""Pydantic 请求/响应模型。"""
from __future__ import annotations

import ipaddress
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

# Run43-A SSL/TLS：数据源连接加密模式枚举（与 app.datasource.SSL_MODES 同口径）
from ..datasource import SSL_MODES


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    # O4：强制改密标志（从 user 行读取）。前端据此跳转设置页安全 tab 并常驻提示横幅
    must_change_password: bool = False


class FirstRunOut(BaseModel):
    """首次启动状态：系统尚无任何用户（登录页据此仅在首启时展示默认账号提示）。"""

    first_run: bool


# ---------- 用户（二期：多用户权限） ----------

class UserOut(BaseModel):
    id: int
    username: str
    nickname: str | None = None
    email: str | None = None
    is_admin: bool = False
    is_active: bool = True
    created_at: datetime | None = None
    # W2 用户零登录追踪：最近一次登录成功时间（None = 从未登录）
    last_login_at: datetime | None = None
    # Run30-D 最后登录来源 IP（None = 从未登录；管理员列表识别异地/异常登录）
    last_login_ip: str | None = None
    # Run41-A 两步验证：是否已启用（设置页安全区据此渲染绑定/解绑流程）
    totp_enabled: bool = False
    # Run45-D 强制 2FA 策略：全局开关状态（/auth/me 回显；普通用户据此在
    # 设置页安全区展示「系统要求开启两步验证」提示条；用户列表行默认 False）
    require_2fa: bool = False
    # Run46-D 密码复杂度策略：当前生效值（/auth/me 回显；改密页/建号表单据此动态
    # 展示规则提示；用户列表行默认值与引入前一致，不随行回显）
    password_min_length: int = 8
    password_require_complex: bool = False

    class Config:
        from_attributes = True


# ---------- Run41-A：两步验证（TOTP）与活跃会话 ----------

class TotpSetupOut(BaseModel):
    """2FA 绑定第一步：新生成的 secret 与 otpauth URI（仅本响应返回一次）。"""

    secret: str
    otpauth_url: str


class TotpCodeRequest(BaseModel):
    """2FA 绑定 / 解绑的确认验证码。"""

    code: str = Field(min_length=1, max_length=16)


class TwoFAVerifyRequest(BaseModel):
    """2FA 换发：临时票据 + 验证码 → 正式 token。"""

    temp_token: str
    code: str = Field(min_length=1, max_length=16)


# ---------- P9-3 企业 SSO ----------

class SSOConfigCreate(BaseModel):
    """创建 SSO 配置请求。"""
    provider_name: str = Field(min_length=1, max_length=128)
    provider_type: str = Field(default="oidc", pattern="^(oidc|saml)$")
    client_id: str = Field(min_length=1, max_length=256)
    client_secret: str = Field(min_length=1)  # 明文传入，后端加密存储
    issuer_url: str = Field(min_length=1, max_length=512)
    authorize_url: str = Field(min_length=1, max_length=512)
    token_url: str = Field(min_length=1, max_length=512)
    userinfo_url: str = Field(min_length=1, max_length=512)
    jwks_url: str = Field(default="", max_length=512)
    redirect_uri: str = Field(default="", max_length=512)
    scopes: list[str] = Field(default=["openid", "profile", "email"])
    is_active: bool = True


class SSOConfigUpdate(BaseModel):
    """更新 SSO 配置请求（所有字段可选）。"""
    provider_name: str | None = Field(default=None, min_length=1, max_length=128)
    provider_type: str | None = Field(default=None, pattern="^(oidc|saml)$")
    client_id: str | None = Field(default=None, min_length=1, max_length=256)
    client_secret: str | None = Field(default=None, min_length=1)  # 明文传入，后端加密存储
    issuer_url: str | None = Field(default=None, min_length=1, max_length=512)
    authorize_url: str | None = Field(default=None, min_length=1, max_length=512)
    token_url: str | None = Field(default=None, min_length=1, max_length=512)
    userinfo_url: str | None = Field(default=None, min_length=1, max_length=512)
    jwks_url: str | None = Field(default=None, max_length=512)
    redirect_uri: str | None = Field(default=None, max_length=512)
    scopes: list[str] | None = None
    is_active: bool | None = None


class SSOConfigOut(BaseModel):
    """SSO 配置响应（client_secret 脱敏）。"""
    id: int
    provider_name: str
    provider_type: str
    client_id: str
    client_secret_set: bool  # 是否已设置（脱敏显示）
    issuer_url: str
    authorize_url: str
    token_url: str
    userinfo_url: str
    jwks_url: str
    redirect_uri: str
    scopes: list[str]
    is_active: bool
    created_at: datetime | None = None
    updated_at: datetime | None = None

    class Config:
        from_attributes = True


class SSOListItem(BaseModel):
    """登录页 SSO 列表项（精简）。"""
    id: int
    provider_name: str
    authorize_url: str


# ---------- Run42-B：一次性恢复码 ----------

class BackupCodesOut(BaseModel):
    """恢复码生成响应：8 个明文码（仅本响应返回一次，随后库中只剩哈希）。"""

    codes: list[str]


class BackupCodesStatusOut(BaseModel):
    """恢复码状态：只给数量与是否生成过（哈希不可逆，明文不可再查）。"""

    generated: bool
    count: int


class UserSessionOut(BaseModel):
    """「我的活跃会话」列表项：当前设备由 current 标记（前端据此隐藏下线按钮）。"""

    id: int
    ip: str
    user_agent: str
    created_at: datetime
    last_seen_at: datetime
    current: bool = False


class MePatch(BaseModel):
    """当前用户修改自己的资料：昵称 / 邮箱（缺省字段保持不变；空字符串视为清除）。"""

    nickname: str | None = Field(default=None, max_length=64)
    email: str | None = Field(default=None, max_length=128)


class PasswordChange(BaseModel):
    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


class NotifySubscriptionsIn(BaseModel):
    """Run41-F 通知按流程订阅：flow_id 数组（空数组 = 兼容语义全收）。"""

    flow_ids: list[int]


class NotifyPreferencesIn(BaseModel):
    """Run52-E 通知免打扰时段：起止时间（一天内分钟数 [0,1439]）。

    成对设置或都 null（关闭）；start==end 由端点校验 422（两个字段单独看都是
    合法值，必须在端点层做交叉校验）。
    """

    quiet_start_min: int | None = Field(default=None, ge=0, le=1439)
    quiet_end_min: int | None = Field(default=None, ge=0, le=1439)


class UserCreate(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    is_admin: bool = False


class UserPatch(BaseModel):
    """管理员操作：重置密码 / 改角色 / 禁用启用。"""

    password: str | None = Field(default=None, min_length=6, max_length=128)
    is_admin: bool | None = None
    is_active: bool | None = None


class BatchUserIdsRequest(BaseModel):
    """Run23-D 批量启停用户：ids 去重后逐条校验，不存在/防自锁跳过不报错。"""

    ids: list[int]


class UserTransferRequest(BaseModel):
    """Run50-C 用户资产移交（离职/换人）：把源用户全部资产转给目标用户。

    target_user_id 为目标用户（启用中）；源用户在 URL 路径。校验在
    users.py transfer 处理器内完成：存在/启用/非自己/非管理员 403。
    """

    target_user_id: int = Field(gt=0)


class BatchImportRow(BaseModel):
    """Run43-D 批量导入单行（rows JSON 数组，前端负责 CSV → JSON 解析）。

    字段故意不设 pydantic 长度约束：单行违规（如弱密码/超长用户名）应作为
    「该行失败」逐行回报（errors），而不是 422 拒绝整批——语义校验全部在
    batch-import 处理器内逐行执行（与 create_user 同款规则）。
    """

    username: str
    password: str | None = None
    nickname: str | None = None
    is_admin: bool = False
    is_active: bool = True


class BatchImportRequest(BaseModel):
    """Run43-D 批量导入请求体：rows 数组，逐行独立校验、单行失败不阻断整批。"""

    rows: list[BatchImportRow]


class BatchImportCreatedUser(BaseModel):
    """批量导入成功行：明文密码仅本响应返回一次（对齐 apikeys.py Key 明文先例），
    落库只存哈希，后续任何接口都查不回明文。"""

    id: int
    username: str
    password: str


class BatchImportError(BaseModel):
    """批量导入失败行：row 为 1-based 行号（与前端预览行号一致）。"""

    row: int
    reason: str


class BatchImportResponse(BaseModel):
    created: list[BatchImportCreatedUser]
    errors: list[BatchImportError]


def _validate_ds_options(options: dict[str, Any] | None) -> dict[str, Any] | None:
    """数据源高级选项校验（Run39-E 连接超时 + Run43-A SSL/TLS）。

    options.connect_timeout 必须为 1-300 的整数（秒）：留空/缺省 = 用后端默认
    （DEFAULT_CONNECT_TIMEOUT=10）；bool 是 int 子类需排除；非法值 422 由 pydantic 统一转出。
    Run43-A：ssl_mode 必须为 none / require / verify-ca 之一（缺省 none = 不加密，
    行为与旧版一致）；ssl_ca 存在时必须为非空字符串（CA 证书文件路径，仅 verify-ca
    时生效，路径须为容器/服务端可读——Docker 部署挂载见 docs/build-docker.md）。
    """
    if not options:
        return options
    ct = options.get("connect_timeout")
    if ct is None:
        pass
    elif isinstance(ct, bool) or not isinstance(ct, int) or not 1 <= ct <= 300:
        raise ValueError("connect_timeout 必须为 1-300 的整数（秒），留空则使用默认值")
    mode = options.get("ssl_mode")
    if mode is not None and (not isinstance(mode, str) or mode not in SSL_MODES):
        raise ValueError("ssl_mode 必须为 none / require / verify-ca 之一（默认 none 不加密）")
    ssl_ca = options.get("ssl_ca")
    if ssl_ca is not None and (not isinstance(ssl_ca, str) or not ssl_ca.strip()):
        raise ValueError("ssl_ca 必须为非空字符串（CA 证书文件路径，仅 verify-ca 时生效）")
    # verify-ca 必须带非空 ssl_ca：空 CA 会让 mysql 静默退化为不校验（CERT_NONE），
    # 用户以为在校验证书实际没有，属安全降级，这里 422 早拦截。
    if mode == "verify-ca" and (not isinstance(ssl_ca, str) or not ssl_ca.strip()):
        raise ValueError("verify-ca 模式必须提供非空 ssl_ca（CA 证书文件路径）")
    return options


class DataSourceCreate(BaseModel):
    name: str
    db_type: str = Field(pattern="^(mysql|postgresql|sqlite|mssql)$")
    host: str = ""
    port: int = 0
    database: str = ""
    username: str = ""
    password: str = ""
    options: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)  # F4 数据源标签：非字符串数组 422
    # Run40-E 结果列脱敏：敏感字段名（精确列名或 glob 如 "phone*"），非空字符串数组
    mask_fields: list[str] = Field(default_factory=list)

    @field_validator("options")
    @classmethod
    def _options_valid(cls, v):
        return _validate_ds_options(v)

    @field_validator("mask_fields")
    @classmethod
    def _mask_fields_valid(cls, v):
        return _validate_mask_fields(v)


class DataSourcePatch(BaseModel):
    """局部更新：字段均可选；password 留空/None = 保持原密码不变（避免回显密文）。"""

    name: str | None = None
    db_type: str | None = Field(default=None, pattern="^(mysql|postgresql|sqlite|mssql)$")
    host: str | None = None
    port: int | None = None
    database: str | None = None
    username: str | None = None
    password: str | None = None
    options: dict[str, Any] | None = None
    tags: list[str] | None = None  # F4 数据源标签：局部更新，传 null/缺省 = 不变
    # Run40-E 结果列脱敏：局部更新，传 null/缺省 = 不变（非空字符串数组，非法 422）
    mask_fields: list[str] | None = None

    @field_validator("options")
    @classmethod
    def _options_valid(cls, v):
        return _validate_ds_options(v)

    @field_validator("mask_fields")
    @classmethod
    def _mask_fields_valid(cls, v):
        return _validate_mask_fields(v) if v is not None else None


def _validate_mask_fields(v: list[str]) -> list[str]:
    """Run40-E 数据源脱敏字段校验：数组元素必须为非空字符串（trim 后非空），非法 422。"""
    out: list[str] = []
    for item in v:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("mask_fields 每个元素必须为非空字符串（支持精确列名与 glob，如 phone*）")
        out.append(item.strip())
    return out


class FlowRef(BaseModel):
    id: int
    name: str


class ExplainRequest(BaseModel):
    """Run52-A：SQL 执行计划（EXPLAIN）请求体。

    sql 为空串/仅空白由 sqlguard 校验层 422 拦截（与运行路径同口径）；
    limit 为返回计划行数上限（默认 200，上限 1000，超限截断不报错）。
    """

    sql: str
    limit: int | None = Field(default=None, ge=1, le=1000)


class DataSourceOut(BaseModel):
    id: int
    name: str
    db_type: str
    host: str = ""
    port: int = 0
    database: str = ""
    username: str = ""
    options: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)  # F4 数据源标签
    # Run40-E 数据源级脱敏配置：精确列名或 glob（存量库迁移行 NULL → 序列化为 []）
    mask_fields: list[str] = Field(default_factory=list)
    owner_id: int | None = None
    # H3 数据源健康状态：最近一次测试连接结果（None = 从未测试；失败也记录）
    last_tested_at: datetime | None = None
    last_test_ok: bool | None = None
    # Run25-D 表头排序：创建时间（存量行由迁移默认值回填，恒非空）
    created_at: datetime | None = None

    @field_validator("tags", mode="before")
    @classmethod
    def _tags_none_to_empty(cls, v):
        """存量库迁移行 tags 列为 NULL：对外统一序列化为 []，不 500。"""
        return v if v is not None else []

    @field_validator("mask_fields", mode="before")
    @classmethod
    def _mask_fields_none_to_empty(cls, v):
        """存量库迁移行 mask_fields 列为 NULL：对外统一序列化为 []，不 500。"""
        return v if v is not None else []

    class Config:
        from_attributes = True


class DataSourceTestLogOut(BaseModel):
    """Run42-D 数据源测试历史行：时间 / 结果 / 失败错误摘要 / 调用来源 IP。

    历史只增不删（无 DELETE 端点），随数据源删除级联清理；detail 成功为空串，
    失败为截断到 500 字符的错误摘要（同落库截断口径）。
    """

    id: int
    datasource_id: int
    tested_at: datetime | None = None
    ok: bool
    detail: str = ""
    ip: str = ""
    created_at: datetime | None = None

    class Config:
        from_attributes = True


def _norm_tags(v: list[str]) -> list[str]:
    """Run31-D 流程标签规范化：trim → 空串过滤 → 去重（保序）。前后端 chips 输入同规则。"""
    seen: set[str] = set()
    out: list[str] = []
    for raw in v:
        t = raw.strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


class FlowSave(BaseModel):
    name: str
    description: str = ""
    dsl: dict[str, Any]  # {nodes, edges}
    # Run31-D 流程标签：字符串数组（非字符串元素 422）；规范化 trim/空过滤/去重
    tags: list[str] = Field(default_factory=list)

    @field_validator("tags")
    @classmethod
    def _norm_flow_tags(cls, v: list[str]) -> list[str]:
        return _norm_tags(v)


class FlowPatch(BaseModel):
    """局部更新：重命名 / 改描述 / 归档 / 改标签（不校验 DSL，用于列表页操作）。"""

    name: str | None = None
    description: str | None = None
    archived: bool | None = None
    # Run31-D 流程标签：局部更新，传 null/缺省 = 不变；空数组 = 清空
    tags: list[str] | None = None

    @field_validator("tags")
    @classmethod
    def _norm_flow_tags(cls, v: list[str] | None) -> list[str] | None:
        return _norm_tags(v) if v is not None else None


class StarPatch(BaseModel):
    """星标切换（F9）：星标收藏 / 取消收藏，供列表置顶。"""

    starred: bool


class FileRename(BaseModel):
    """Run50-B 文件重命名（PATCH /api/files/{id}）：仅 filename。

    允许重名（列表页可能出现同名文件，前端弹窗提示但不拦截）；
    扩展名须与原文件一致（.csv 与 .xlsx 解析路径不同，改名换后缀会改变解析行为）。
    """

    filename: str = Field(min_length=1, max_length=256)


class BatchFlowDeleteRequest(BaseModel):
    """K1 批量删除流程：ids 去重后逐条校验归属，越权/不存在跳过不报错。"""

    ids: list[int]


class BatchFlowTagsRequest(BaseModel):
    """Run34-D 批量打标签/移除标签：ids 去重后逐条校验归属，越权/不存在跳过不报错。

    mode 语义：add=合并去重 / remove=移除指定 / set=整体覆盖（空数组即清空）。
    tags 复用 _norm_tags 规范化（trim/空过滤/去重保序，非字符串 422）。
    """

    ids: list[int]
    tags: list[str] = []
    mode: Literal["add", "remove", "set"] = "add"

    @field_validator("tags")
    @classmethod
    def _norm_batch_tags(cls, v: list[str]) -> list[str]:
        return _norm_tags(v)


class FlowTagRenameRequest(BaseModel):
    """Run44-E 全局重命名标签：{old, new}——把当前用户可见流程 tags 中的 old 替换为 new。

    old/new 均 trim 且非空（空白 422）；old 不存在（当前用户可见范围）→ 404
    （决策：不做幂等假成功，让前端过期的清单可见地失效）；old == new → 422
    （无意义请求，前端保存按钮同样禁用该输入）。
    """

    old: str
    new: str

    @field_validator("old", "new")
    @classmethod
    def _tag_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("标签不能为空白")
        return v


class FlowTagDeleteRequest(BaseModel):
    """Run44-E 全局删除标签：{tag}——从当前用户可见流程的 tags 中移除该标签。

    tag trim 且非空（空白 422）；不存在（当前用户可见范围）→ 404（同 rename 决策）。
    """

    tag: str

    @field_validator("tag")
    @classmethod
    def _tag_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("标签不能为空白")
        return v


class BatchDataSourceDeleteRequest(BaseModel):
    """Run24-D 批量删除数据源：ids 去重后逐条校验归属，越权/不存在跳过不报错。"""

    ids: list[int]


class DataSourceDuplicateRequest(BaseModel):
    """Run31-F 复制数据源：name 可选覆盖（缺省/null = 自动加「（副本）」后缀；空串/纯空白 422）。"""

    name: str | None = Field(default=None, min_length=1)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, v):
        if v is not None and not v.strip():
            raise ValueError("name 不能为空白")
        return v


class ShareCreate(BaseModel):
    """Run 19-B：生成分享链接的可选有效期参数。

    expires_days 白名单 {1,7,30,90,365}；null/0 = 长期有效（expires_at=None）；
    字段缺失 = 后端缺省 7 天（向后兼容旧客户端不传 body）。
    Run30-E：access_code 可选访问码（≤32 字符，空白/缺省 = 不设）。
    Run52-C：password 可选访问密码（4-128 字符，空白/缺省 = 不设；明文不落库，
    服务端只存 PBKDF2 哈希，公开页需先过 POST verify 才能查看）。
    """

    expires_days: int | None = None
    access_code: str | None = None
    password: str | None = None

    @field_validator("access_code")
    @classmethod
    def _norm_access_code(cls, v: str | None) -> str | None:
        """空白 → None（不设）；超长 → 422（与 expires_days 白名单同一 ValueError 转 422 先例）。"""
        if v is None:
            return None
        v = v.strip()
        if len(v) > 32:
            raise ValueError("access_code 不能超过 32 个字符")
        return v or None

    @field_validator("password")
    @classmethod
    def _norm_password(cls, v: str | None) -> str | None:
        """Run52-C：空白 → None（不设密码）；设置后校验长度 4-128 → 422。"""
        if v is None:
            return None
        v = v.strip()
        if v and not (4 <= len(v) <= 128):
            raise ValueError("password 长度须在 4-128 个字符之间")
        return v or None


class SharePatch(BaseModel):
    """Run30-E 编辑分享：仅更新 access_code（token 不变，不重发链接）。

    Run52-C：password 同理——字段缺省 = 不修改既有密码；显式空串/空白 = 清除；
    非空 4-128 字符 = 设置（明文不落库，只存 PBKDF2 哈希）。
    """

    access_code: str | None = None
    password: str | None = None

    @field_validator("access_code")
    @classmethod
    def _norm_access_code(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if len(v) > 32:
            raise ValueError("access_code 不能超过 32 个字符")
        return v or None

    @field_validator("password")
    @classmethod
    def _norm_password(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if v and not (4 <= len(v) <= 128):
            raise ValueError("password 长度须在 4-128 个字符之间")
        return v or None


class FlowOut(BaseModel):
    id: int
    name: str
    description: str = ""
    current_version: str = ""
    archived: bool = False
    starred: bool = False
    # Run27-E：开放端口下架开关（True = 已下架，触发返回 409；调度/Webhook 不受影响）
    open_disabled: bool = False
    # Run31-D 流程标签（列表 chips / 筛选条聚合；存量库迁移行 NULL 序列化为 []）
    tags: list[str] = Field(default_factory=list)
    # H6：软删除回收站（null = 正常；非空 = 已删除，前端回收站视图展示）
    deleted_at: datetime | None = None
    owner_id: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    # M1：列表自动摘要「N 个节点」由 Flow.node_count 属性推导（无存储字段）
    node_count: int = 0
    # 文件复用入口只依据草稿配置，打开文件时仍由文件接口校验可见性。
    can_reuse_file: bool = False
    # N3：最近一次运行聚合（流程列表「最近运行」列；无运行 = None，向后兼容）
    last_run_id: int | None = None
    last_run_status: str | None = None
    last_run_at: datetime | None = None

    @field_validator("tags", mode="before")
    @classmethod
    def _tags_none_to_empty(cls, v):
        """存量库迁移行 tags 列为 NULL：对外统一序列化为 []，不 500（与 DataSourceOut 同约定）。"""
        return v if v is not None else []

    class Config:
        from_attributes = True


class FlowUpdate(FlowSave):
    expected_revision: str | None = Field(default=None, max_length=64)


class SavedDraft(FlowOut):
    draft_revision: str


class DebugRunRequest(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)
    expected_revision: str | None = Field(default=None, max_length=64)


# Run42-C 发布版本备注：发布/回滚请求体可选 note（500 字符内；超长 → 422）
class PublishPreviewRequest(BaseModel):
    # 预览不保存草稿。未保存的画布可带上实际准备写入的 DSL。
    dsl: dict[str, Any] | None = None
    source_version: str | None = Field(default=None, min_length=1, max_length=16)
    expected_revision: str | None = Field(default=None, max_length=64)


class PublishRequest(BaseModel):
    note: str | None = Field(default=None, max_length=500)
    expected_revision: str | None = Field(default=None, max_length=64)
    expected_plan: str | None = Field(default=None, min_length=64, max_length=64)


class RollbackRequest(PublishRequest):
    pass


# Run49-C：流程复制携带项——测试用例 / Webhook / 定时任务，默认全 false 保持旧行为
# （旧版复制仅 DSL+描述+标签；携带项由调用方显式勾选）
class DuplicateFlowRequest(BaseModel):
    include_testcases: bool = False
    include_webhook: bool = False
    include_schedules: bool = False


def _validate_allow_ips(v: list[str] | None) -> list[str] | None:
    """Run29-E 来源 IP 白名单条目校验：每条须为合法 IPv4 地址或 IPv4 CIDR，非法 → 422。

    空串条目自动剔除（前端按逗号拆分后可能残留空白）；None（显式置空）原样返回，
    由调用方按「不限来源」处理。
    """
    if v is None:
        return v
    cleaned: list[str] = []
    for entry in v:
        entry = entry.strip()
        if not entry:
            continue
        try:
            net = ipaddress.ip_network(entry, strict=False)
        except ValueError as exc:
            raise ValueError(f"非法 IP/CIDR：{entry}") from exc
        if net.version != 4:
            raise ValueError(f"仅支持 IPv4 地址/CIDR：{entry}")
        cleaned.append(entry)
    return cleaned


class ApiKeyCreate(BaseModel):
    name: str
    flow_id: int | None = None  # 作用域：绑定流程（旧单流程档）
    # Run35-D 多流程白名单：非空 = 只可调这 N 个流程；空 = 全部流程。与 flow_id 二选一（互斥 422）
    flow_ids: list[int] = Field(default_factory=list)
    expires_at: datetime | None = None
    rate_limit_per_minute: int = 60
    # Run29-E：来源 IP 白名单（IPv4 或 CIDR，如 ["10.0.0.0/8","192.168.1.5"]；空数组 = 不限）
    allow_ips: list[str] = Field(default_factory=list)

    @field_validator("allow_ips")
    @classmethod
    def _check_allow_ips(cls, v: list[str] | None) -> list[str] | None:
        return _validate_allow_ips(v)

    @field_validator("flow_ids")
    @classmethod
    def _check_flow_ids(cls, v: list[int] | None) -> list[int]:
        """NULL → []（存量兼容）；元素须为正整数（流程 id 无 0/负数）。"""
        if v is None:
            return []
        for fid in v:
            if not isinstance(fid, int) or isinstance(fid, bool) or fid <= 0:
                raise ValueError(f"非法流程 id：{fid}")
        return list(dict.fromkeys(v))  # 去重保序

    @model_validator(mode="after")
    def _mutex_flow_scope(self) -> "ApiKeyCreate":
        """flow_id 与 flow_ids 二选一：同传（flow_id 非空且 flow_ids 非空）→ 422。"""
        if self.flow_id is not None and self.flow_ids:
            raise ValueError("flow_id 与 flow_ids 只能二选一（单流程用 flow_id，多流程用 flow_ids）")
        return self


class ApiKeyOut(BaseModel):
    id: int
    name: str
    key_prefix: str
    flow_id: int | None = None
    expires_at: datetime | None = None
    rate_limit_per_minute: int
    enabled: bool
    owner_id: int | None = None
    created_at: datetime | None = None
    # H2 使用审计：最近一次成功鉴权时间/来源（None = 从未使用，便于清理僵尸 Key）
    last_used_at: datetime | None = None
    last_used_source: str | None = None
    # Run29-E：来源 IP 白名单（空数组/None = 不限来源）
    allow_ips: list[str] = Field(default_factory=list)
    # Run35-D 多流程白名单（空数组 = 未启用白名单，按 flow_id/全部兜底）
    flow_ids: list[int] = Field(default_factory=list)

    class Config:
        from_attributes = True

    @field_validator("allow_ips", mode="before")
    @classmethod
    def _allow_ips_none_to_empty(cls, v):
        """存量库迁移行 allow_ips 列为 NULL：对外统一序列化为 []（= 不限来源），不 500（与 flow_ids 同约定）。"""
        return v or []

    @field_validator("flow_ids", mode="before")
    @classmethod
    def _flow_ids_none_to_empty(cls, v):
        """存量库迁移行 flow_ids 列为 NULL：对外统一序列化为 []，不 500（与 DataSourceOut tags 同约定）。"""
        return v or []


class ApiKeyUpdate(BaseModel):
    """编辑 API Key：仅提交需要变更的字段；expires_at 显式传 null 表示清除过期（永久）。"""

    name: str | None = None
    flow_id: int | None = None  # 作用域：绑定流程（null = 不限流程）
    expires_at: datetime | None = None
    rate_limit_per_minute: int | None = None
    # Run29-E：来源 IP 白名单（显式传 [] = 清除限制；条目非法 → 422）
    allow_ips: list[str] | None = None
    # Run35-D 多流程白名单（显式传 [] / null = 清除白名单；与 flow_id 同传非空互斥 422）
    flow_ids: list[int] | None = None

    @field_validator("allow_ips")
    @classmethod
    def _check_allow_ips(cls, v: list[str] | None) -> list[str] | None:
        return _validate_allow_ips(v)

    @field_validator("flow_ids")
    @classmethod
    def _check_flow_ids(cls, v: list[int] | None) -> list[int] | None:
        """NULL → []（显式传 null 语义 = 清除白名单）；元素须为正整数，去重保序。"""
        if v is None:
            return []
        for fid in v:
            if not isinstance(fid, int) or isinstance(fid, bool) or fid <= 0:
                raise ValueError(f"非法流程 id：{fid}")
        return list(dict.fromkeys(v))

    @model_validator(mode="after")
    def _mutex_flow_scope(self) -> "ApiKeyUpdate":
        """flow_id 与 flow_ids 显式同传且均非空 → 422（只传其一或传空不受限）。"""
        if "flow_id" in self.model_fields_set and "flow_ids" in self.model_fields_set:
            if self.flow_id is not None and self.flow_ids:
                raise ValueError("flow_id 与 flow_ids 只能二选一（单流程用 flow_id，多流程用 flow_ids）")
        return self


class ApiKeyCreated(ApiKeyOut):
    key: str  # 完整 Key，仅创建时返回


class ApiKeyPatch(BaseModel):
    """局部更新：启停（与 users/flows/schedules 的 PATCH 风格一致，body 传字段）。"""

    enabled: bool | None = None


class ApiKeyBatchRequest(BaseModel):
    """Run23-E API Key 批量操作请求体。

    ids 逐条校验：不存在 / 越权（普通用户操作他人 Key）跳过，返回 {updated, deleted, skipped}。
    enabled 仅 batch-toggle 使用（缺失 → 400）；batch-delete 忽略。
    """

    ids: list[int] = Field(default_factory=list)
    enabled: bool | None = None


class ApiKeyUsageDaily(BaseModel):
    """Run24-C：某 Key 某自然日（Asia/Shanghai）的调用次数。"""

    date: str  # YYYY-MM-DD
    total: int = 0


class ApiKeyUsage(BaseModel):
    """Run24-C：某 Key 在统计窗口内的调用聚合。

    窗口口径与 stats 模块一致：按 days 参数（默认 30 天）过滤 flow_runs，
    daily 固定为最近 7 个自然日（含今天，无数据日期补 0）。
    first_used_at 为该 Key 全历史首次调用时间（窗口外也计入）。
    """

    api_key_id: int
    total: int = 0
    success: int = 0  # status == "ok"
    failed: int = 0  # status == "error"
    rate_limited: int = 0  # status == "rate_limited"
    first_used_at: datetime | None = None
    daily: list[ApiKeyUsageDaily] = Field(default_factory=list)


class ApiKeyRunItem(BaseModel):
    """Run28-B：某 Key 单次调用记录（flow_runs 行投影，按 Key 归属下钻）。

    error 为错误摘要全文（前端负责截断展示 + title 悬停）；flow_id 为 NULL
    的孤儿行（流程已物理删除）flow_name 为空串，与 list_runs 口径一致。
    """

    run_id: int
    created_at: datetime | None = None
    flow_id: int | None = None
    flow_name: str = ""
    version: str = ""
    status: str = ""  # ok / error / rate_limited / running / cancelled
    duration_ms: int = 0
    row_count: int = 0
    error: str = ""


class ApiKeyRunList(BaseModel):
    """Run28-B：某 Key 调用明细分页结果（items 新→旧，与 list_runs 一致）。"""

    items: list[ApiKeyRunItem] = Field(default_factory=list)
    total: int = 0


class ScheduleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    flow_id: int
    version: str = Field(min_length=1, max_length=16)  # 已发布版本号
    cron: str = Field(min_length=1, max_length=64)  # 5 段 cron，服务端校验
    # Run40-C：调度时区（IANA 名，默认 Asia/Shanghai，服务端 zoneinfo 校验）
    tz: str = Field(default="Asia/Shanghai", max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)  # 支持 {{today}} 等占位符
    enabled: bool = True
    # Run35-F：失败外部通知开关（默认 true = 沿用全局通道现状；false = 不推外部渠道）
    notify_on_failure: bool = True
    # Run 13：失败重试（0 = 不重试）
    max_retries: int = Field(default=0, ge=0, le=10)
    retry_delay_minutes: int = Field(default=5, ge=1, le=1440)
    # Run41-B：调度链——运行成功后自动触发下游流程一次（NULL = 不触发）。
    # 指向自身 / 成环（A→B→A）由服务端 DFS 校验拒绝（400）。
    downstream_flow_id: int | None = Field(default=None)
    # Run46-C：调度备注（可选，导出/导入随包往返）
    description: str = Field(default="", max_length=512)


class SchedulePatch(BaseModel):
    """局部更新：改名 / 换版本 / 改 cron / 改时区 / 改参数 / 启停 / 失败推送开关 / 重试配置 / 下游链。"""

    name: str | None = None
    version: str | None = None
    cron: str | None = None
    # Run40-C：时区（None = 不改；修改后 next_run_at 按新时区重算）
    tz: str | None = Field(default=None, max_length=64)
    params: dict[str, Any] | None = None
    enabled: bool | None = None
    # Run35-F：per-schedule 失败外部通知开关（None = 不改）
    notify_on_failure: bool | None = None
    max_retries: int | None = Field(default=None, ge=0, le=10)
    retry_delay_minutes: int | None = Field(default=None, ge=1, le=1440)
    # Run41-B：下游流程（显式传 null = 清除链；不传 = 不改）。环/自指由服务端 DFS 校验拒绝。
    downstream_flow_id: int | None = Field(default=None)
    # Run46-C：调度备注（None = 不改；显式传空串 = 清空）
    description: str | None = Field(default=None, max_length=512)


class ScheduleSkipPatch(BaseModel):
    """Run44-B：跳过下一次运行开关（幂等设置/取消）。

    skip=True 设置「跳过下一次 cron 触发」；重复设置幂等（返回当前状态）。
    标记由调度 tick 的下次触发消费（跳过并自动清除）；手动「立即运行」不消费。
    """

    skip: bool


class ScheduleOut(BaseModel):
    id: int
    name: str
    flow_id: int
    version: str
    cron: str
    # Run40-C：调度时区（存量数据无该字段时回落默认 Asia/Shanghai）
    tz: str = "Asia/Shanghai"
    params: dict[str, Any] = Field(default_factory=dict)
    enabled: bool
    # Run35-F：失败外部通知开关（默认 true；false = 该任务失败不推外部渠道，站内通知保留）
    notify_on_failure: bool = True
    max_retries: int = 0
    retry_delay_minutes: int = 5
    retries_used: int = 0
    # Run41-B：调度链下游流程（NULL = 不触发；downstream_flow_name 为列表展示用）
    downstream_flow_id: int | None = None
    downstream_flow_name: str = ""
    # Run46-C：调度备注（可选，导出/导入随包往返）
    description: str = ""
    # Run30-F：连续失败计数（0 = 无失败；enabled=false 且 ≥1 = 自动暂停）与
    # 当前生效的自动暂停阈值（默认 5，settings_store 可配）——前端徽标 tooltip 用
    consecutive_failures: int = 0
    auto_pause_threshold: int = 5
    # Run32-F：累计运行统计（该调度触发产生的运行数 / 成功数；成功 = status=ok，
    # 与 L3 last_status 徽标同口径；从未运行 → 双双 0，前端显示「—」）
    run_count: int = 0
    success_count: int = 0
    # Run44-B：跳过下一次运行（True = 下一次 cron 触发将被跳过，触发后自动清除）
    skip_next_run: bool = False
    next_run_at: datetime | None = None
    # L3：上次运行反馈（数据治理闭环最后一环）。last_status 取值
    # None（从未运行）/ running / ok / error / rate_limited / cancelled；
    # 当前引擎运行记录在完成后落库，故实际由后端产出 None/ok/error/rate_limited，
    # running/cancelled 为前端兼容预留。last_run_id 供点击徽标直达运行详情。
    last_run_at: datetime | None = None
    last_status: str | None = None
    last_duration_s: float | None = None
    last_run_id: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    flow_name: str = ""
    # N5：流程当前已发布版本（调度绑定版本落后时前端提示「可更新」）
    flow_latest_version: str = ""

    class Config:
        from_attributes = True


class BackupImportRequest(BaseModel):
    """J1 全量备份导入请求。

    data=备份文件 JSON（/api/backup/export 产物）；dry_run=True 仅做校验与
    预览不落库；mode 为名称冲突策略：error=报错（409 逐条列出）/ overwrite=覆盖同名资源。
    """

    data: dict[str, Any]
    dry_run: bool = False
    mode: str = Field(default="error", pattern="^(error|overwrite)$")


class RetentionSettingsUpdate(BaseModel):
    """Run22-B：数据保留策略更新（部分更新：只提交出现的键）。

    五个字段均为 0 = 不清理；ge=0 拒绝负值（防手滑把历史全删）。
    """

    runs_retention_days: int | None = Field(default=None, ge=0)
    notifications_retention_days: int | None = Field(default=None, ge=0)
    audit_retention_days: int | None = Field(default=None, ge=0)
    # Run40-F：webhook 投递记录保留天数（webhook_deliveries，未设置回落 config 默认 30，0 = 不清理）
    webhook_deliveries_retention_days: int | None = Field(default=None, ge=0)
    # Run48-A：登录会话行保留天数（user_sessions，未设置默认 30，0 = 不清理）
    sessions_retention_days: int | None = Field(default=None, ge=0)
    # Run48-B：数据源测试日志保留天数（datasource_test_log，未设置回落 config 默认 90，0 = 不清理）
    datasource_test_log_retention_days: int | None = Field(default=None, ge=0)


class SessionSettingsUpdate(BaseModel):
    """Run28-D：登录会话时长（分钟）更新。

    值域白名单 [15, 60, 480, 1440, 10080]（15min/1h/8h/24h/7d）由
    settings_store 校验：非法值不落库、回退当前生效值（不报错，见 PUT /session）。
    ge=1 仅拦截非正数（如 0/-1 这种明显手滑），白名单外正值走回退语义。
    """

    session_ttl_minutes: int | None = Field(default=None, ge=1)


class SecuritySettingsUpdate(BaseModel):
    """Run29-A：登录失败锁定阈值更新（部分更新：只提交出现的键）。

    login_fail_limit 白名单 [3,5,8,10]（次）、login_lock_minutes 白名单
    [1,5,10,15,30,60]（分钟）由 settings_store 校验：非法值不落库、回退
    当前生效值（不报错，见 PUT /api/settings/security）。ge=1 仅拦截非正数。
    Run45-D：require_2fa 为强制 2FA 策略开关（布尔，仅管理员可写；False 时
    行为与引入前一致）。
    """

    login_fail_limit: int | None = Field(default=None, ge=1)
    login_lock_minutes: int | None = Field(default=None, ge=1)
    # Run45-D：强制全员开启两步验证（True = 未绑定用户登录被拦截，绑定后恢复）
    require_2fa: bool | None = None
    # Run46-D：密码复杂度策略（最小长度 6~64 / 复杂要求开关，非法值后端回退不落库）
    password_min_length: int | None = Field(default=None, ge=6, le=64)
    password_require_complex: bool | None = None


class ScheduleAutoPauseUpdate(BaseModel):
    """Run30-F：调度连续失败自动暂停阈值更新。

    schedule_auto_pause_threshold 白名单 [3,5,8,10]（次）由 settings_store 校验：
    非法值不落库、回退当前生效值（不报错，见 PUT /api/settings/schedule-auto-pause）。
    ge=1 仅拦截非正数。
    """

    schedule_auto_pause_threshold: int | None = Field(default=None, ge=1)


class UserRateLimitUpdate(BaseModel):
    """Run41-C：开放端口用户维度限流阈值（次/分钟）更新。

    值域 [1, 10000]（正整数）：0/-1/10001/非数字 由 ge/le 校验拦截 → 422
    （与 retention 的 ge=0 同语义：非法值直接拒绝，不落库）。
    """

    user_rate_limit_per_minute: int | None = Field(default=None, ge=1, le=10000)


class RowChangeThresholdUpdate(BaseModel):
    """Run41-E：调度运行行数差异告警阈值（%）更新。

    row_change_threshold_percent 0 = 关闭差异告警（不通知），默认 50；
    负数由 ge=0 拒绝（422，不落库）；DB 脏值（非数字）读取时回落默认 50
    （见 PUT /api/settings/row-change-threshold）。
    """

    row_change_threshold_percent: int | None = Field(default=None, ge=0)


class FlowVersionKeepUpdate(BaseModel):
    """Run47-D：流程版本保留数（条）更新。

    flow_version_keep_count 默认 50，最小 10：低于 10（含 0/负数）由 ge=10
    拦截（422，不落库）；DB 脏值（非数字/低于下限）读取时回落默认 50
    （见 PUT /api/settings/flow-version-keep）。
    """

    flow_version_keep_count: int | None = Field(default=None, ge=10)
