"""站内通知（F7）+ 外部告警推送（Q1）：通知写入 / 去重 / API Key 预警扫描。

写通知的事件源：
- schedule_failed：定时任务执行失败且重试耗尽（scheduler.execute_schedule）
- schedule_auto_paused：连续失败达到阈值自动暂停（Run30-F 熔断，scheduler）
- webhook_auto_disabled：Webhook 连续失败达到阈值自动停用（Run39-B 熔断，webhooks）
- run_failed：开放端口调用失败（routers/open.py，仅已发布流程）
- testcase_failed：测试用例回归失败（Run46-E，routers/testcases.py 一键回归 / 单用例运行）
- key_expiring：API Key 7 天内过期 / 已过期（自动禁用并落审计）/ 近 24h 用量 ≥80% 日限流容量
  （scan_key_warnings 扫描，挂在天tick 与启动时执行；Run47-B 起过期且启用中的 Key 扫描即自动停用）

去重策略：失败类通知按 (user, kind, schedule_id|flow_id) 1 小时内去重，
避免重试风暴/短时间重复失败刷屏；Key 预警为状态类，按 (user, kind, title)
7 天去重（title 含 key 前缀，天然按 Key 隔离），避免每 30s 扫描重复写入。

Q1 外部告警推送：三类失败/预警事件在「站内通知新写入」时同步推送到配置的
外部通道（通用 Webhook / 企业微信机器人 / 钉钉机器人）。去重在写入前完成，
推送频率自然跟随站内去重窗口；推送失败仅 warning 不影响主流程。
通道配置见 config.py（env）+ AppSetting（管理端运行时覆盖），管理端入口
GET/PATCH /api/admin/alert-config（routers/admin.py）。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy.orm import Session

from .audit import write_audit
from .config import settings
from .models import ApiKey, AppSetting, Flow, FlowRun, FlowSchedule, FlowWebhook, Notification, User

logger = logging.getLogger(__name__)

UTC = timezone.utc

KIND_SCHEDULE_FAILED = "schedule_failed"
KIND_SCHEDULE_AUTO_PAUSED = "schedule_auto_paused"
# Run39-B：Webhook 连续失败达阈值自动停用（熔断）
KIND_WEBHOOK_AUTO_DISABLED = "webhook_auto_disabled"
KIND_KEY_EXPIRING = "key_expiring"
KIND_RUN_FAILED = "run_failed"
# Run44-B：调度「跳过下一次运行」被 cron 触发消费（站内通知，非告警不推外部）
KIND_SCHEDULE_SKIPPED = "schedule_skipped"
# Run36-A：系统级事件（管理员强制下线等），不走外部告警推送
KIND_SYSTEM = "system"
# Run46-E：测试用例回归失败（一键回归 / 单用例运行，仅站内通知——Q1 外部告警
# 推送范围外，避免回归频繁触发告警风暴；如后续纳入外部推送，需把本 kind
# 加入 _EXTERNAL_ALERT_KINDS）
KIND_TESTCASE_FAILED = "testcase_failed"

# 失败类通知去重窗口：同 schedule/flow 1 小时内只留一条
_FAIL_DEDUPE_HOURS = 1
# Key 预警去重窗口：状态类通知 7 天内不重复（覆盖「7 天内过期」整个预警期）
_KEY_DEDUPE_DAYS = 7
# Key 预警：7 天内过期 / 近 24h 用量达日容量 80%
_EXPIRY_WINDOW_DAYS = 7
_USAGE_WINDOW_HOURS = 24
_USAGE_RATIO = 0.8

# Q1 外部告警推送：通道 key（app_settings 行 key / config 字段名）→ 中文名。
# 任一通道配置了 URL 即启用；全部未配置 = 仅站内通知。
ALERT_CHANNELS: dict[str, str] = {
    "alert_webhook_url": "通用 Webhook",
    "alert_wecom_webhook_url": "企业微信机器人",
    "alert_dingtalk_webhook_url": "钉钉机器人",
    "alert_feishu_webhook_url": "飞书机器人",
}
# 外部推送只跟三类失败/预警事件（与站内通知 kind 对齐）
_EXTERNAL_ALERT_KINDS = {KIND_SCHEDULE_FAILED, KIND_RUN_FAILED, KIND_KEY_EXPIRING}
# 单通道推送超时：告警是尽力而为，5s 内发不出就放弃，绝不影响主流程
_WEBHOOK_TIMEOUT_SECONDS = 5.0

# Run52-E 免打扰时段：成功/信息类通知在用户免打扰时段内静默（不落库不推送）。
# 当前系统尚无成功类通知写入源（调度成功不写站内通知）；schedule_succeeded 为
# 预留 kind（后续成功类通知写入即自动受免打扰约束）。失败/系统/告警类不在本
# 集合，永远落库——失败必须可见，勿静默吞掉失败。
QUIET_SUPPRESSIBLE_KINDS = frozenset({"schedule_succeeded"})
# 免打扰时段按部署默认时区解释（与调度默认时区同口径：scheduler.DEFAULT_TZ）。
# 用户在设置页选择的是本地时间，单机部署下本地时区 = 部署时区。
_QUIET_TZ = ZoneInfo("Asia/Shanghai")


def effective_alert_urls(db: Session | None = None) -> dict[str, str]:
    """解析各通道当前生效的 Webhook URL（key → url，未配置为 ""）。

    优先级：app_settings 行（管理端「设置 → 告警推送」运行时写入）> config env
    （DATASAIL_ALERT_*）。DB 行不存在时回落 env，清空保存 = 删行 = 恢复 env 值。
    """
    effective = {key: (getattr(settings, key) or "") for key in ALERT_CHANNELS}
    if db is not None:
        rows = (
            db.query(AppSetting)
            .filter(AppSetting.key.in_(list(ALERT_CHANNELS)))
            .all()
        )
        for row in rows:
            effective[row.key] = row.value or ""
    return effective


def _post_webhook(url: str, payload: dict) -> httpx.Response:
    """单通道 HTTP 推送（同步，超时 5s）。返回响应，状态码由调用方判定。"""
    return httpx.post(url, json=payload, timeout=_WEBHOOK_TIMEOUT_SECONDS)


def _channel_payload(key: str, kind: str, title: str, body: str, detail: dict) -> dict:
    """单通道消息体：与真实失败通知完全同构（测试通知复用同一构造）。

    - 通用 Webhook：结构化 JSON {app, kind, title, body, detail, time}；
    - 企微 / 钉钉：官方群机器人 text 格式 {msgtype:"text", text:{content}}，
      content 为「标题 + 正文」多行文本（text 消息不支持 Markdown 富文本）；
    - 飞书：自定义机器人官方 text 格式 {msg_type:"text", content:{text}}——
      键名与企微/钉钉不同（msg_type 下划线 / content.text，见 open.feishu.cn
      「自定义机器人 → 发送文本消息」），已按飞书官方文档核对实现。
    """
    if key == "alert_webhook_url":
        return {
            "app": "DataSail",
            "kind": kind,
            "title": title,
            "body": body,
            "detail": detail,
            "time": _now_utc().isoformat(),
        }
    content = f"【DataSail 告警】{title}\n{body}"
    if detail:
        extra = " ".join(f"{k}={v}" for k, v in detail.items() if v is not None)
        if extra:
            content += f"\n{extra}"
    if key == "alert_feishu_webhook_url":
        return {"msg_type": "text", "content": {"text": content}}
    return {"msgtype": "text", "text": {"content": content}}


def _post_channel(key: str, url: str, kind: str, title: str, body: str, detail: dict) -> str | None:
    """单通道 HTTP 推送（同步，超时 5s），返回错误串（成功为 None）。

    真实失败通知与「发送测试通知」共用此投递路径——同一消息体构造、
    同一 _post_webhook 超时逻辑，测试结果即真实可达性。失败判定：
    网络异常 / 超时 / 非 2xx 响应（如企微钉钉返回 4xx 错误码、网关 502）
    一律视为失败（Run44-C 修正：此前非 2xx 被当作成功，坏地址/坏 token
    测不出问题）；异常不抛出——通知失败绝不阻断主流程（调用方按返回
    错误串降级，仅 logger.warning）。
    """
    try:
        resp = _post_webhook(url, _channel_payload(key, kind, title, body, detail))
        if not (200 <= resp.status_code < 300):
            msg = f"HTTP {resp.status_code}"
            logger.warning(
                "external alert push failed channel=%s kind=%s url=%s status=%s",
                key, kind, url.split("?")[0], resp.status_code,
            )
            return msg
        return None
    except Exception as exc:  # noqa: BLE001 —— 通知失败不阻断主流程
        logger.warning(
            "external alert push failed channel=%s kind=%s url=%s error=%s",
            key, kind, url.split("?")[0], str(exc)[:200],
        )
        return str(exc)


def push_external_alert(
    kind: str,
    title: str,
    body: str,
    detail: dict | None = None,
    *,
    db: Session | None = None,
) -> int:
    """失败/预警事件的外部告警推送（通用 Webhook / 企微 / 钉钉 / 飞书，按配置依次发送）。

    - 未配置任何通道：零调用直接返回（不影响站内通知）；
    - 逐通道投递复用 _post_channel（与「发送测试通知」同一路径）；
    - 任一通道失败（网络 / 超时 / 非 2xx）仅 logger.warning，不抛异常——
      通知失败绝不能影响主流程（定时任务 / 开放端口 / 预警扫描）；
    - 调用时机由调用方保证「仅新写入时推送」，频率自然跟随站内去重窗口（1h/7d）。
    返回成功推送的通道数（测试断言用）。
    """
    channels = effective_alert_urls(db)
    configured = {key: url for key, url in channels.items() if url.strip()}
    if not configured:
        return 0
    detail = dict(detail or {})
    detail.setdefault("kind", kind)
    sent = 0
    for key, url in configured.items():
        if _post_channel(key, url, kind, title, body, detail) is None:
            sent += 1
    return sent


def push_test_alert(db: Session | None = None) -> list[dict]:
    """Run44-C：配置后一键验证——按当前生效通道各发一条「测试通知」。

    - 复用 _post_channel：与真实失败通知完全相同的投递路径 / 消息体结构 / 超时；
    - 逐通道返回 {channel, name, status: ok|skipped|error, error?}——
      skipped = 该通道未配置；全部未配置返回 []（调用方转 200 + note 提示）；
    - 决策：不落站内通知——测试消息是配置验证动作，不污染通知列表 / 未读红点
      （kind=test 亦不在站内通知 VALID_KINDS 白名单，落库需扩白名单，无意义）；
    - 消息体带时间戳与来源标注（收到即代表配置生效）。
    """
    channels = effective_alert_urls(db)
    configured = {key: url for key, url in channels.items() if url.strip()}
    if not configured:
        return []
    detail = {"kind": "test", "source": "settings-page"}
    title = "DataSail 测试通知"
    body = f"配置验证：{_now_utc().isoformat()}（由设置页「发送测试通知」发出，收到即代表配置生效）"
    results: list[dict] = []
    for key in ALERT_CHANNELS:
        url = configured.get(key, "")
        if not url:
            results.append(
                {"channel": key, "name": ALERT_CHANNELS[key], "status": "skipped", "error": None}
            )
            continue
        err = _post_channel(key, url, "test", title, body, dict(detail))
        results.append(
            {
                "channel": key,
                "name": ALERT_CHANNELS[key],
                "status": "ok" if err is None else "error",
                "error": err,
            }
        )
    return results


def _now_utc() -> datetime:
    """当前 UTC 时间（带 tz）。落库比较统一用 aware，避免与 ORM 对象上的 aware 值比较报错。"""
    return datetime.now(UTC)


def in_quiet_hours(db: Session, user_id: int, now: datetime | None = None) -> bool:
    """Run52-E：用户通知免打扰时段判断（偏好未设置 = 关闭，返回 False）。

    - 起止为「一天内分钟数」[0,1439]，按部署默认时区（_QUIET_TZ，Asia/Shanghai，
      与调度默认时区同口径）解释为本地时间；
    - start < end：now 落在 [start, end) 内为 True；
    - start > end：跨午夜（如 22:00-07:00）——now 落在 [start, 1440) ∪ [0, end)
      内为 True（任务卡边界两例：22:00 与 03:00 均在时段内，12:00 在时段外）；
    - now 为 UTC aware 时间，缺省取当前时刻（测试可注入固定时刻）。
    """
    if now is None:
        now = _now_utc()
    user = db.get(User, user_id)
    start, end = (user.quiet_start_min, user.quiet_end_min) if user else (None, None)
    if start is None or end is None:
        return False
    local = now.astimezone(_QUIET_TZ)
    cur = local.hour * 60 + local.minute
    if start > end:  # 跨午夜
        return cur >= start or cur < end
    return start <= cur < end


def _user_subscribed(db: Session, user_id: int, flow_id: int | None) -> bool:
    """Run41-F 按流程订阅过滤：用户 notify_subscriptions 非空且 flow_id 不在其中 → False（跳过发送）。

    空列表 / None = 兼容语义「全收」（存量用户行为不变）；flow_id 为 None 的
    通知（无流程维度）不受订阅影响。
    """
    if flow_id is None:
        return True
    user = db.get(User, user_id)
    subs = user.notify_subscriptions if user else None
    if not subs:
        return True
    return flow_id in subs


def create_notification(
    db: Session,
    *,
    user_id: int,
    kind: str,
    title: str,
    body: str = "",
    flow_id: int | None = None,
    schedule_id: int | None = None,
    push_external: bool = True,
) -> Notification | None:
    """写入一条站内通知（不提交，由调用方统一 commit；flush 保证同会话去重查询可见）。

    push_external=False（Run35-F 调度级开关短路用）：仅写站内通知，不推外部告警渠道。
    Run52-E：免打扰时段内成功/信息类通知被静默时返回 None（不落库）。
    """
    # Run52-E 免打扰时段：成功/信息类通知（QUIET_SUPPRESSIBLE_KINDS）在用户免打扰
    # 时段内不落库（静默跳过，无 SSE 事件、无外部推送——通知根本没产生）。
    # 失败/系统/告警类不受影响——失败必须可见，勿静默吞掉失败。返回 None，
    # 调用方全部忽略返回值（notify_* 去重均在写入前完成），语义安全。
    if kind in QUIET_SUPPRESSIBLE_KINDS and in_quiet_hours(db, user_id):
        logger.info("notification suppressed by quiet hours kind=%s user_id=%s", kind, user_id)
        return None
    n = Notification(
        user_id=user_id,
        kind=kind,
        title=title,
        body=body,
        flow_id=flow_id,
        schedule_id=schedule_id,
    )
    db.add(n)
    db.flush()
    # I1 SSE：通知写入即发布事件（红点即时变化，不再等 30s 轮询）
    from .events import publish_notification

    publish_notification(n)
    # Q1 外部告警推送：三类失败/预警事件在「新写入」时同步推送企微/钉钉/通用
    # Webhook。去重由调用方在写入前完成（_has_recent），此处仅新通知触发推送，
    # 频率自然跟随站内去重窗口（失败类 1h / Key 预警 7d），不会风暴。
    # Run35-F：per-schedule notify_on_failure=false 时调用方传 push_external=False，
    # 跳过外部推送（站内通知不受影响）。
    if push_external and kind in _EXTERNAL_ALERT_KINDS:
        push_external_alert(
            kind,
            title,
            body,
            {"user_id": user_id, "flow_id": flow_id, "schedule_id": schedule_id},
            db=db,
        )
    return n


def _has_recent(
    db: Session,
    *,
    user_id: int,
    kind: str,
    title: str | None = None,
    flow_id: int | None = None,
    schedule_id: int | None = None,
    hours: int,
) -> bool:
    """hours 小时内是否已存在同类通知（按给定维度匹配，None 维度不参与过滤）。"""
    q = db.query(Notification.id).filter(
        Notification.user_id == user_id,
        Notification.kind == kind,
        Notification.created_at >= _now_utc() - timedelta(hours=hours),
    )
    if title is not None:
        q = q.filter(Notification.title == title)
    if flow_id is not None:
        q = q.filter(Notification.flow_id == flow_id)
    if schedule_id is not None:
        q = q.filter(Notification.schedule_id == schedule_id)
    return db.query(q.exists()).scalar() is True


def notify_schedule_failed(
    db: Session, schedule: FlowSchedule, error: str, *, push_external: bool = True
) -> None:
    """定时任务执行失败（重试耗尽 / 未配置重试）：写站内通知，同任务 1 小时内去重。

    资源已删（flow 不存在）时仍以 schedule 自身信息发通知；owner 缺失（存量数据
    未回填）则跳过。
    Run35-F：push_external=False（调度 notify_on_failure 关闭时由 scheduler 传入）
    → 只写站内通知，不推外部告警渠道。
    """
    user_id = schedule.owner_id
    if user_id is None:
        return
    # Run41-F：按流程订阅——未订阅该流程时跳过发送（站内 + 外部推送同路径）
    if not _user_subscribed(db, user_id, schedule.flow_id):
        return
    if _has_recent(
        db,
        user_id=user_id,
        kind=KIND_SCHEDULE_FAILED,
        schedule_id=schedule.id,
        hours=_FAIL_DEDUPE_HOURS,
    ):
        return
    flow = db.get(Flow, schedule.flow_id)
    flow_name = flow.name if flow else f"流程 #{schedule.flow_id}"
    create_notification(
        db,
        user_id=user_id,
        kind=KIND_SCHEDULE_FAILED,
        title=f"定时任务「{schedule.name}」执行失败",
        body=f"{flow_name}（{schedule.cron}）：{(error or '执行失败')[:200]}",
        flow_id=schedule.flow_id,
        schedule_id=schedule.id,
        push_external=push_external,
    )
    logger.info("notification created kind=schedule_failed schedule_id=%s user_id=%s", schedule.id, user_id)


def notify_schedule_auto_paused(
    db: Session, schedule: FlowSchedule, failures: int, threshold: int
) -> None:
    """Run30-F：连续失败达到阈值自动暂停（熔断）→ 站内通知，文案注明次数与阈值。

    与 notify_schedule_failed 使用不同 kind（schedule_auto_paused），避免被
    同一窗口内的失败通知去重吞掉；暂停后任务不再触发，1 小时去重窗口足够。
    """
    user_id = schedule.owner_id
    if user_id is None:
        return
    # Run41-F：按流程订阅——未订阅该流程时跳过发送（站内 + 外部推送同路径）
    if not _user_subscribed(db, user_id, schedule.flow_id):
        return
    if _has_recent(
        db,
        user_id=user_id,
        kind=KIND_SCHEDULE_AUTO_PAUSED,
        schedule_id=schedule.id,
        hours=_FAIL_DEDUPE_HOURS,
    ):
        return
    flow = db.get(Flow, schedule.flow_id)
    flow_name = flow.name if flow else f"流程 #{schedule.flow_id}"
    create_notification(
        db,
        user_id=user_id,
        kind=KIND_SCHEDULE_AUTO_PAUSED,
        title=f"定时任务「{schedule.name}」已自动暂停",
        body=f"{flow_name}（{schedule.cron}）：连续失败 {failures} 次已达阈值 {threshold}，"
        "已自动暂停，请检查数据源或流程配置后手动启用。",
        flow_id=schedule.flow_id,
        schedule_id=schedule.id,
    )
    logger.warning(
        "notification created kind=schedule_auto_paused schedule_id=%s user_id=%s failures=%s threshold=%s",
        schedule.id,
        user_id,
        failures,
        threshold,
    )


def notify_webhook_auto_disabled(
    db: Session, webhook: FlowWebhook, failures: int, threshold: int
) -> None:
    """Run39-B：Webhook 连续失败达到阈值自动停用（熔断）→ 站内通知。

    文案注明连续失败次数、阈值与手动恢复方式（重新生成 Webhook）。
    与 notify_run_failed 使用不同 kind（webhook_auto_disabled），避免被
    同一窗口内的失败通知去重吞掉；停用后触发返回 404，1 小时去重窗口足够。
    owner 缺失（存量数据未回填/创建者已删）则跳过。
    """
    user_id = webhook.created_by
    if user_id is None:
        return
    # Run41-F：按流程订阅——未订阅该流程时跳过发送（站内 + 外部推送同路径）
    if not _user_subscribed(db, user_id, webhook.flow_id):
        return
    if _has_recent(
        db,
        user_id=user_id,
        kind=KIND_WEBHOOK_AUTO_DISABLED,
        flow_id=webhook.flow_id,
        hours=_FAIL_DEDUPE_HOURS,
    ):
        return
    flow = db.get(Flow, webhook.flow_id)
    flow_name = flow.name if flow else f"流程 #{webhook.flow_id}"
    create_notification(
        db,
        user_id=user_id,
        kind=KIND_WEBHOOK_AUTO_DISABLED,
        title=f"流程「{flow_name}」的 Webhook 已自动停用",
        body=f"{flow_name}：连续失败 {failures} 次已达阈值 {threshold}，已自动停用"
        "（触发链接不再生效）。请检查流程或上游调用方后，在流程编辑页重新生成 Webhook 恢复。",
        flow_id=webhook.flow_id,
    )
    logger.warning(
        "notification created kind=webhook_auto_disabled webhook_id=%s flow_id=%s user_id=%s failures=%s threshold=%s",
        webhook.id,
        webhook.flow_id,
        user_id,
        failures,
        threshold,
    )


def notify_run_failed(db: Session, flow: Flow, *, version: str = "", error: str = "") -> None:
    """开放端口调用失败（仅已发布流程，由调用方保证）：写站内通知，同流程 1 小时内去重。"""
    user_id = flow.owner_id
    if user_id is None or flow.archived:
        return
    # Run41-F：按流程订阅——未订阅该流程时跳过发送（站内 + 外部推送同路径）
    if not _user_subscribed(db, user_id, flow.id):
        return
    if _has_recent(
        db,
        user_id=user_id,
        kind=KIND_RUN_FAILED,
        flow_id=flow.id,
        hours=_FAIL_DEDUPE_HOURS,
    ):
        return
    prefix = f"版本 {version}：" if version else ""
    create_notification(
        db,
        user_id=user_id,
        kind=KIND_RUN_FAILED,
        title=f"流程「{flow.name}」开放端口运行失败",
        body=f"{prefix}{(error or '执行失败')[:200]}",
        flow_id=flow.id,
    )
    logger.info("notification created kind=run_failed flow_id=%s user_id=%s", flow.id, user_id)


def notify_testcase_failed(
    db: Session,
    flow: Flow,
    *,
    failed: int,
    total: int,
    failed_names: list[str],
) -> None:
    """Run46-E：测试用例回归失败 → 站内通知当前用户（一键回归 / 单用例共用入口）。

    - 触发时机由调用方保证：批量回归（run-all）有失败用例、或单用例运行失败
      （执行错误 / 与期望不符均算失败），全部跑完汇总后调用；
    - 文案：title=「流程 X 回归失败」（含流程名），body=「失败 N/总 M：用例名列表」，
      用例名最多列 5 个，超出追加「等 K 个」（K=剩余未列出数）；
    - 去重：同 (user, kind, title) 1 小时内只写一条——title 含流程名，天然按
      流程隔离；窗口内反复回归失败不刷屏（结果落库不受影响）；
    - 仅站内：不推外部告警渠道（kind 不在 _EXTERNAL_ALERT_KINDS；Q1 外部推送
      范围外，避免回归频繁触发告警风暴，后续如需纳入再扩白名单）；
    - Run41-F 流程订阅过滤：与其他流程维度失败通知同口径（未订阅该流程跳过）。
    """
    user_id = flow.owner_id
    if user_id is None or flow.archived:
        return
    # Run41-F：按流程订阅——未订阅该流程时跳过发送（站内 + 外部推送同路径）
    if not _user_subscribed(db, user_id, flow.id):
        return
    title = f"流程「{flow.name}」回归失败"
    if _has_recent(
        db,
        user_id=user_id,
        kind=KIND_TESTCASE_FAILED,
        title=title,
        hours=_FAIL_DEDUPE_HOURS,
    ):
        return
    listed = "、".join(failed_names[:5])
    if len(failed_names) > 5:
        listed += f" 等 {len(failed_names) - 5} 个"
    create_notification(
        db,
        user_id=user_id,
        kind=KIND_TESTCASE_FAILED,
        title=title,
        body=f"失败 {failed}/{total}：{listed}",
        flow_id=flow.id,
        # Run46-E：仅站内通知（kind 亦不在 _EXTERNAL_ALERT_KINDS，双保险）
        push_external=False,
    )
    logger.info(
        "notification created kind=testcase_failed flow_id=%s user_id=%s failed=%s/%s",
        flow.id, user_id, failed, total,
    )


def scan_key_warnings(db: Session) -> list[dict]:
    """扫描 API Key 写预警通知（状态类：同类通知 7 天内去重）。

    - 启用中且 7 天内过期 → key_expiring「即将过期」
    - 启用中且已过期 → 自动置 enabled=false + 审计（action=disable, reason=expired_auto_disable）
      + key_expiring「已过期自动禁用」（开放调用将直接失败，续期需重新启用）
    - 近 24h 开放调用量 ≥ 日限流容量 80% → key_expiring「用量接近上限」

    用量口径：flow_runs 中 source=open 且 api_key_id 匹配的近 24h 成功+失败调用数
    （限流拒绝也有记录，一并计入）。返回本次新写入的通知摘要（测试用）。
    """
    created: list[dict] = []
    now = _now_utc()
    keys = (
        db.query(ApiKey)
        .filter(ApiKey.enabled.is_(True))
        .all()
    )
    for k in keys:
        if k.owner_id is None:
            continue  # 存量 Key（未回填归属）：不打扰任何用户
        prefix = k.key_prefix or ""
        if k.expires_at is not None:
            exp = k.expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=UTC)
            if exp < now:
                # Run47-B：过期即治理——自动禁用 + 审计 + 通知（一次性：禁用后不再
                # 进本查询，二次扫描天然跳过，无重复审计/通知）。
                k.enabled = False
                write_audit(
                    db, None, "disable", "api_key", k.id,
                    {"name": k.name, "reason": "expired_auto_disable"},
                )
                logger.warning(
                    "api key auto-disabled id=%s name=%s (expired, reason=expired_auto_disable)",
                    k.id, k.name,
                )
                title = f"API Key「{k.name}」已过期自动禁用（{prefix}…）"
                body = "该 Key 已过期，系统已自动停用，开放端口调用将直接失败。如需继续使用，请重新生成 Key 或延长有效期后重新启用。"
                if not _has_recent(
                    db, user_id=k.owner_id, kind=KIND_KEY_EXPIRING, title=title, hours=_KEY_DEDUPE_DAYS * 24
                ):
                    create_notification(
                        db, user_id=k.owner_id, kind=KIND_KEY_EXPIRING, title=title, body=body
                    )
                    created.append({"key_id": k.id, "reason": "expired"})
            elif exp <= now + timedelta(days=_EXPIRY_WINDOW_DAYS):
                days = max(1, (exp - now).days + (1 if (exp - now).seconds > 0 else 0))
                title = f"API Key「{k.name}」即将过期（{prefix}…）"
                body = f"剩余 {days} 天（{exp.isoformat()}），请及时续期或重新生成 Key。"
                if not _has_recent(
                    db, user_id=k.owner_id, kind=KIND_KEY_EXPIRING, title=title, hours=_KEY_DEDUPE_DAYS * 24
                ):
                    create_notification(
                        db, user_id=k.owner_id, kind=KIND_KEY_EXPIRING, title=title, body=body
                    )
                    created.append({"key_id": k.id, "reason": "expiring"})
        # 用量预警：近 24h 调用量 ≥ 80% × 每分钟限流 × 1440 分钟
        daily_capacity = k.rate_limit_per_minute * 1440
        if daily_capacity > 0:
            used = (
                db.query(FlowRun)
                .filter(
                    FlowRun.api_key_id == k.id,
                    FlowRun.source == "open",
                    FlowRun.created_at >= now - timedelta(hours=_USAGE_WINDOW_HOURS),
                )
                .count()
            )
            if used >= daily_capacity * _USAGE_RATIO:
                pct = round(used / daily_capacity * 100)
                title = f"API Key「{k.name}」调用量接近限流上限（{prefix}…）"
                body = f"近 24 小时调用 {used} 次，已达日容量 {daily_capacity} 的 {pct}%，请注意扩容或调整限流。"
                if not _has_recent(
                    db, user_id=k.owner_id, kind=KIND_KEY_EXPIRING, title=title, hours=_KEY_DEDUPE_DAYS * 24
                ):
                    create_notification(
                        db, user_id=k.owner_id, kind=KIND_KEY_EXPIRING, title=title, body=body
                    )
                    created.append({"key_id": k.id, "reason": "usage"})
    if created:
        logger.info("notification created kind=key_expiring count=%s", len(created))
    return created
