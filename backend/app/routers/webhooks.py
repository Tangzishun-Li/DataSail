"""Webhook 触发运行（Run 13 + I3 投递保障 + L1 投递签名）。

- POST /api/flows/{flow_id}/webhook：生成/替换 webhook（每次生成使旧 URL 立即失效）
- GET  /api/flows/{flow_id}/webhook：当前状态（仅前缀，不含 token/密钥明文）
- GET  /api/flows/{flow_id}/webhook/deliveries：投递日志（最近 20 条，I3）
- GET  /api/flows/{flow_id}/webhook/stats：投递统计（Run49-E 健康度总览——成功率/
  总次数/平均耗时/最近 24h 小计/最近失败时间/连续失败计数熔断预警）
- POST /api/flows/{flow_id}/webhook/deliveries/{delivery_id}/retry：失败投递
  手动重试（Run36-B，仅 failed 可重试；复用原入参与版本仅重发，不重新触发
  流程管线；幂等认领 + 审计 + 原始失败记录保留可追溯）
- POST /api/flows/{flow_id}/webhook/deliveries/batch-retry：失败投递批量重试
  （Run56-A，ids 非空 ≤100 去重；逐条复用单条 retry 语义，不存在/越权/非
  failed/缺运行/已重试计入 skipped；返回 {retried, skipped}；全跳过 404；
  审计一行 action=webhook_delivery_batch_retry）
- DELETE /api/flows/{flow_id}/webhook：撤销
- POST /api/flows/{flow_id}/webhook/secret：轮换签名密钥（旧密钥立即失效）
- DELETE /api/flows/{flow_id}/webhook/secret：撤销签名密钥（恢复无签名投递）
- POST /api/webhook/{token}：公开触发（不鉴权，token 即密钥）——以请求体为参数
  运行流程「最新已发布版本」，运行记录 source=webhook。
  L4 触发限流：按 token（key=`webhook:{token_hash}`）限 60 次/分钟（config
  WEBHOOK_RATE_PER_MINUTE 可覆盖，默认与 API Key 一致），超限 429 +
  {detail, retry_after} 与 Retry-After 响应头；429 在触发执行前拦截——不产生
  运行记录、不写投递日志、不触发投递重试/站内通知。不同 token 限流互相独立。
  I3 投递保障：运行失败按 1s/5s/30s 指数退避重试（共 1+3 次尝试，同步串行），
  每次尝试落一条 webhook_deliveries 日志；全部失败后写站内通知（run_failed
  事件源，同流程 1 小时内去重），响应返回最后一次失败原因。
  Run39-B 熔断：一次触发全部尝试失败计 1 次连续失败（consecutive_failures），
  达 WEBHOOK_AUTO_DISABLE_THRESHOLD（10）自动 enabled=False + 审计
  （webhook_auto_disable）+ 站内通知（webhook_auto_disabled，注明次数/阈值
  与手动恢复方式）；任一次投递成功归零，重新生成 Webhook 即恢复。
  L1 投递签名：配置签名密钥后，成功投递的响应带
  X-DataSail-Signature: sha256=<hex> 与 X-DataSail-Timestamp（Unix 秒）两个头；
  签名输入 = str(timestamp) + "." + 响应体原始字节（UTF-8），HMAC-SHA256(key=secret)。
  消费方校验：|now - timestamp| ≤ 300s（防重放）后按同式重算比对（防篡改/来源伪造）。
  未配置密钥时行为与旧版完全一致（不带头，向后兼容）。
  Run48-D 可选自定义校验请求头：创建/更新时可配置 require_header（name + value
  成对），配置后触发请求必须携带该头且值匹配，否则 401——在限流/执行/投递之前
  拦截（不产生运行记录、不写投递日志、不触发重试/通知，与 429 拦截同层级）。
  头值 Fernet 加密存储（同 secret_enc 口径），明文仅配置时返回一次，GET 只回
  名称与掩码；清空 = 关闭校验（未配置行为与旧版完全一致）。
  Run50-A 出站自定义请求头：创建/更新时可配置 custom_headers（JSON dict，
  键值均为字符串），投递运行期间流程内 http_source 节点的出站请求合并携带
  （用户头覆盖节点同名配置头），供目标系统鉴权（Authorization/Bearer 等）；
  仅 Webhook 投递（触发/手动重试）生效，调试/调度/开放端口运行不携带。
"""
from __future__ import annotations

import asyncio
import csv
import hashlib
import hmac
import io
import json
import logging
import secrets
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy import func, update
from sqlalchemy.orm import Session

from ..config import settings
from ..audit import client_ip, write_audit
from ..db import get_db
from ..engine.sqlguard import SqlGuardError
from ..engine.validator import DslValidationError
from ..models import Flow, FlowRun, FlowVersion, FlowWebhook, User, WebhookDelivery, _now
from ..notify import notify_run_failed, notify_webhook_auto_disabled
from ..ratelimit import check_rate_limit
from ..run_snapshot import node_outputs_snapshot
from ..run_snapshot import output_preview as build_output_preview
from ..run_snapshot import request_params_snapshot
from ..runner import build_engine, build_flow_model, record_run, row_count, settle_run
from ..runlog import build_snapshot
from ..security import decrypt_secret, encrypt_secret
from .deps import check_trigger_body, get_current_user, get_owned_or_404
from .stats import _day_bucket

router = APIRouter(tags=["webhook"])

logger = logging.getLogger(__name__)

# I3：投递失败重试的指数退避（秒）。第 N 次尝试失败后等待 RETRY_BACKOFFS[N-1]
# 再试，共 1 + len(RETRY_BACKOFFS) 次尝试（默认 1s/5s/30s → 最多 4 次，
# 总退避 36s，单次调用总延迟 ~40s 内）。测试可 monkeypatch 缩短。
RETRY_BACKOFFS = (1, 5, 30)
# Run39-B：连续失败自动停用阈值（熔断）。一次触发内多次重试尝试只算 1 次
# 最终失败；计数 ≥ 本阈值 → enabled=False + 审计（webhook_auto_disable）+
# 站内通知（注明次数/阈值与手动恢复方式）。任一次投递成功 / 重新生成即归零。
WEBHOOK_AUTO_DISABLE_THRESHOLD = 10
# 投递日志 response_snippet 截断长度（与 notify 失败通知 body 截断一致）
_SNIPPET_MAX = 200
# Run37-C：投递请求体快照截断长度（payload 原样 JSON 序列化后截断；够对接方
# 定位「发的对不对」，又不至于让详情接口/列表库撑爆）
_BODY_MAX = 2000
# L4：限流窗口长度（秒），与 ratelimit.py 的 60s 窗口保持一致
_RATE_WINDOW_SECONDS = 60
# Run48-D：可选自定义校验请求头的限制。名称 ≤ 64（与列宽一致）；值明文 ≤ 256——
# Fernet 密文 ≈ 1.37× 明文 + 固定开销，256 明文在 VARCHAR(512) 列内有充足余量。
_HEADER_NAME_MAX = 64
_HEADER_VALUE_MAX = 256
# Run50-A：出站自定义请求头限制。条数上限防配置失控（每次投递逐请求合并）；
# 值上限 1024（Bearer/JWT 常见 200~600 字符，比入站校验头 256 更宽裕）。
_CUSTOM_HEADERS_MAX = 20
_CUSTOM_HEADER_VALUE_MAX = 1024


def _rate_retry_after() -> int:
    """429 的 retry_after：当前固定分钟窗口剩余秒数（1..60）。

    ratelimit.py 的 Redis 路径为固定分钟桶（now // 60），内存路径为滑动窗口；
    对两者该值都是「重置时间」的安全上界——客户端等到该时刻重试必不再因
    同一窗口内的旧计数被拒。
    """
    return max(1, _RATE_WINDOW_SECONDS - (int(time.time()) % _RATE_WINDOW_SECONDS))

# L1：签名算法说明（GET 状态接口展示给 DocsPage / 消费方）
SIGNATURE_ALGORITHM = (
    "HMAC-SHA256；响应头 X-DataSail-Signature: sha256=<hex> 与 X-DataSail-Timestamp"
    "（Unix 秒）；签名输入 = str(timestamp) + \".\" + 响应体原始字节（UTF-8）；"
    "消费方需在 |now - timestamp| ≤ 300s 窗口内验签（防重放）"
)
# 消费方验签时间戳窗口（秒）
SIGNATURE_TIMESTAMP_WINDOW = 300


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _sign_payload(secret: str, timestamp: int, body_raw: bytes) -> str:
    """按规范计算投递签名：HMAC-SHA256(key=secret, msg=str(ts) + "." + body 原文)。"""
    message = f"{timestamp}.".encode() + body_raw
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def _new_secret() -> str:
    """生成新签名密钥（urlsafe base64，~43 字符）。"""
    return secrets.token_urlsafe(32)


# Run48-D：校验头值掩码（展示用，绝不回显明文；头值可能含敏感字符）
_HEADER_VALUE_MASKED = "••••••"


def _header_name_valid(name: str) -> bool:
    """HTTP 请求头名合法性：非空、无空白/冒号/控制字符（冒号无法由客户端携带）。"""
    return (
        1 <= len(name) <= _HEADER_NAME_MAX
        and not any(c.isspace() or c == ":" or ord(c) < 0x20 for c in name)
    )


def _parse_require_header(
    payload: dict,
    *,
    inherit_name: str | None = None,
    inherit_value_enc: str | None = None,
) -> tuple[str | None, str | None]:
    """解析创建/更新请求中的可选校验头配置，返回 (name, value_enc)（None = 未配置）。

    契约（与前端「值留空 = 不修改」配合）：
    - payload 不含 require_header_name 键 → 沿用 inherit（create 重新生成时继承
      旧配置，避免「重新生成」静默关闭校验造成安全降级）；
    - name 显式 null / 空串 → 清除（关闭校验）；
    - name 与 value 均非空 → 配置（value 加密存储，明文不落库）；
    - 只填 name 无 value：若已有配置 → 仅改名称、沿用原值（PATCH 改名场景）；
      否则 422（无原值可沿用）；
    - 只填 value 无 name → 422（缺名称无法构成校验头）。
    """
    payload = payload or {}
    has_name = "require_header_name" in payload
    has_value = "require_header_value" in payload
    name_raw = payload.get("require_header_name")
    value_raw = payload.get("require_header_value")
    if not has_name and not has_value:
        return inherit_name, inherit_value_enc
    # 显式清除：name 为 null / 空串（value 一并忽略）
    if has_name and (name_raw is None or str(name_raw).strip() == ""):
        return None, None
    # 只填 value 无 name → 422（缺名称无法构成校验头）
    if not has_name:
        raise HTTPException(status_code=422, detail="校验头需 name 与 value 成对提供")
    name = str(name_raw).strip()
    if not _header_name_valid(name):
        raise HTTPException(
            status_code=422,
            detail=f"校验头名称不合法：需 1~{_HEADER_NAME_MAX} 个字符，且不含空白/冒号/控制字符",
        )
    if not has_value or value_raw is None or str(value_raw) == "":
        # 只填 name 无 value：已有配置 → 改名沿用原值；否则 422
        if inherit_name is not None and inherit_value_enc is not None:
            return name, inherit_value_enc
        raise HTTPException(status_code=422, detail="校验头需 name 与 value 成对提供")
    value = str(value_raw)
    if len(value) > _HEADER_VALUE_MAX:
        raise HTTPException(
            status_code=422, detail=f"校验头值过长：最多 {_HEADER_VALUE_MAX} 字符"
        )
    return name, encrypt_secret(value)


def _parse_custom_headers(
    payload: dict, *, inherit: dict | None = None
) -> dict[str, str]:
    """解析创建/更新请求中的出站自定义请求头（Run50-A），返回 dict（可为空）。

    契约（与 require_header 同构）：
    - payload 不含 custom_headers 键 → 沿用 inherit（create 重新生成时不静默
      丢弃已配置的投递头）；
    - 显式 null / 非 dict → 清除（{}）；
    - dict → 逐项校验：键名须合法 HTTP 头名（复用 _header_name_valid，含
      禁空白/冒号/控制字符），值须为字符串且禁止换行/控制字符（防头注入），
      条数 ≤ _CUSTOM_HEADERS_MAX、值长 ≤ _CUSTOM_HEADER_VALUE_MAX；键值对
      以 dict 构造时的后者覆盖前者（同名键保留最后值）。
    """
    payload = payload or {}
    if "custom_headers" not in payload:
        return dict(inherit) if inherit else {}
    raw = payload.get("custom_headers")
    if raw is None or not isinstance(raw, dict):
        return {}
    if len(raw) > _CUSTOM_HEADERS_MAX:
        raise HTTPException(
            status_code=422,
            detail=f"自定义请求头过多：最多 {_CUSTOM_HEADERS_MAX} 条",
        )
    out: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not _header_name_valid(key):
            raise HTTPException(
                status_code=422,
                detail=(
                    f"自定义请求头名称不合法：需 1~{_HEADER_NAME_MAX} 个字符，"
                    "且不含空白/冒号/控制字符"
                ),
            )
        if not isinstance(value, str):
            raise HTTPException(status_code=422, detail=f"自定义请求头 {key} 的值须为字符串")
        if not value:
            raise HTTPException(status_code=422, detail=f"自定义请求头 {key} 的值不能为空")
        if any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
            raise HTTPException(
                status_code=422,
                detail=f"自定义请求头 {key} 的值含换行/控制字符，禁止（防头注入）",
            )
        if len(value) > _CUSTOM_HEADER_VALUE_MAX:
            raise HTTPException(
                status_code=422,
                detail=f"自定义请求头 {key} 的值过长：最多 {_CUSTOM_HEADER_VALUE_MAX} 字符",
            )
        out[key] = value
    return out


def _row(w: FlowWebhook, base_url: str = "") -> dict:
    return {
        "token_prefix": w.token_prefix,
        "enabled": w.enabled,
        # Run39-B：连续失败计数（前端「已停用」tooltip 展示熔断原因）
        "consecutive_failures": w.consecutive_failures or 0,
        "url": f"{base_url}/api/webhook/{w.token_prefix}…",
        "created_at": w.created_at.isoformat() if w.created_at else None,
        # L1：签名密钥状态（仅前缀/算法说明，绝不含明文）
        "secret_configured": w.secret_enc is not None,
        "secret_prefix": w.secret_prefix,
        "secret_created_at": w.secret_created_at.isoformat() if w.secret_created_at else None,
        "signature_algorithm": SIGNATURE_ALGORITHM if w.secret_enc else None,
        # Run48-D：校验请求头状态（名称明文回显供调用方配置；值仅掩码，绝不明文）
        "require_header_configured": w.require_header_name is not None,
        "require_header_name": w.require_header_name,
        "require_header_value_masked": _HEADER_VALUE_MASKED if w.require_header_value_enc else None,
        # Run50-A：出站自定义请求头（键值原样回显供前端编辑；值可能含凭据，
        # 仅拥有者可读——归属隔离由 get_owned_or_404 保证，不入审计/日志）
        "custom_headers": w.custom_headers or {},
    }


# ---------- 管理（归属隔离） ----------

@router.post("/api/flows/{flow_id}/webhook")
def create_webhook(
    flow_id: int,
    request: Request,
    payload: dict | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """生成 webhook（已有则替换，旧 URL 立即失效）。

    L1：默认同时生成签名密钥（请求体 {"with_secret": false} 可关闭，恢复
    旧版无签名行为）；密钥明文仅本次返回，库中 Fernet 加密存储。
    Run48-D：可选自定义校验请求头（请求体 require_header_name + 成对的
    require_header_value，值明文仅本次返回，库中 Fernet 加密存储）；未提供时
    沿用被替换 webhook 的既有配置（重新生成不静默关闭校验）。
    Run50-A：可选出站自定义请求头（请求体 custom_headers：JSON dict，键值
    均为字符串）；未提供时沿用被替换 webhook 的既有配置（重新生成不静默
    丢弃投递头），显式 null/{} 清除。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if not flow.current_version:
        raise HTTPException(status_code=400, detail="请先发布流程，再生成 Webhook 触发链接")
    # 替换语义：原 webhook 存在即为隐式撤销旧 token（旧 URL 立即失效）
    replaced = flow.webhook is not None
    old_name = flow.webhook.require_header_name if flow.webhook else None
    old_value_enc = flow.webhook.require_header_value_enc if flow.webhook else None
    old_headers = flow.webhook.custom_headers if flow.webhook else None
    token = secrets.token_urlsafe(24)
    prefix = token[:8]
    with_secret = bool((payload or {}).get("with_secret", True))
    secret = _new_secret() if with_secret else None
    # Run48-D：解析校验头配置（未指定 → 继承旧配置）
    hdr_name, hdr_value_enc = _parse_require_header(
        payload or {}, inherit_name=old_name, inherit_value_enc=old_value_enc
    )
    # Run50-A：解析出站自定义请求头（未指定 → 继承旧配置）
    custom_headers = _parse_custom_headers(payload or {}, inherit=old_headers)
    if flow.webhook:
        db.delete(flow.webhook)
        db.flush()
    db.add(FlowWebhook(
        flow_id=flow.id,
        token_hash=_hash_token(token),
        token_prefix=prefix,
        enabled=True,
        created_by=user.id,
        secret_enc=encrypt_secret(secret) if secret else None,
        secret_prefix=secret[:6] if secret else None,
        secret_created_at=_now() if secret else None,
        require_header_name=hdr_name,
        require_header_value_enc=hdr_value_enc,
        custom_headers=custom_headers,
    ))
    # T1：token 即密钥（公开端不鉴权），生成/替换必须留痕——replaced 标记
    # 是否隐式撤销旧 token；token 明文绝不落审计（与 apikeys 约定一致）。
    # Run50-A：custom_headers 变更仅记头名列表（值可能含凭据，绝不落审计）。
    write_audit(
        db, user, "create", "webhook", flow.id,
        {
            "flow_id": flow.id, "flow_name": flow.name, "replaced": replaced,
            "custom_headers": sorted(custom_headers.keys()),
        },
        ip=client_ip(request),
    )
    db.commit()
    resp: dict[str, Any] = {"token": token, "url": f"/api/webhook/{token}"}
    if secret:
        resp["secret"] = secret
        resp["secret_prefix"] = secret[:6]
    resp["require_header_configured"] = hdr_name is not None
    if hdr_name is not None:
        resp["require_header_name"] = hdr_name
    resp["custom_headers"] = custom_headers
    return resp


@router.patch("/api/flows/{flow_id}/webhook")
def update_webhook_require_header(
    flow_id: int,
    payload: dict | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run48-D：更新 Webhook 的可选自定义校验请求头（不重新生成 token/密钥）。

    - {"require_header_name": name, "require_header_value": value} → 配置/替换
      （值明文仅本次返回，库中 Fernet 加密存储；只填 name 无 value 时若已有
      配置则改名沿用原值，否则 422）
    - {"require_header_name": null}（或空串）→ 清除校验头，关闭校验
    - 空请求体 → 幂等 no-op，返回当前状态
    Run50-A：同时支持出站自定义请求头——{"custom_headers": {...}} 整体替换
    （显式 null/{} 清除），未带该键不改动；两者互相独立可同次提交。
    返回与 GET 状态同构的完整行（值仅掩码；custom_headers 原样回显）。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if flow.webhook is None:
        raise HTTPException(status_code=404, detail="尚未生成 Webhook")
    w = flow.webhook
    hdr_name, hdr_value_enc = _parse_require_header(
        payload or {},
        inherit_name=w.require_header_name,
        inherit_value_enc=w.require_header_value_enc,
    )
    custom_headers = _parse_custom_headers(payload or {}, inherit=w.custom_headers)
    w.require_header_name = hdr_name
    w.require_header_value_enc = hdr_value_enc
    w.custom_headers = custom_headers
    write_audit(
        db, user, "update", "webhook", flow.id,
        {
            "flow_id": flow.id,
            "flow_name": flow.name,
            "require_header_configured": hdr_name is not None,
            # Run50-A：仅记头名列表（值可能含凭据，绝不落审计）
            "custom_headers": sorted(custom_headers.keys()),
        },
    )
    db.commit()
    return _row(w)


@router.post("/api/flows/{flow_id}/webhook/secret")
def rotate_webhook_secret(
    flow_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """轮换签名密钥：旧密钥立即失效，新密钥明文仅本次返回。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if flow.webhook is None:
        raise HTTPException(status_code=404, detail="尚未生成 Webhook")
    secret = _new_secret()
    flow.webhook.secret_enc = encrypt_secret(secret)
    flow.webhook.secret_prefix = secret[:6]
    flow.webhook.secret_created_at = _now()
    db.commit()
    return {"secret": secret, "secret_prefix": secret[:6]}


@router.delete("/api/flows/{flow_id}/webhook/secret", status_code=204)
def revoke_webhook_secret(
    flow_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """撤销签名密钥：投递恢复为无签名（向后兼容）；幂等。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if flow.webhook is not None and flow.webhook.secret_enc is not None:
        flow.webhook.secret_enc = None
        flow.webhook.secret_prefix = None
        flow.webhook.secret_created_at = None
        db.commit()


@router.get("/api/flows/{flow_id}/webhook")
def get_webhook(
    flow_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if not flow.webhook:
        raise HTTPException(status_code=404, detail="尚未生成 Webhook")
    return _row(flow.webhook)


@router.delete("/api/flows/{flow_id}/webhook", status_code=204)
def revoke_webhook(
    flow_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if flow.webhook:
        db.delete(flow.webhook)
        db.flush()
        # T1：撤销即密钥失效，必须留痕；无 webhook 时保持 204 幂等且
        # 不落审计（状态未变，避免噪音——审计只记录真实的状态变更）
        write_audit(
            db, user, "revoke", "webhook", flow.id,
            {"flow_name": flow.name},
            ip=client_ip(request),
        )
        db.commit()


# ---------- 公开触发（I3：失败重试 + 投递日志） ----------

@dataclass
class _Attempt:
    """一次投递尝试的结果。status_code < 400 视为成功。"""

    status_code: int
    detail: str  # 失败原因（成功时为空字符串）
    latency_ms: int
    output: Any = None  # 成功时的流程输出
    node_durations: dict | None = None
    cancelled: bool = False  # L2：执行中被用户取消（不重试、不通知）
    # M4：本次尝试的节点级输出摘要（引擎跑过就有；供失败定位「哪个节点挂了」）
    node_outputs: dict | None = None
    # Run32-B：本次尝试的参数渲染后最终 SQL 回显（敏感，仅 owner/管理员可见）
    node_sqls: dict | None = None


def _attempt_delivery(
    db: Session,
    flow: Flow,
    version_row: FlowVersion,
    params: dict,
    run_id: int,
    delivery_headers: dict[str, str] | None = None,
) -> _Attempt:
    """执行一次投递尝试（同步串行）：构建模型 + 运行引擎。

    非 2xx / 引擎异常（网络异常、超时等）均视为投递失败，返回对应状态码：
    - 200：运行成功
    - 400：流程运行报错（result.error，引擎内部已捕获网络/超时类异常）
    - 422：DSL 校验失败（DslValidationError / SqlGuardError，与保存口径一致）
    - 500：其余意外异常
    - 499：运行被用户取消（cancelled=True，调用方停止重试）

    Run50-A：delivery_headers 非空时注入引擎——本次投递运行期间流程内
    http_source 节点的出站请求合并携带（用户头覆盖节点同名配置头）。
    """
    try:
        f = build_flow_model(flow.id, flow.name, version_row.dsl)
        # L2：协作式取消——引擎检查点查询该 run_id 的取消请求
        from ..runner import build_cancel_check

        engine = build_engine(
            db,
            cancel_check=build_cancel_check(run_id),
            delivery_headers=delivery_headers,
        )
        result = engine.run(f, params)
        latency = max(0, result.duration_ms or 0)
        if result.cancelled:
            return _Attempt(status_code=499, detail=result.error or "运行已取消", latency_ms=latency, cancelled=True)
        if result.error:
            # 引擎内失败（含失败节点的 status/error 摘要），同样带节点输出供定位
            return _Attempt(
                status_code=400,
                detail=result.error,
                latency_ms=latency,
                node_outputs=node_outputs_snapshot(result),
                node_sqls=getattr(result, "node_sqls", None) or None,
            )
        return _Attempt(
            status_code=200,
            detail="",
            latency_ms=latency,
            output=result.output,
            node_durations=result.node_durations,
            node_outputs=node_outputs_snapshot(result),
            node_sqls=getattr(result, "node_sqls", None) or None,
        )
    except (DslValidationError, SqlGuardError) as exc:
        return _Attempt(status_code=422, detail=f"DSL 校验失败: {exc}", latency_ms=0)
    except Exception as exc:  # noqa: BLE001
        # 网络异常 / 超时等引擎外异常：视为投递失败，可重试
        return _Attempt(status_code=500, detail=f"投递失败: {exc}", latency_ms=0)


def _settle_delivery(db: Session, run: FlowRun, attempt: _Attempt) -> tuple[_Attempt, dict | None]:
    """投递日志独立提交后再与取消端点认领终态，避免误发失败通知或计入熔断。"""
    failed = attempt.status_code >= 400
    snapshot = build_snapshot(attempt.output) if not failed else None
    if settle_run(db, run, error=failed, cancelled=attempt.cancelled) and not attempt.cancelled:
        return _Attempt(499, "运行已取消", attempt.latency_ms, cancelled=True), None
    return attempt, snapshot


def _log_delivery(
    db: Session,
    webhook_id: int,
    *,
    run_id: int | None,
    status: str,
    attempts: int,
    latency_ms: int,
    response_status: int,
    response_snippet: str,
    request_body: str | None = None,
    ip: str | None = None,
) -> None:
    """落一条投递日志并提交（每次尝试独立提交，中途崩溃也不丢已尝试记录）。

    Run36-B：run_id 关联该次投递所属运行（手动重试时据此复用原入参/版本）。
    Run37-C：request_body 为投递时快照的请求体（payload 原样 JSON 序列化，
    截断 ~2000 字符；成功与失败都落——失败场景更要看「发的对不对」）；ip 为
    调用方地址，仅详情端点回显。两者为 NULL 表示老记录/无快照，向后兼容。
    返回新记录 id（手动重试响应回显用；触发端点忽略返回值）。
    """
    row = WebhookDelivery(
        webhook_id=webhook_id,
        run_id=run_id,
        status=status,
        attempts=attempts,
        latency_ms=latency_ms,
        response_status=response_status,
        response_snippet=(response_snippet or "")[:_SNIPPET_MAX],
        request_body=(request_body or "")[:_BODY_MAX] if request_body else None,
        ip=ip or None,
    )
    db.add(row)
    db.flush()
    db.commit()
    return row.id


def _count_failure_and_maybe_disable(db: Session, w: FlowWebhook) -> None:
    """Run39-B：连续失败计数 + 达到阈值自动停用（熔断），对标调度 Run30-F。

    每次「最终失败」（一次触发内全部投递尝试失败 / 手动重试失败）计数 +1——
    单次触发内的多次重试尝试只算 1 次最终失败（计数点在重试循环之外）。
    计数 ≥ WEBHOOK_AUTO_DISABLE_THRESHOLD → 自动 enabled=False + 站内通知
    （文案注明次数与阈值 + 手动恢复方式）+ 审计（system 行为，action=
    webhook_auto_disable，resource=webhook）+ 日志。与调用方同一事务，不
    自行 commit。任一次投递成功由调用方清零；重新生成（替换行）自然归零。
    """
    w.consecutive_failures = (w.consecutive_failures or 0) + 1
    if w.consecutive_failures < WEBHOOK_AUTO_DISABLE_THRESHOLD:
        return
    # 熔断：停用后触发 404（「不存在或已停用」语义复用），杜绝上游持续报错
    # 时每次触发都白跑重试 + 刷站内通知
    w.enabled = False
    notify_webhook_auto_disabled(db, w, w.consecutive_failures, WEBHOOK_AUTO_DISABLE_THRESHOLD)
    write_audit(
        db,
        None,
        action="webhook_auto_disable",
        resource_type="webhook",
        resource_id=w.id,
        detail={
            "username": "system",
            "reason": "auto_disable",
            "consecutive_failures": w.consecutive_failures,
            "threshold": WEBHOOK_AUTO_DISABLE_THRESHOLD,
            "flow_id": w.flow_id,
        },
    )
    logger.warning(
        "webhook auto-disabled webhook_id=%s flow_id=%s consecutive_failures=%s threshold=%s",
        w.id,
        w.flow_id,
        w.consecutive_failures,
        WEBHOOK_AUTO_DISABLE_THRESHOLD,
    )


@router.post("/api/webhook/{token}")
async def trigger_webhook(
    token: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """POST /api/webhook/{token}：以请求体为参数运行最新已发布版本。

    L4 触发限流：按 token（key=`webhook:{token_hash}`）限流，超限 429 +
    {detail, retry_after} + Retry-After 头。429 在触发执行前拦截：不产生运行
    记录、不写投递日志、不触发投递重试/站内通知；不同 token 互相独立。
    I3：运行失败按 1s/5s/30s 指数退避重试（最多 1+3 次尝试，同步请求内串行，
    总延迟 ~40s 内，不引入后台任务框架）；每次尝试落一条投递日志；全部失败后
    写站内通知（run_failed 事件源，同流程 1 小时内去重）并返回最后失败原因。
    Run39-B：全部失败计 1 次连续失败，达阈值自动停用熔断（见模块 docstring）。

    L1：配置签名密钥时，成功响应带 X-DataSail-Signature / X-DataSail-Timestamp
    两个头（签名输入 = str(timestamp) + "." + 响应体原始字节，HMAC-SHA256）；
    未配置密钥时行为与旧版完全一致。
    Run48-D：配置了自定义校验请求头时，触发请求缺少该头或值不匹配 → 401
    （在限流/执行/投递之前拦截，无运行记录/投递日志/重试/通知）。
    """
    w = db.query(FlowWebhook).filter(FlowWebhook.token_hash == _hash_token(token)).first()
    if w is None or not w.enabled:
        raise HTTPException(status_code=404, detail="Webhook 不存在或已停用")

    # Run48-D：可选自定义校验请求头——配置后要求调用方携带指定头且值匹配，
    # 缺失/不匹配一律 401。在限流/执行/投递之前拦截：不产生运行记录、不写
    # 投递日志、不触发投递重试/站内通知（与 429 拦截同层级）。头名可回显
    # 供调用方排查；头值仅做恒定时长比较（compare_digest），绝不落日志。
    if w.require_header_name:
        got = request.headers.get(w.require_header_name)
        expected = (
            decrypt_secret(w.require_header_value_enc) if w.require_header_value_enc else None
        )
        if got is None:
            logger.warning(
                "webhook trigger rejected missing header webhook_id=%s flow_id=%s header=%s",
                w.id,
                w.flow_id,
                w.require_header_name,
            )
            raise HTTPException(
                status_code=401,
                detail=f"缺少校验请求头 {w.require_header_name}（调用方需携带该头，值需与配置匹配）",
            )
        if expected is None or not hmac.compare_digest(got, expected):
            logger.warning(
                "webhook trigger rejected header mismatch webhook_id=%s flow_id=%s header=%s",
                w.id,
                w.flow_id,
                w.require_header_name,
            )
            raise HTTPException(status_code=401, detail=f"校验请求头 {w.require_header_name} 值不匹配")

    # L4：per-token 限流（token 已校验存在 → key 用其哈希，不泄露明文）。
    # 在一切执行/投递之前拦截：超限不产生运行记录、不写投递日志。
    allowed, _remaining = check_rate_limit(
        f"webhook:{w.token_hash}", settings.webhook_rate_per_minute
    )
    if not allowed:
        retry_after = _rate_retry_after()
        logger.warning(
            "webhook trigger rate_limited webhook_id=%s flow_id=%s",
            w.id,
            w.flow_id,
        )
        return JSONResponse(
            status_code=429,
            content={"detail": "请求过于频繁，触发限流", "retry_after": retry_after},
            headers={"Retry-After": str(retry_after)},
        )
    flow = db.get(Flow, w.flow_id)
    # H6：软删除流程的 webhook 按 404 处理（触发即失效，恢复后原样可用）
    if flow is None or flow.deleted_at is not None or not flow.current_version:
        raise HTTPException(status_code=404, detail="流程不存在或未发布")
    # N1：归档流程禁止 Webhook 触发（403 明确拒绝——归档是明确状态，不是不存在）
    if flow.archived:
        raise HTTPException(status_code=403, detail="流程已归档，无法触发运行")
    version_row = (
        db.query(FlowVersion)
        .filter(FlowVersion.flow_id == flow.id, FlowVersion.version == flow.current_version)
        .first()
    )
    if version_row is None:
        raise HTTPException(status_code=404, detail=f"版本 {flow.current_version} 不存在")

    # P3：公开触发端点请求体上限（DoS 防护）。先按 Content-Length 头快速拒绝
    # （body 未解析前），chunked 等无头场景在解析后用 len(body) 兜底再查一次。
    check_trigger_body(request)
    # 先取请求体原文（L1 签名按原文字节计算，JSON 重排会破坏一致性）
    raw_body = await request.body()
    # Run37-C：投递请求体快照——payload 原样文本（非 JSON/非对象也原样保留，
    # 对接方排查「发的对不对」以收到的字节为准）；空体则回退参数序列化
    body_text = raw_body.decode("utf-8", errors="replace") if raw_body else ""
    try:
        body = json.loads(raw_body) if raw_body else {}
        params = body if isinstance(body, dict) else {}
    except Exception:  # noqa: BLE001
        body = None
        params = {}
    # P3：chunked 等无 Content-Length 场景，用已解析 body 的序列化字节数兜底
    check_trigger_body(request, body)
    check_trigger_body(request, body)

    # U2：同流程并发互斥——占用中返回 429（与 L4 触发限流同语义：不产生运行记录、
    # 不写投递日志、不触发投递重试；调用方可按限流节奏稍后重试）。锁覆盖整个投递
    # 过程（含 I3 重试退避），保证同一流程同时只有一个 webhook 投递在执行。
    from ..runner import acquire_flow_run, release_flow_run

    if not acquire_flow_run(flow.id):
        logger.warning(
            "webhook trigger rejected flow busy webhook_id=%s flow_id=%s",
            w.id,
            flow.id,
        )
        return JSONResponse(status_code=429, content={"detail": "该流程正在运行中，请稍后再试"})
    try:
        # L2：先落 running 行（拿 run_id 供监控页取消），所有重试尝试共用这一条记录
        from .. import cancellation
        from ..runner import start_run

        run = start_run(
            db,
            flow_id=flow.id,
            version=flow.current_version,
            source="webhook",
            params_keys=list(params.keys()),
            params=params,
        )
        cancellation.register(run.id)
        try:
            attempt: _Attempt | None = None
            for n in range(1, len(RETRY_BACKOFFS) + 2):  # 1 次初始 + len(RETRY_BACKOFFS) 次重试
                attempt = _attempt_delivery(
                    db, flow, version_row, params, run.id,
                    delivery_headers=w.custom_headers or None,
                )
                ok = attempt.status_code < 400
                _log_delivery(
                    db,
                    w.id,
                    run_id=run.id,
                    status="success" if ok else "failed",
                    attempts=n,
                    latency_ms=attempt.latency_ms,
                    response_status=attempt.status_code,
                    response_snippet=attempt.detail if not ok else "",
                    # Run37-C：成功/失败都落请求体快照（失败场景更要看「发的对不对」）
                    request_body=body_text or json.dumps(params, ensure_ascii=False),
                    ip=client_ip(request),
                )
                if ok or attempt.cancelled:
                    # 成功 / 被用户取消：都不再重试（取消不是失败，重试只会浪费资源）
                    break
                logger.warning(
                    "webhook delivery failed flow_id=%s attempt=%s/%s status=%s error=%s",
                    flow.id,
                    n,
                    len(RETRY_BACKOFFS) + 1,
                    attempt.status_code,
                    attempt.detail[:_SNIPPET_MAX],
                )
                if n <= len(RETRY_BACKOFFS):
                    await asyncio.sleep(RETRY_BACKOFFS[n - 1])
        finally:
            cancellation.finish(run.id)
    finally:
        release_flow_run(flow.id)

    assert attempt is not None
    attempt, snapshot = _settle_delivery(db, run, attempt)
    if attempt.cancelled:
        # L2：被用户取消——落终态 cancelled，返回 200（外部调用方无需重试，运行已由运营中止）
        record_run(
            db,
            run=run,
            flow_id=flow.id,
            version=flow.current_version,
            source="webhook",
            status="cancelled",
            duration_ms=attempt.latency_ms,
            error=attempt.detail or "运行已取消",
            params_keys=list(params.keys()),
            params=params,
        )
        return {"cancelled": True, "run_id": run.id, "duration_ms": attempt.latency_ms}
    if attempt.status_code < 400:
        # Run39-B：任一次投递成功 → 连续失败计数归零（熔断解除前提）
        w.consecutive_failures = 0
        run = record_run(
            db,
            run=run,
            flow_id=flow.id,
            version=flow.current_version,
            source="webhook",
            status="ok",
            duration_ms=attempt.latency_ms,
            row_count=row_count(attempt.output),
            params_keys=list(params.keys()),
            params=params,
            output=attempt.output,
            result_snapshot=snapshot,
            node_outputs=attempt.node_outputs,
            node_sqls=attempt.node_sqls,
            node_durations=attempt.node_durations,
            # S2：Webhook 同样打详情快照（脱敏入参 / 输出预览）
            request_params_masked=request_params_snapshot(params),
            output_preview=build_output_preview(attempt.output),
        )
        # M2：响应带 run_id，前端「测试触发」可直达调用记录
        # N4：recorded 标记确认本次触发已落运行历史
        resp = {"run_id": run.id, "output": attempt.output, "duration_ms": attempt.latency_ms, "recorded": True}
        # L1：配置签名密钥 → 响应带签名头（签名输入 = str(ts) + "." + 响应体原文，
        # 与 Starlette JSONResponse 序列化参数保持一致，保证签的就是发出的字节）
        if w.secret_enc:
            timestamp = int(time.time())
            body_raw = json.dumps(
                resp, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode("utf-8")
            signature = _sign_payload(decrypt_secret(w.secret_enc), timestamp, body_raw)
            return JSONResponse(
                content=resp,
                headers={
                    "X-DataSail-Signature": f"sha256={signature}",
                    "X-DataSail-Timestamp": str(timestamp),
                },
            )
        return resp

    # 全部尝试失败：最后失败原因落运行历史 + 站内通知（run_failed，同流程 1h 去重）
    error = attempt.detail or "投递失败"
    run = record_run(
        db,
        run=run,
        flow_id=flow.id,
        version=flow.current_version,
        source="webhook",
        status="error",
        duration_ms=attempt.latency_ms,
        error=error,
        params_keys=list(params.keys()),
        params=params,
        # M4：失败运行也带节点级输出（最后一次尝试，含失败节点 status/error）
        node_outputs=attempt.node_outputs,
        # Run32-B：失败运行同样带节点最终 SQL 回显（敏感，仅 owner/管理员可见）
        node_sqls=attempt.node_sqls,
        # S2：失败也打入参快照（has_detail=true，运行详情抽屉可查看节点定位）
        request_params_masked=request_params_snapshot(params),
    )
    notify_run_failed(db, flow, version=flow.current_version, error=error)
    # Run39-B：一次触发的全部投递尝试失败 → 计 1 次连续失败；达阈值自动停用
    # （enabled=False + 审计 + 站内通知，与本次失败通知同事务提交）
    _count_failure_and_maybe_disable(db, w)
    db.commit()
    # N4：失败路径也回显 run_id（响应头，保持 {"detail": ...} 体形状不变）
    raise HTTPException(
        status_code=attempt.status_code,
        detail=error,
        headers={"X-DataSail-Run-Id": str(run.id)},
    )


# ---------- 投递日志（I3） ----------

def _delivery_row(d: WebhookDelivery, *, full: bool = False) -> dict:
    row = {
        "id": d.id,
        "webhook_id": d.webhook_id,
        "status": d.status,
        "attempts": d.attempts,
        "latency_ms": d.latency_ms,
        "response_status": d.response_status,
        "response_snippet": d.response_snippet,
        "created_at": d.created_at.isoformat() if d.created_at else None,
        # Run36-B：关联运行（手动重试复用原入参/版本）+ 重试标记（NULL = 未重试）
        "run_id": d.run_id,
        "retried_at": d.retried_at.isoformat() if d.retried_at else None,
    }
    if full:
        # Run37-C：仅详情端点回显请求体快照与调用方 IP——列表保持轻量，
        # 避免分页列表把大段请求体拖进每个条目
        row["request_body"] = d.request_body
        row["ip"] = d.ip
    return row


@router.get("/api/flows/{flow_id}/webhook/deliveries")
def list_webhook_deliveries(
    flow_id: int,
    status: str | None = Query(default=None, description="Run32-E 投递状态过滤：success / failed（与 offset/limit 叠加）"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """投递日志（I3）：新 → 旧分页（Run26-B，同 runs.py list_runs 风格），归属校验同 webhook 管理端点。
    Run32-E：status=success|failed 可选过滤，total 为过滤后条数。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if flow.webhook is None:
        raise HTTPException(status_code=404, detail="尚未生成 Webhook")
    q = db.query(WebhookDelivery).filter(WebhookDelivery.webhook_id == flow.webhook.id)
    if status:
        q = q.filter(WebhookDelivery.status == status)
    total = q.count()
    rows = q.order_by(WebhookDelivery.id.desc()).offset(offset).limit(limit).all()
    return {
        "items": [_delivery_row(d) for d in rows],
        "total": total,
        "offset": offset,
        "limit": limit,
    }


# ---------- 投递记录导出 CSV（Run55-C） ----------

# 导出 error 摘要的截断长度：与 notify 失败通知 body 截断（_SNIPPET_MAX）同口径，
# 截断后再把换行替换为空格——CSV 单元格内不留原始换行，防换行注入（下游按行
# 拆分的消费者不会因单元格内换行错位）。
_EXPORT_ERROR_MAX = 200
# 导出行数上限：默认 1 万行（投递治理归档场景足够；超出截断并置
# X-DataSail-Export-Truncated 头），显式 limit 可调至 10 万兜底防超大导出。
_EXPORT_LIMIT_DEFAULT = 10000
_EXPORT_LIMIT_MAX = 100000


@router.get("/api/flows/{flow_id}/webhook/deliveries/export")
def export_webhook_deliveries(
    flow_id: int,
    request: Request,
    fmt: str = Query(default="csv", alias="format", description="导出格式（当前仅支持 csv）"),
    limit: int = Query(
        default=_EXPORT_LIMIT_DEFAULT,
        ge=1,
        le=_EXPORT_LIMIT_MAX,
        description="导出行数上限，超出截断（响应头 X-DataSail-Export-Truncated=true）",
    ),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """投递记录全量导出（Run55-C，CSV）：归档/交接核对用——不再翻页截图。

    - 归属/存在性校验与列表一致（get_owned_or_404；越权/不存在统一 404；
      尚未生成 Webhook → 404）；未登录 401。
    - 不分页一次性导出全部投递（新 → 旧，同列表口径）；limit 兜底防超大
      导出（默认 1 万行，可显式调大至 10 万），超出截断并带
      X-DataSail-Export-Truncated=true 头；行数走 X-DataSail-Export-Rows 头。
    - 字段：id/status/attempts/created_at/duration_ms/status_code/error 摘要
      （error 截断 + 换行替换防注入；created_at 为 ISO 文本）。CSV 由
      csv.writer 按 RFC 4180 转义（逗号/引号/换行安全），utf-8-sig BOM 头
      （Excel 直接打开中文不乱码）；空投递返回 200 + 仅表头（与列表一致）。
    - 审计：action=export，resource=webhook_delivery_export，detail 含
      count（导出条数），不落 payload/请求体等敏感内容。
    """
    if fmt != "csv":
        raise HTTPException(status_code=422, detail="format 仅支持 csv")
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if flow.webhook is None:
        raise HTTPException(status_code=404, detail="尚未生成 Webhook")
    q = db.query(WebhookDelivery).filter(WebhookDelivery.webhook_id == flow.webhook.id)
    # 多取 1 行判定截断（同 audit.py export 口径），再按 limit 截断
    rows = q.order_by(WebhookDelivery.id.desc()).limit(limit + 1).all()
    truncated = len(rows) > limit
    rows = rows[:limit]

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "status", "attempts", "created_at", "duration_ms", "status_code", "error"])
    for d in rows:
        error = (d.response_snippet or "")[:_EXPORT_ERROR_MAX].replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
        w.writerow(
            [
                d.id,
                d.status,
                d.attempts,
                d.created_at.isoformat() if d.created_at else "",
                d.latency_ms,
                d.response_status if d.response_status is not None else "",
                error,
            ]
        )

    # 审计留痕：resource=webhook_delivery_export，detail 仅名称/ID/计数级别
    # （不落 payload/请求体/失败原因原文等敏感内容），与调用方同事务提交
    write_audit(
        db,
        user,
        "export",
        "webhook_delivery_export",
        flow.id,
        {
            "flow_id": flow.id,
            "flow_name": flow.name,
            "count": len(rows),
            "truncated": truncated,
        },
        ip=client_ip(request),
    )
    db.commit()

    headers = {
        "Content-Disposition": f'attachment; filename="webhook_deliveries_{flow.id}.csv"',
        "X-DataSail-Export-Rows": str(len(rows)),
    }
    if truncated:
        headers["X-DataSail-Export-Truncated"] = "true"
    return Response(
        content="\ufeff" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers=headers,
    )


# ---------- 投递统计（Run49-E） ----------

@router.get("/api/flows/{flow_id}/webhook/stats")
def webhook_delivery_stats(
    flow_id: int,
    days: int = Query(default=30, ge=1, le=30, description="Run58-C 按天趋势窗口（近 N 天，含今天；仅支持 7/30，其余 422）"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run49-E 投递统计（健康度总览）：成功率/总次数/平均耗时/最近 24h 小计/
    最近失败时间/连续失败计数——一次请求给出「这个 webhook 健不健康」。
    Run58-C 扩展：daily 按天趋势（近 days 天，上海自然日分桶补零，无投递日
    attempts=0 连续占位），回答「过去 7/30 天投递数量与成功率怎么变化」。
    原字段全保留，向后兼容。

    聚合口径（与投递日志列表一致：全部投递尝试，含重试产生的记录）：
    - total/success/failed：按 status 计；pending = 非 success/failed 行数
      （当前版本投递只落 success/failed，恒为 0，预留语义）；
    - success_rate：success/total（0..1，4 位小数），无投递为 0（同 flows.py/stats.py）；
    - avg_latency_ms：全部投递 latency_ms 均值取整，无投递为 0；
    - last_24h：created_at ≥ now-24h 窗口内的 total/success/failed；
    - last_failure_at：最近一条失败投递的 created_at（ISO），无失败为 null；
    - consecutive_failures：直接透传 FlowWebhook 熔断字段（Run39-B 口径，触发/重试
      时累计，成功归零，达阈值自动停用）；
    - daily：近 days 天（含今天）逐日 {date, attempts, success, failed,
      avg_latency_ms}，日期升序；按 Asia/Shanghai 自然日分桶（口径同 stats.py
      _day_bucket），从窗口首日到今天逐日补零保证连续（前端柱状图不跳日）；
      days 仅支持 7/30，其余 422。
    归属隔离与列表一致：get_owned_or_404；尚未生成 Webhook → 404。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if flow.webhook is None:
        raise HTTPException(status_code=404, detail="尚未生成 Webhook")
    # Run58-C：趋势窗口白名单 {7, 30}（镜像监控页 7/30 分段；其余值 422，
    # 不走 Query ge/le 兜底，避免 15 之类中间值悄悄放行）
    if days not in (7, 30):
        raise HTTPException(
            status_code=422,
            detail=f"days 仅支持 7/30（收到 {days}）",
        )
    w = flow.webhook
    base = db.query(WebhookDelivery).filter(WebhookDelivery.webhook_id == w.id)
    total = base.count()
    success = base.filter(WebhookDelivery.status == "success").count()
    failed = base.filter(WebhookDelivery.status == "failed").count()
    avg_latency = (
        db.query(func.avg(WebhookDelivery.latency_ms))
        .filter(WebhookDelivery.webhook_id == w.id)
        .scalar()
    )
    since_24h = _now() - timedelta(hours=24)
    q24 = base.filter(WebhookDelivery.created_at >= since_24h)
    total_24h = q24.count()
    success_24h = q24.filter(WebhookDelivery.status == "success").count()
    failed_24h = q24.filter(WebhookDelivery.status == "failed").count()
    last_failure_at = (
        db.query(func.max(WebhookDelivery.created_at))
        .filter(
            WebhookDelivery.webhook_id == w.id,
            WebhookDelivery.status == "failed",
        )
        .scalar()
    )
    # Run58-C：按天趋势聚合（上海自然日分桶，口径同 stats.py _day_bucket；
    # created_at 列存 naive UTC，取 UTC 口径宽松下限避免 tz 比较；分桶后
    # 窗口边界外的行丢弃——与 stats.py /overview 同法）
    now_utc = _now()
    today_sh = _day_bucket(now_utc)
    window_start = today_sh - timedelta(days=days - 1)
    start_naive = now_utc.replace(tzinfo=None) - timedelta(days=days)
    per_day: dict[date, list[WebhookDelivery]] = defaultdict(list)
    for row in (
        db.query(WebhookDelivery)
        .filter(WebhookDelivery.webhook_id == w.id, WebhookDelivery.created_at >= start_naive)
        .all()
    ):
        d = _day_bucket(row.created_at)
        if d < window_start or d > today_sh:
            continue  # 窗口边界外的（含未来脏数据）不计入
        per_day[d].append(row)
    daily = []
    for offset in range(days):
        d = today_sh - timedelta(days=offset)
        rows = per_day.get(d, [])
        ok = sum(1 for r in rows if r.status == "success")
        fl = sum(1 for r in rows if r.status == "failed")
        lats = [r.latency_ms for r in rows if r.latency_ms is not None]
        daily.append(
            {
                "date": d.isoformat(),
                "attempts": len(rows),
                "success": ok,
                "failed": fl,
                "avg_latency_ms": round(sum(lats) / len(lats)) if lats else 0,
            }
        )
    daily.reverse()  # 升序：窗口首日 → 今天
    return {
        "total": total,
        "success": success,
        "failed": failed,
        "pending": total - success - failed,
        "success_rate": round(success / total, 4) if total else 0,
        "avg_latency_ms": round(avg_latency) if avg_latency is not None else 0,
        "last_24h": {"total": total_24h, "success": success_24h, "failed": failed_24h},
        "last_failure_at": last_failure_at.isoformat() if last_failure_at else None,
        "consecutive_failures": w.consecutive_failures or 0,
        # Run58-C：按天趋势（向后兼容：原字段全保留，新增 days/daily）
        "days": days,
        "daily": daily,
    }


# ---------- 批量重试（Run56-A） ----------


class BatchWebhookRetryBody(BaseModel):
    """Run56-A 批量重试请求体：ids 为投递 id 数组（非空 ≤100），同请求重复 id 只处理一次。"""

    ids: list[int]


@router.post("/api/flows/{flow_id}/webhook/deliveries/batch-retry")
def batch_retry_webhook_deliveries(
    flow_id: int,
    body: BatchWebhookRetryBody,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """批量重试失败投递（Run56-A）：目标 URL 宕机恢复后积压的一批失败投递一键重发。

    - ids 为投递 id（与单条 retry 同一标识），非空 ≤100（空/超限 422）；同一请求
      重复 id 只处理一次（同 Run54-E batch-revoke 去重语义）；
    - 逐条复用单条 retry 语义（执行核心 _retry_delivery_exec）：投递不存在/跨流程
      → skipped(not_found)、非 failed → skipped(not_failed)、缺原运行/原版本/
      流程运行中/已重试 → skipped(no_run / no_version / flow_busy /
      already_retried)——批量场景不整体失败（否则一条坏 id 毁掉整批）；每条
      真正执行一次投递重发（成功或再次失败都计 retried，结果另落一条投递记录）；
    - 至少重试 1 条 → 200 {retried, skipped:[{delivery_id, reason}]}；全部跳过 →
      404 带 detail（审计仍落一行 count=0 留痕，同 batch-revoke 全跳过语义）；
    - 流程级闸门与单条一致：未生成 Webhook / 软删除 → 404，归档 → 403；
    - 审计一行 action=webhook_delivery_batch_retry / resource=webhook_delivery，
      detail 记 count/skipped/delivery_ids（仅 ID 级信息，不落 token/请求体/
      入参等敏感内容）。
    """
    if not body.ids:
        raise HTTPException(status_code=422, detail="ids 不能为空")
    if len(body.ids) > 100:
        raise HTTPException(status_code=422, detail="一次最多重试 100 条投递")
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if flow.webhook is None:
        raise HTTPException(status_code=404, detail="尚未生成 Webhook")
    # H6：软删除流程按 404（与触发端点口径一致）
    if flow.deleted_at is not None:
        raise HTTPException(status_code=404, detail="流程不存在")
    # N1：归档流程禁止重试（与触发端点 403 口径一致——归档是明确状态）
    if flow.archived:
        raise HTTPException(status_code=403, detail="流程已归档，无法重试投递")

    seen: set[int] = set()
    retried: list[int] = []
    skipped: list[dict[str, Any]] = []
    for delivery_id in body.ids:
        if delivery_id in seen:  # 同一请求内重复 id 只处理一次
            continue
        seen.add(delivery_id)
        delivery = db.get(WebhookDelivery, delivery_id)
        # 跨流程投递 id 一律视为不存在（不泄露其它流程投递的存在性）
        if delivery is None or delivery.webhook_id != flow.webhook.id:
            skipped.append({"delivery_id": delivery_id, "reason": "not_found"})
            continue
        if delivery.status != "failed":
            skipped.append({"delivery_id": delivery_id, "reason": "not_failed"})
            continue
        try:
            _retry_delivery_exec(db, flow, delivery, request)
            retried.append(delivery_id)
        except _DeliveryRetrySkip as e:
            skipped.append({"delivery_id": delivery_id, "reason": e.reason})

    # T1：用户主动操作必须留痕——一行聚合（全跳过也落 count=0），
    # 不落 token/请求体/入参等敏感内容
    write_audit(
        db,
        user,
        "webhook_delivery_batch_retry",
        "webhook_delivery",
        flow.id,
        {
            "flow_id": flow.id,
            "flow_name": flow.name,
            "count": len(retried),
            "skipped": len(skipped),
            "delivery_ids": retried,
        },
        ip=client_ip(request),
    )
    db.commit()
    if not retried:
        raise HTTPException(
            status_code=404,
            detail="没有可重试的投递（所选投递均不存在、非失败状态或已重试）",
        )
    return {"retried": len(retried), "skipped": skipped}


# ---------- 投递详情（Run37-C） ----------

@router.get("/api/flows/{flow_id}/webhook/deliveries/{delivery_id}")
def get_webhook_delivery(
    flow_id: int,
    delivery_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """投递详情（Run37-C）：单条完整记录——请求体快照（request_body，截断
    ~2000 字符）、失败原因片段、响应状态码、调用方 IP、投递时间。

    归属校验与列表一致；跨流程投递 id 一律 404（不泄露其它流程投递的存在性）。
    列表端点保持轻量不含 request_body/ip，本端点供前端详情弹窗按需拉取。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if flow.webhook is None:
        raise HTTPException(status_code=404, detail="尚未生成 Webhook")
    delivery = db.get(WebhookDelivery, delivery_id)
    if delivery is None or delivery.webhook_id != flow.webhook.id:
        raise HTTPException(status_code=404, detail="投递记录不存在")
    return _delivery_row(delivery, full=True)


# ---------- 手动重试（Run36-B） ----------


class _DeliveryRetrySkip(Exception):
    """单条投递重试不可执行的内部信号（Run56-A：批量场景需区分「跳过」与整体失败）。

    单条端点捕获后转 HTTPException（状态码/文案与原 409 完全一致）；
    批量端点捕获后计入 skipped（reason 为机器可读原因）。
    """

    def __init__(self, status_code: int, detail: str, reason: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.reason = reason


def _retry_delivery_exec(
    db: Session,
    flow: Flow,
    delivery: WebhookDelivery,
    request: Request,
) -> tuple[Any, int, bool, _Attempt]:
    """执行一次失败投递的手动重试（Run36-B 核心，单条/批量共用）。

    重试 = 复用原运行（run_id）的入参与版本重新执行该次投递（仅重发 webhook
    POST：不重新触发流程管线——不鉴权触发限流、不走 1s/5s/30s 自动退避、不写
    站内通知）；结果另落一条新投递记录（attempts = 原序号 + 1），原失败记录
    保留并标记 retried_at 可追溯。

    前置校验失败抛 _DeliveryRetrySkip（原运行缺失 / 原版本缺失 / 流程运行中 /
    幂等认领失败），由调用方决定转 409（单条）或计入 skipped（批量）；成功返回
    (new_run, new_delivery_id, ok, attempt)。审计由调用方按场景落（单条
    action=retry；批量 action=webhook_delivery_batch_retry 一行）。
    """
    # 原运行：重试复用其入参与版本（原样重发「该次投递」；存量库老记录
    # run_id 为 NULL，无载荷可复用 → 明确拒绝）
    run = db.get(FlowRun, delivery.run_id) if delivery.run_id else None
    if run is None:
        raise _DeliveryRetrySkip(
            409, "该投递缺少关联运行记录，无法重试（旧记录需重新触发）", "no_run"
        )
    params = run.params or {}
    version_row = (
        db.query(FlowVersion)
        .filter(FlowVersion.flow_id == flow.id, FlowVersion.version == run.version)
        .first()
    )
    if version_row is None:
        raise _DeliveryRetrySkip(409, f"原运行版本 {run.version} 已不存在，无法重试", "no_version")

    # U2：同流程并发互斥（与触发端点一致：占用中拒绝，锁覆盖整个重试执行）
    from ..runner import acquire_flow_run, release_flow_run

    if not acquire_flow_run(flow.id):
        raise _DeliveryRetrySkip(409, "该流程正在运行中，请稍后再试", "flow_busy")
    try:
        # 幂等认领：原子 UPDATE 先到先得——并发/重复请求此处 rowcount=0 → 拒绝，
        # 保证同一投递同时只会被重试一次；成功后重试标记落库即永久生效。
        claimed = db.execute(
            update(WebhookDelivery)
            .where(
                WebhookDelivery.id == delivery.id,
                WebhookDelivery.status == "failed",
                WebhookDelivery.retried_at.is_(None),
            )
            .values(retried_at=_now())
        )
        db.commit()
        if claimed.rowcount == 0:
            raise _DeliveryRetrySkip(409, "该投递正在重试中或已重试", "already_retried")

        # L2：先落 running 行（拿 run_id 供监控页取消），执行与记录同触发端点
        from .. import cancellation
        from ..runner import start_run

        new_run = start_run(
            db,
            flow_id=flow.id,
            version=run.version,
            source="webhook",
            params_keys=list(params.keys()),
            params=params,
        )
        cancellation.register(new_run.id)
        try:
            attempt = _attempt_delivery(
                db, flow, version_row, params, new_run.id,
                delivery_headers=flow.webhook.custom_headers or None,
            )
        finally:
            cancellation.finish(new_run.id)

        ok = attempt.status_code < 400
        new_delivery_id = _log_delivery(
            db,
            flow.webhook.id,
            run_id=new_run.id,
            status="success" if ok else "failed",
            attempts=delivery.attempts + 1,  # 续接原投递的尝试序号
            latency_ms=attempt.latency_ms,
            response_status=attempt.status_code,
            response_snippet=attempt.detail if not ok else "",
            # Run37-C：重试无原始字节（入参来自运行记录），序列化 params 快照
            request_body=json.dumps(params, ensure_ascii=False),
            ip=client_ip(request),
        )
        # 终态（失败路径也要留痕：重试尝试已发生）
        attempt, snapshot = _settle_delivery(db, new_run, attempt)
        ok = attempt.status_code < 400
        if attempt.cancelled:
            record_run(
                db,
                run=new_run,
                flow_id=flow.id,
                version=run.version,
                source="webhook",
                status="cancelled",
                duration_ms=attempt.latency_ms,
                error=attempt.detail or "运行已取消",
                params_keys=list(params.keys()),
                params=params,
            )
        elif ok:
            record_run(
                db,
                run=new_run,
                flow_id=flow.id,
                version=run.version,
                source="webhook",
                status="ok",
                duration_ms=attempt.latency_ms,
                row_count=row_count(attempt.output),
                params_keys=list(params.keys()),
                params=params,
                output=attempt.output,
                result_snapshot=snapshot,
                node_outputs=attempt.node_outputs,
                node_sqls=attempt.node_sqls,
                node_durations=attempt.node_durations,
                request_params_masked=request_params_snapshot(params),
                output_preview=build_output_preview(attempt.output),
            )
        else:
            record_run(
                db,
                run=new_run,
                flow_id=flow.id,
                version=run.version,
                source="webhook",
                status="error",
                duration_ms=attempt.latency_ms,
                error=attempt.detail or "投递失败",
                params_keys=list(params.keys()),
                params=params,
                node_outputs=attempt.node_outputs,
                node_sqls=attempt.node_sqls,
                request_params_masked=request_params_snapshot(params),
            )
        # Run39-B：手动重试与触发同口径——成功清零，最终失败计入连续失败
        # （可与自动停用熔断联动）；取消不动计数
        if attempt.cancelled:
            pass
        elif ok:
            flow.webhook.consecutive_failures = 0
        else:
            _count_failure_and_maybe_disable(db, flow.webhook)
        db.commit()
        return new_run, new_delivery_id, ok, attempt
    finally:
        release_flow_run(flow.id)


@router.post("/api/flows/{flow_id}/webhook/deliveries/{delivery_id}/retry")
def retry_webhook_delivery(
    flow_id: int,
    delivery_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """POST /api/flows/{flow_id}/webhook/deliveries/{delivery_id}/retry：手动重发一次失败投递。

    语义（Run36-B）：
    - 仅 status=failed 且未重试过（retried_at 为空）的投递可重试：success 或
      已重试 → 409；投递不存在 / 不属于该流程 → 404；归档流程 → 403。
    - 重试 = 复用原运行（run_id）的入参与版本重新执行该次投递（仅重发
      webhook POST：不重新触发流程管线——不鉴权触发限流、不走 1s/5s/30s
      自动退避、不写站内通知）；结果另落一条新投递记录（attempts = 原序号
      + 1），原失败记录保留并标记 retried_at 可追溯，前端据此隐藏「重试」。
    - 幂等：认领式原子 UPDATE（status=failed AND retried_at IS NULL）先到先得，
      并发点击/重复请求只执行一次，其余 409；流程运行互斥锁保证同流程不同时跑。
    - 审计：action=retry，resource_type=webhook_delivery（含 flow/run 关联，
      不含入参与输出）。执行核心与批量端点共用 _retry_delivery_exec。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if flow.webhook is None:
        raise HTTPException(status_code=404, detail="尚未生成 Webhook")
    # H6：软删除流程按 404（与触发端点口径一致）
    if flow.deleted_at is not None:
        raise HTTPException(status_code=404, detail="流程不存在")
    # N1：归档流程禁止重试（与触发端点 403 口径一致——归档是明确状态）
    if flow.archived:
        raise HTTPException(status_code=403, detail="流程已归档，无法重试投递")

    delivery = db.get(WebhookDelivery, delivery_id)
    # 跨流程投递 id 一律 404（不泄露其它流程投递的存在性）
    if delivery is None or delivery.webhook_id != flow.webhook.id:
        raise HTTPException(status_code=404, detail="投递记录不存在")
    if delivery.status != "failed":
        raise HTTPException(status_code=409, detail="仅失败状态的投递可重试")

    try:
        new_run, new_delivery_id, ok, attempt = _retry_delivery_exec(db, flow, delivery, request)
    except _DeliveryRetrySkip as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)

    # T1：重试是用户主动操作，必须留痕（不含入参/输出等敏感值）
    write_audit(
        db,
        user,
        "retry",
        "webhook_delivery",
        delivery_id,
        {
            "flow_id": flow.id,
            "flow_name": flow.name,
            "delivery_id": delivery_id,
            "run_id": new_run.id,
            "status": "cancelled" if attempt.cancelled else ("success" if ok else "failed"),
        },
        ip=client_ip(request),
    )
    db.commit()

    if attempt.cancelled:
        return {"cancelled": True, "run_id": new_run.id, "delivery_id": new_delivery_id, "duration_ms": attempt.latency_ms}
    if ok:
        return {
            "run_id": new_run.id,
            "delivery_id": new_delivery_id,
            "status": "success",
            "duration_ms": attempt.latency_ms,
        }
    # 重试再次失败：新失败记录已落（可从新记录继续重试），响应与触发端点一致
    error = attempt.detail or "投递失败"
    raise HTTPException(
        status_code=attempt.status_code,
        detail=error,
        headers={"X-DataSail-Run-Id": str(new_run.id)},
    )


