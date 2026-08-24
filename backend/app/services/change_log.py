"""业务数据改动记录服务（orgspace P2-E）。

change_log 是「谁在何时对什么做了什么」的业务留痕（00 文档 §5），区别于
audit_logs 的安全审计双轨：
- 只增不改不删（本模块只提供追加，无更新/删除入口）；
- org_id NULL = 个人空间动作（改动记录全量化），非空 = 组织内动作；
- summary 是人话摘要（§8-1 差异化特色）：「张三 更新了 流程《日报》」级别，
  列表直接展示；diff 为字段级变更 {field: [old, new]}，大对象只存关键字段。

六路由写路径挂钩（flows/datasources/forms/api_keys/schedules/testcases 的
create/update/delete 与 runs/share 动作）统一经 record_change 落 change_log；
挂钩只追加、不改原响应形状（卡面铁律）。actor=None（公开分享等匿名动作）
以 actor_id=0 哨兵落库——actor_id NOT NULL 且 SQLite 默认不启用外键强制，
0 表示「非登录用户」，前端按匿名展示。
"""
from __future__ import annotations

import copy as _copy
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from ..models import ChangeLog, User


def _json_safe(value):
    """diff 值 JSON 安全化（SQLite JSON 列序列化兜底）。

    datetime/date → ISO 字符串；Decimal → float；其余不可序列化类型 → str。
    在 record_change 入口统一过一遍，任何挂钩传进来的旧值形态都不会炸存储。
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    return str(value)

# 实体类型中文标签（summary 拼装用）
_ENTITY_LABELS = {
    "flow": "流程",
    "datasource": "数据源",
    "form": "表单",
    "api_key": "API Key",
    "schedule": "定时任务",
    "testcase": "测试用例",
}

# 动作中文动词（action 字面量冻结于 01-轨道文本：create/update/delete/run/share/permission_change）
_ACTION_VERBS = {
    "create": "创建了",
    "update": "更新了",
    "delete": "删除了",
    "run": "运行了",
    "share": "分享了",
    "permission_change": "变更了权限",
}


def diff_dicts(old: dict | None, new: dict | None) -> dict[str, list]:
    """dict 对比出字段级变更 {field: [old, new]}（卡面验收的 diff 辅助函数）。

    - 只列值有变化的字段，键序按 old→new 出现顺序稳定输出；
    - 仅在一侧存在的键：缺失一侧记 None（[old, None] / [None, new]）；
    - 浅比较（值相等判定 ==），调用方自行决定跟踪哪些关键字段——大对象
      （DSL/表单定义）不入 diff，与 §5「大对象只存关键字段」一致。
    """
    old = old or {}
    new = new or {}
    result: dict[str, list] = {}
    for key in dict.fromkeys([*old.keys(), *new.keys()]):
        ov = old.get(key)
        nv = new.get(key)
        if ov != nv:
            result[key] = [ov, nv]
    return result


def _display_name(user: User | None) -> str:
    """摘要里的操作者名：昵称优先，回退用户名；匿名动作显示「有人」。"""
    if user is None:
        return "有人"
    return user.nickname or user.username


def summarize(
    actor: User | None,
    action: str,
    entity_type: str,
    entity_label: str | None = None,
    extra: str = "",
) -> str:
    """拼人话摘要（§8-1 特色）：「张三 更新了 流程《日报》（name、tags）」。

    - entity_label 传资源显示名（通常 .name）；None 时只说类型不说名字；
    - extra 追加括注（变更字段 / 来源说明等），空串省略；
    - 截断到 256（ChangeLog.summary 列宽），绝不因超长抛错。
    """
    verb = _ACTION_VERBS.get(action, action)
    type_label = _ENTITY_LABELS.get(entity_type, entity_type)
    target = f"{type_label}《{entity_label}》" if entity_label else type_label
    text = f"{_display_name(actor)} {verb} {target}"
    if extra:
        text += f"（{extra}）"
    return text[:256]


def resource_org_id(resource) -> int | None:
    """资源当前组织归属：模型有 org_id 属性用之；缺属性（契约先行期对象/
    无归属模型）一律视为个人空间返回 None——存量语义完全不变。"""
    org_id = getattr(resource, "org_id", None)
    try:
        return int(org_id) if org_id is not None else None
    except (TypeError, ValueError):
        return None


def record_change(
    db: Session,
    *,
    actor: User | None,
    entity,
    action: str,
    entity_type: str,
    entity_id: int | None = None,
    summary: str | None = None,
    diff: dict | None = None,
    org_id: int | None = None,
) -> ChangeLog:
    """追加一条改动记录（不 commit，随调用方既有事务提交；§5 冻结契约）。

    参数语义：
    - actor：登录操作者；None = 匿名/系统身份（公开分享运行）→ actor_id 落 0 哨兵；
    - entity：ORM 资源行——entity_id 缺省取其 id、org_id 缺省取其 org_id
      （resource_org_id 口径：个人空间为 NULL）、summary 缺省按其 name 现拼人话摘要；
    - entity_type/entity_id/action：§5 字面量冻结（entity_id 显式传参用于
      entity 行不可用的场景，如清空用例记到 flow 上）;
    - summary：缺省自动 summarize（人话摘要）；显式传入优先（截断 256）；
    - diff：{field: [old, new]}，仅 update 类需要，其他动作传 None；
    - org_id：显式覆盖自动判定（如 run 动作把调度运行记到流程所属组织）。

    返回未提交的 ChangeLog 行；异常安全：本函数只做内存构造与 db.add，
    不产生额外查询，不影响原响应形状。
    """
    if entity_id is None:
        entity_id = int(getattr(entity, "id", 0) or 0)
    if org_id is None and entity is not None:
        org_id = resource_org_id(entity)
    if summary is None:
        summary = summarize(actor, action, entity_type, getattr(entity, "name", None))
    row = ChangeLog(
        org_id=org_id,
        actor_id=int(actor.id) if actor is not None else 0,
        entity_type=entity_type,
        entity_id=int(entity_id),
        action=action,
        summary=(summary or "")[:256],
        diff=_json_safe(_copy.deepcopy(diff)) if diff is not None else None,
    )
    db.add(row)
    # orgspace X2：组织内动作转发 SSE 组织广播（resource.changed）。放本模块
    # 尾部而非六路由——P2-E 已挂 record_change 的写路径免费获得广播，且
    # 个人空间动作（org_id NULL）照旧零广播。发射失败不影响落库（内部兜底）。
    if row.org_id:
        from .org_events import emit_resource_changed

        emit_resource_changed(
            db, org_id=row.org_id, entity_type=row.entity_type,
            entity_id=row.entity_id, action=row.action,
            summary=row.summary or "", actor=actor,
        )
    return row
