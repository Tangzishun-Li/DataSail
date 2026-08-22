"""表单异常回复检测（Run65 Phase 10 P10-4）——本地统计规则 + AI 复核双层。

双层架构（编排者裁定，本卡核心决策）：
  a. 本地统计规则必跑（无 AI Key 也可用），四条纯函数规则：
     ① 提交耗时异常——同一 respondent_ip 在 60 秒内 ≥5 条；
     ② 文本重复——text/textarea 答案完全相同出现 ≥3 次（垃圾/刷票特征）；
     ③ 数字离群——number 字段值偏离均值 ±3σ（样本 ≥10 条才启用）；
     ④ 答题过快——created_at 与上一条同 IP 回复间隔 <3 秒。
     规则纯函数化：detect_anomalies(responses, fields) -> list，便于单测。
  b. AI 复核可选增强：settings.ai_api_key 已配置时，把本地规则命中的候选
     （截断文本 ≤300 字/条，最多 50 条）喂 LLM 二次判定；LLM 失败/非法 JSON
     静默跳过（本地规则结果照常返回，对齐 explain-error 的不打断降级）。

端点：POST /api/forms/{form_id}/responses/anomalies
  入参 {response_ids?: list[int]}（空 = 全部回复，上限 2000 条）
  返回 {anomalies: [{response_id, score 0-1, reasons, method}], scanned_count}
  ⚠️ 不改数据库表结构（「数据库只加不改」红线）：即时计算即时返回，异常标记不落库。
"""
from __future__ import annotations

import json
import logging
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import Form, FormResponse, User
from ..services.audit_service import log_action as log_form_audit
from .ai import _call_chat
from .deps import get_current_user, get_owned_or_404

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/forms", tags=["form-anomaly"])

# ── 规则阈值（编排者裁定值）──
BURST_WINDOW_SECONDS = 60   # 规则①：同 IP 突发窗口
BURST_MIN_COUNT = 5         # 规则①：窗口内条数下限
TEXT_DUP_MIN_COUNT = 3      # 规则②：完全相同文本次数下限
OUTLIER_SIGMA = 3.0         # 规则③：±3σ
OUTLIER_MIN_SAMPLES = 10    # 规则③：启用最小样本数
FAST_GAP_SECONDS = 3.0      # 规则④：与上一条同 IP 回复的最小间隔

# ── 扫描与 AI 复核上限 ──
MAX_SCAN_RESPONSES = 2000   # 单次扫描回复上限
AI_MAX_CANDIDATES = 50      # 喂给 LLM 的候选上限
AI_TEXT_SNIPPET_LEN = 300   # 喂给 LLM 的单条文本截断长度


class AnomalyScanRequest(BaseModel):
    """POST /responses/anomalies 入参。response_ids 空 = 全部回复。"""

    response_ids: list[int] | None = Field(
        default=None, description="只扫这些回复（空 = 全部，上限 2000 条）"
    )


# ---------------------------------------------------------------------------
# 本地统计规则（纯函数，不碰 DB / settings，便于直接单测）
# ---------------------------------------------------------------------------

def _parse_dt(value: Any) -> datetime | None:
    """容忍解析 created_at：datetime 原样、ISO 字符串、其余 None。"""
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt
        except ValueError:
            return None
    return None


def _as_seconds(delta: Any) -> float:
    """timedelta → 秒（容忍 None）。"""
    if delta is None:
        return 0.0
    return delta.total_seconds()


def _text_answer(value: Any) -> str:
    """把答案值规整为可比文本（仅 str 直接参与；list 取元素拼接）。"""
    if isinstance(value, str):
        return value.strip()
    return ""


def detect_anomalies(
    responses: list[dict],
    fields: list[dict],
) -> list[dict]:
    """本地统计规则检测（纯函数）。

    Args:
        responses: [{id, respondent_ip, answers, created_at}]，按 created_at 升序更准，
                   函数内部会自行排序。
        fields: 表单字段定义 [{id, type, label, ...}]。

    Returns:
        [{response_id, reasons[list[str]], score 0-1}]，按 response_id 升序。
        score = min(1.0, 命中规则数 × 0.5)：命中两条及以上基本可判垃圾。
    """
    if not responses:
        return []

    fields_by_id = {
        f.get("id"): f for f in fields if isinstance(f, dict) and f.get("id")
    }
    text_field_ids = {
        fid for fid, f in fields_by_id.items() if f.get("type") in ("text", "textarea")
    }
    number_field_ids = {
        fid for fid, f in fields_by_id.items() if f.get("type") == "number"
    }

    # 统一升序排序（时间缺失的排最后，不参与间隔类规则）
    def _sort_key(r: dict):
        dt = _parse_dt(r.get("created_at"))
        return (dt is None, dt or datetime.min)

    ordered = sorted(responses, key=_sort_key)
    hits: dict[int, set[str]] = defaultdict(set)

    # ── 预扫描：文本重复（跨全部回复计数）、数字统计 ──
    text_counter: Counter[tuple[str, str]] = Counter()  # (field_id, 文本) → 次数
    number_values: dict[str, list[float]] = defaultdict(list)
    for r in responses:
        rid = r.get("id")
        answers = r.get("answers") or {}
        for fid in text_field_ids:
            txt = _text_answer(answers.get(fid))
            if txt:
                text_counter[(fid, txt)] += 1
        for fid in number_field_ids:
            v = (answers or {}).get(fid)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                number_values[fid].append(float(v))

    # 数字均值/标准差（样本 ≥ OUTLIER_MIN_SAMPLES 才启用）
    number_stats: dict[str, tuple[float, float]] = {}
    for fid, values in number_values.items():
        if len(values) >= OUTLIER_MIN_SAMPLES:
            mean = sum(values) / len(values)
            variance = sum((v - mean) ** 2 for v in values) / len(values)
            std = variance ** 0.5
            number_stats[fid] = (mean, std)

    # ── 规则②：文本完全相同出现 ≥3 次 ──
    dup_keys = {key for key, cnt in text_counter.items() if cnt >= TEXT_DUP_MIN_COUNT}
    dup_labels: dict[str, set[str]] = defaultdict(set)  # rid → 重复字段 label 集合
    for r in responses:
        rid = r.get("id")
        answers = r.get("answers") or {}
        for fid in text_field_ids:
            txt = _text_answer(answers.get(fid))
            if txt and (fid, txt) in dup_keys:
                label = fields_by_id[fid].get("label") or fid
                dup_labels[rid].add(label)

    for rid, labels in dup_labels.items():
        hits[rid].add(f"文本重复：{('、'.join(sorted(labels)))} 与其他回复完全相同")

    # ── 规则③：数字离群 ±3σ ──
    for r in responses:
        rid = r.get("id")
        answers = r.get("answers") or {}
        for fid, (mean, std) in number_stats.items():
            if std <= 0:
                continue  # 全部相同值无离群可言
            v = answers.get(fid)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                z = abs(float(v) - mean) / std
                if z > OUTLIER_SIGMA:
                    label = fields_by_id[fid].get("label") or fid
                    hits[rid].add(
                        f"数字离群：「{label}」值偏离均值超过 ±{int(OUTLIER_SIGMA)}σ"
                    )

    # ── 规则①/④：按 IP 时间序列（依赖升序遍历）──
    last_seen: dict[str, datetime] = {}  # ip → 上一条 created_at
    window: dict[str, list[datetime]] = defaultdict(list)  # ip → 滑动窗口时间戳
    ip_times: dict[str, dict[datetime, list[int]]] = defaultdict(lambda: defaultdict(list))  # ip → ts → rids（回溯标记用）
    for r in ordered:
        rid = r.get("id")
        ip = (r.get("respondent_ip") or "").strip()
        dt = _parse_dt(r.get("created_at"))
        if dt is None:
            continue
        if ip:
            ip_times[ip][dt].append(rid)

        # 规则④：答题过快——与上一条同 IP 回复间隔 < FAST_GAP_SECONDS
        prev = last_seen.get(ip) if ip else None
        if ip and prev is not None and _as_seconds(dt - prev) < FAST_GAP_SECONDS:
            hits[rid].add(f"答题过快：与上一条回复间隔不足 {int(FAST_GAP_SECONDS)} 秒")

        # 规则①：提交耗时异常——同 IP 在 BURST_WINDOW_SECONDS 内 ≥ BURST_MIN_COUNT 条
        if ip:
            win = window[ip]
            win.append(dt)
            # 弹出窗口外的旧时间戳
            while win and _as_seconds(dt - win[0]) > BURST_WINDOW_SECONDS:
                win.pop(0)
            if len(win) >= BURST_MIN_COUNT:
                # 窗口达到阈值：窗口内全部条目都是「突发」参与者（回溯标记）
                burst_reason = (
                    f"提交耗时异常：同一 IP 在 {BURST_WINDOW_SECONDS} 秒内提交 ≥{BURST_MIN_COUNT} 条"
                )
                for ts in win:
                    for participant_rid in ip_times[ip][ts]:
                        p_hits = hits[participant_rid]
                        if "burst" not in p_hits:
                            p_hits.add("burst")
                            p_hits.add(burst_reason)
            last_seen[ip] = dt
        else:
            last_seen.pop("", None)

    # 汇总输出
    result: list[dict] = []
    for rid in sorted(hits.keys()):
        reasons = sorted(x for x in hits[rid] if x != "burst")
        if not reasons:
            continue
        score = min(1.0, round(len(reasons) * 0.5, 2))
        result.append({"response_id": rid, "reasons": reasons, "score": score})
    return result


# ---------------------------------------------------------------------------
# AI 复核（可选增强）：LLM 失败/非法 JSON 静默跳过，本地结果照常返回
# ---------------------------------------------------------------------------

ANOMALY_SYSTEM_PROMPT = """你是 DataSail 数帆平台的表单数据质检员。用户会提供一批被本地统计规则标记为可疑的表单回复（每条含 id、触发原因、答案摘要）。

你的任务：逐条判断它是否真的是异常回复（垃圾广告/刷票/无意义灌水/明显乱填），排除误报（如真实用户恰好填了相同内容）。

硬性约束：
1. 只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字；
2. JSON 结构必须是 {"judgements": [{"response_id": 整数, "is_anomalous": true/false, "confidence": 0到1之间的小数, "reasons": ["中文原因"]}, ...]}；
3. judgements 必须覆盖用户给出的每一条 id，response_id 必须原样使用输入中的整数 id；
4. reasons 为 1-3 条短句，每条不超过 50 字。"""


def _build_ai_user_msg(candidates: list[dict]) -> str:
    """组装喂给 LLM 的候选摘要（截断文本 ≤300 字/条，最多 50 条由调用方控制）。"""
    lines = []
    for c in candidates:
        snippet = json.dumps(c["answers_preview"], ensure_ascii=False)
        if len(snippet) > AI_TEXT_SNIPPET_LEN:
            snippet = snippet[:AI_TEXT_SNIPPET_LEN] + "…"
        lines.append(
            f"- response_id={c['response_id']} 触发原因: {'; '.join(c['reasons'])}\n"
            f"  回复内容: {snippet}"
        )
    return "以下是被本地规则标记为可疑的回复：\n" + "\n".join(lines)


def _parse_ai_judgements(raw: str, candidate_ids: list[int]) -> dict[int, dict]:
    """解析 LLM 返回 → {response_id: {confidence, reasons}}；非法/缺字段静默跳过。"""
    try:
        data = json.loads(_strip_code_fence(raw))
    except (json.JSONDecodeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    judgements = data.get("judgements")
    if not isinstance(judgements, list):
        return {}
    allowed = set(candidate_ids)
    out: dict[int, dict] = {}
    for item in judgements:
        if not isinstance(item, dict):
            continue
        rid = item.get("response_id")
        if not isinstance(rid, int) or rid not in allowed:
            continue
        confidence = item.get("confidence", 0.5)
        if not isinstance(confidence, (int, float)) or not (0 <= confidence <= 1):
            confidence = 0.5
        reasons = [
            str(x)[:100]
            for x in (item.get("reasons") or [])
            if isinstance(x, (str, int, float))
        ][:3]
        out[rid] = {"confidence": float(confidence), "reasons": reasons}
    return out


def _strip_code_fence(text: str) -> str:
    """去掉 ```json ... ``` 围栏（与 ai.py 同款兜底）。"""
    import re

    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if m:
        return m.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        return text[start : end + 1]
    return text


def _ai_review(candidates: list[dict]) -> dict[int, dict]:
    """调 LLM 二次判定候选。任何失败返回 {}（静默跳过，不打断本地结果）。"""
    try:
        content = _call_chat(
            [
                {"role": "system", "content": ANOMALY_SYSTEM_PROMPT},
                {"role": "user", "content": _build_ai_user_msg(candidates)},
            ]
        )
        return _parse_ai_judgements(content, [c["response_id"] for c in candidates])
    except Exception as exc:  # noqa: BLE001 —— LLM 失败一律降级，不抛出
        logger.warning("anomaly AI review skipped: %s", exc)
        return {}


# ---------------------------------------------------------------------------
# 端点
# ---------------------------------------------------------------------------

@router.post("/{form_id}/responses/anomalies")
def scan_anomalies(
    form_id: int,
    body: AnomalyScanRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{form_id}/responses/anomalies — 异常回复检测（规则必跑 + 可选 AI 复核）。

    - response_ids 空 = 全部回复（上限 MAX_SCAN_RESPONSES=2000 条）；
    - 无 AI Key → 仅本地规则，method=["local"]；
    - 有 AI Key 且 LLM 正常 → method 含 "ai"，score 融合 AI confidence；
    - LLM 失败/非法 JSON → method=["local"]（静默跳过，200 不打断）；
    - 即时计算即时返回，异常标记不落库（不改表结构红线）。
    """
    form = get_owned_or_404(db, Form, form_id, user)

    query = db.query(FormResponse).filter(
        FormResponse.form_id == form.id,
        FormResponse.deleted_at.is_(None),   # P5-3：排除已删除
        FormResponse.archived_at.is_(None),  # P5-6：排除已归档
    )
    if body.response_ids:
        ids = list(dict.fromkeys(body.response_ids))[:MAX_SCAN_RESPONSES]
        query = query.filter(FormResponse.id.in_(ids))
    else:
        ids = None

    rows = (
        query.order_by(FormResponse.created_at.desc())
        .limit(MAX_SCAN_RESPONSES)
        .all()
    )

    # 加密敏感字段解密后再参与检测（admin/owner 有权看明文；非敏感字段原样）
    from ..services.encryption_service import decrypt_dict_answers

    fields_def = (form.definition or {}).get("fields", [])
    payloads: list[dict] = []
    for r in rows:
        payloads.append(
            {
                "id": r.id,
                "respondent_ip": r.respondent_ip or "",
                "answers": decrypt_dict_answers(r.answers or {}, fields_def),
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
        )

    local_hits = detect_anomalies(payloads, fields_def)
    by_id = {a["response_id"]: a for a in local_hits}

    ai_used = False
    ai_results: dict[int, dict] = {}
    candidates = [by_id[a["response_id"]] for a in local_hits][:AI_MAX_CANDIDATES]
    if candidates and getattr(settings, "ai_api_key", ""):
        # 仅在有 Key 时才发起 AI 复核（无 Key 直接跳过，不产生注定失败的 LLM 调用）
        # 组装带答案预览的候选（供 LLM 判断内容质量）
        preview_map = {p["id"]: p["answers"] for p in payloads}
        enriched = [
            {
                "response_id": c["response_id"],
                "reasons": c["reasons"],
                "answers_preview": preview_map.get(c["response_id"], {}),
            }
            for c in candidates
        ]
        ai_results = _ai_review(enriched)
        ai_used = bool(ai_results)

    anomalies: list[dict] = []
    for hit in local_hits:
        rid = hit["response_id"]
        reasons = list(hit["reasons"])
        method = ["local"]
        score = hit["score"]
        ai = ai_results.get(rid)
        if ai is not None:
            method.append("ai")
            if ai["reasons"]:
                reasons = reasons + [f"AI复核：{r}" for r in ai["reasons"]]
            # 融合分数：本地基础分与 AI confidence 各取权重
            score = round(min(1.0, max(score, ai["confidence"])), 2)
        anomalies.append(
            {
                "response_id": rid,
                "score": score,
                "reasons": reasons,
                "method": method,
            }
        )

    log_form_audit(
        db,
        form_id=form.id,
        user_id=user.id,
        action="scanned_anomalies",
        detail={"scanned_count": len(rows), "anomaly_count": len(anomalies), "ai_used": ai_used},
        ip_address="",
    )
    db.commit()

    return {
        "anomalies": anomalies,
        "scanned_count": len(rows),
        "ai_enabled": ai_used,
    }
