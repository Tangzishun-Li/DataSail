"""流程导出/导入/分享（C2）共用逻辑。

- token：secrets 随机生成，库里只存 sha256 哈希（同 API Key 的存储约定）
- 脱敏：分享视图 / 导入时擦除敏感配置键（password/token/secret 等），
  并把 sql_source 的数据源引用置空（提示「需在导入后选择」），避免跨环境
  迁移时把内部数据源 id / 凭据带出。
"""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

SHARE_DEFAULT_DAYS = 7

# 分享有效期天数白名单（Run 19-B）：前端下拉与后端共用同一契约；
# 另有 null/0 表示长期有效（expires_at=None），不在此白名单内
SHARE_EXPIRY_DAYS_WHITELIST = (1, 7, 30, 90, 365)

# 敏感配置键：命中即擦除（对 config 里的键名做匹配；constant 的 rows 与
# start 的 params 属于数据/表达式，不在此列，见 _scrub_value 的跳过路径）
_SENSITIVE_KEY = re.compile(
    r"(password|passwd|secret|token|api[_-]?key|authorization|credential|private[_-]?key)",
    re.IGNORECASE,
)

# 递归擦除时视为「数据而非配置」的键：整棵子树原样保留
# （rows=constant 数据行；params=sql_source 的参数名→表达式映射，参数名是
# 用户自定义的，可能叫 password/token，值只是表达式，不是凭据）
_DATA_KEYS = {"rows", "params", "field_notes"}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def is_expired(expires_at: datetime | None) -> bool:
    """过期判断：SQLite 读回的是 naive datetime，需先补时区再比较。"""
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at < now_utc()


def make_share_token() -> tuple[str, str, str]:
    """生成 (token 明文, 展示前缀, sha256 哈希)。token 仅返回一次，库中只存哈希。"""
    token = secrets.token_urlsafe(32)
    return token, token[:8], hash_token(token)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def hash_access_code(code: str) -> str:
    """访问码哈希：同 token_hash 的 sha256 约定，明文不落库。"""
    return hash_token(code)


def default_expiry(days: int = SHARE_DEFAULT_DAYS) -> datetime:
    return now_utc() + timedelta(days=days)


def validate_expires_days(days: int | None) -> None:
    """校验分享有效期天数：None/0=长期有效；白名单 {1,7,30,90,365} 合法；其余抛 ValueError。

    调用方（flows.py share_flow）把 ValueError 转 HTTPException(422)，
    与 schedules.py _validate_cron_or_422 同一先例。
    """
    if days is None or days == 0:
        return
    if days not in SHARE_EXPIRY_DAYS_WHITELIST:
        raise ValueError(
            f"expires_days 必须为 {SHARE_EXPIRY_DAYS_WHITELIST} 天之一，或 null/0 表示长期有效；当前值: {days}"
        )


def revoke_flow_share(db, flow, user, ip: str) -> bool:
    """撤销流程分享（幂等）：删除分享记录 + 写审计，返回是否确有分享被撤销。

    flows.py DELETE /api/flows/{id}/share 与 shares.py DELETE /api/shares/{flow_id}
    共用同一套撤销逻辑，保证行为一致（token 立即失效、留审计）。
    """
    from .audit import write_audit

    if flow.share is None:
        return False
    db.delete(flow.share)
    write_audit(db, user, "share_revoke", "flow_share", flow.id, {"name": flow.name}, ip=ip)
    db.commit()
    return True


def _scrub_value(value, *, in_data: bool = False):
    """递归擦除敏感键。in_data=True 表示当前子树属于数据区，原样返回。"""
    if in_data:
        return value
    if isinstance(value, dict):
        out: dict = {}
        for k, v in value.items():
            child_is_data = in_data or k in _DATA_KEYS
            if _SENSITIVE_KEY.search(k) and not child_is_data:
                out[k] = None  # 键名保留、值清空：前端面板不至于崩，也不泄露内容
            else:
                out[k] = _scrub_value(v, in_data=child_is_data)
        return out
    if isinstance(value, list):
        return [_scrub_value(v, in_data=in_data) for v in value]
    return value


def _scrub_node_config(node: dict) -> list[str]:
    """擦除单个节点 config 中的敏感键，返回被擦除的键名列表。"""
    config = node.get("config")
    if not isinstance(config, dict):
        return []
    removed = [k for k in config if _SENSITIVE_KEY.search(k)]
    node["config"] = _scrub_value(config)
    return removed


def sanitize_for_share(dsl: dict) -> tuple[dict, list[dict]]:
    """分享视图脱敏：深拷贝 DSL，擦除敏感配置键、数据源引用置空。

    返回 (脱敏后的 dsl, warnings)。warnings: [{"node_id", "message"}]。
    """
    import copy as _copy

    out = _copy.deepcopy(dsl)
    warnings: list[dict] = []
    for node in out.get("nodes", []):
        node_id = node.get("id", "")
        removed = _scrub_node_config(node)
        if node.get("type") == "sql_source":
            cfg = node.setdefault("config", {})
            if cfg.get("datasource_id") is not None:
                cfg["datasource_id"] = None
                warnings.append(
                    {"node_id": node_id, "message": "数据源引用已隐藏，需在导入后重新选择"}
                )
        for key in removed:
            warnings.append(
                {"node_id": node_id, "message": f"已移除敏感配置字段 {key}"}
            )
    return out, warnings


def sanitize_for_import(dsl: dict) -> tuple[dict, list[dict]]:
    """导入前脱敏：只擦除敏感键（数据源引用重映射见 remap_datasource_refs）。"""
    import copy as _copy

    out = _copy.deepcopy(dsl)
    warnings: list[dict] = []
    for node in out.get("nodes", []):
        node_id = node.get("id", "")
        removed = _scrub_node_config(node)
        for key in removed:
            warnings.append(
                {"node_id": node_id, "message": f"已移除敏感配置字段 {key}"}
            )
    return out, warnings


def remap_datasource_refs(dsl: dict, visible_ids: set[int]) -> tuple[dict, list[dict]]:
    """按导入者可见的数据源集合重映射 sql_source 引用。

    引用可见 → 原样保留（同环境迁移可直接运行）；引用不可见/为空 → 置空并提示。
    返回 (新 dsl, warnings)。
    """
    import copy as _copy

    out = _copy.deepcopy(dsl)
    warnings: list[dict] = []
    for node in out.get("nodes", []):
        if node.get("type") != "sql_source":
            continue
        cfg = node.setdefault("config", {})
        ds_id = cfg.get("datasource_id")
        if ds_id is None:
            continue
        if ds_id in visible_ids:
            continue
        cfg["datasource_id"] = None
        warnings.append(
            {
                "node_id": node.get("id", ""),
                "message": f"数据源 #{ds_id} 不可见，已重置为空，请在导入后重新选择",
            }
        )
    return out, warnings
