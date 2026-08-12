"""notify（B4 消息推送）节点执行器：逐条渲染消息模板并推送外部通道。

三类通道（URL 均为节点级配置，直存 config，不做凭据库）：
- wecom / dingtalk：官方群机器人 text 消息格式 {msgtype:"text", text:{content}}
- webhook：通用 Webhook，template 为自定义 JSON 模板（渲染后作为请求体）

容错约定（参考 notify.py push_external_alert 风格）：
- 空帧 / 未配置 URL / 未配置模板 → 跳过不推送，warning 说明原因；
- 渲染 / 推送失败（含非 2xx、超时、网络错误）逐条跳过，节点输出 warning
  汇总「成功 / 失败条数 + 首次错误」，绝不阻断主流程（httpx 5s 超时）；
- 输出 = 上游数据帧原样透传（不改变数据流形状），warning 仅附加提示。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Callable

import httpx

from ..dsl import DataFrame, NotifyConfig
from .common import render_text_template

logger = logging.getLogger(__name__)

# 单条推送超时：消息推送是尽力而为，5s 内发不出就放弃（与 notify.py Q1 同款）
_NOTIFY_TIMEOUT_SECONDS = 5.0

# 通道 key → 中文名（节点输出 warning / 前端展示共用语义）
CHANNEL_LABELS: dict[str, str] = {
    "wecom": "企业微信机器人",
    "dingtalk": "钉钉机器人",
    "webhook": "通用 Webhook",
}

# 默认发送实现：httpx.post 同步推送 + 非 2xx 抛错（raise_for_status 让调用方计数失败）。
# 测试可注入替代（记录器 / httpx.MockTransport client）。
_default_post: Callable[[str, dict], None] = lambda url, payload: httpx.post(
    url, json=payload, timeout=_NOTIFY_TIMEOUT_SECONDS
).raise_for_status()


def _build_payload(cfg: NotifyConfig, record: dict[str, Any]) -> dict:
    """单条记录 → 通道 payload。渲染失败（模板引用不存在的字段）抛 ValueError。"""
    try:
        rendered = render_text_template(cfg.template, {}, record)
    except KeyError as exc:
        raise ValueError(f"消息模板引用的字段不存在: {exc}") from exc
    if cfg.channel == "webhook":
        try:
            payload = json.loads(rendered)
        except json.JSONDecodeError as exc:
            raise ValueError(f"通用 Webhook 模板渲染后不是合法 JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise ValueError("通用 Webhook 模板渲染后必须是 JSON 对象（如 {\"text\": \"{{字段}}\"}）")
        return payload
    # 企微 / 钉钉群机器人 text 消息官方格式（两者一致）
    return {"msgtype": "text", "text": {"content": rendered}}


def execute_notify(
    cfg: NotifyConfig,
    df: DataFrame,
    post: Callable[[str, dict], None] | None = None,
) -> DataFrame:
    """消息推送节点：按消息模板逐条渲染并推送，输出透传上游数据帧。

    - 空帧：跳过不推送（warning「上游数据帧为空，跳过消息推送」）；
    - max_messages：默认 20，超过只推前 N 条并 warning 注明（防大帧刷爆通道）；
    - 失败逐条跳过不抛异常：warning 汇总成功/失败条数与首次错误；
    - 返回上游帧深拷贝 + warning（不污染 frames 里的上游帧对象）。

    post 参数仅供测试注入（默认 httpx.post，5s 超时 + 非 2xx 视为失败）。
    """
    sender = post if post is not None else _default_post
    out = df.model_copy(deep=True) if df is not None else DataFrame.empty()
    if not out.records:
        out.warning = "上游数据帧为空，跳过消息推送"
        return out
    if not cfg.url.strip():
        out.warning = "未配置 Webhook URL，跳过消息推送"
        return out
    if not cfg.template.strip():
        out.warning = "未配置消息模板，跳过消息推送"
        return out

    records = out.records[: cfg.max_messages]
    truncated = len(out.records) > cfg.max_messages
    sent = 0
    failed = 0
    first_error = ""
    for rec in records:
        try:
            payload = _build_payload(cfg, rec)
            sender(cfg.url.strip(), payload)
            sent += 1
        except Exception as exc:  # noqa: BLE001 —— 推送失败不阻断主流程
            failed += 1
            if not first_error:
                first_error = str(exc)

    parts = [f"已推送 {sent} 条消息（通道：{CHANNEL_LABELS.get(cfg.channel, cfg.channel)}）"]
    if truncated:
        parts.append(f"上游共 {len(out.records)} 条，超过 max_messages={cfg.max_messages}，仅推送前 {cfg.max_messages} 条")
    if failed:
        parts.append(f"{failed} 条推送失败")
        if first_error:
            parts.append(f"首次错误: {first_error[:120]}")
    out.warning = "；".join(parts)
    return out
