"""回复分析仪表盘 API（Run65 Phase 5-1）。

三个端点：
  GET /api/forms/{id}/analytics/trends  — 每日回复数趋势
  GET /api/forms/{id}/analytics/fields  — 字段分布统计
  GET /api/forms/{id}/analytics/export  — 导出分析报告（JSON）
"""
from __future__ import annotations

import statistics
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Form, FormResponse, User
from .deps import get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/forms", tags=["form-analytics"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _field_label_map(form: Form) -> dict[str, str]:
    """field_id → label 映射。"""
    fields = (form.definition or {}).get("fields") or []
    return {f["id"]: f["label"] for f in fields if f.get("id") and f.get("label")}


def _field_type_map(form: Form) -> dict[str, str]:
    """field_id → type 映射。"""
    fields = (form.definition or {}).get("fields") or []
    return {f["id"]: f["type"] for f in fields if f.get("id") and f.get("type")}


def _field_options_map(form: Form) -> dict[str, dict[str, str]]:
    """field_id → {value: label} 映射（仅 select/radio/multiselect）。"""
    fields = (form.definition or {}).get("fields") or []
    result: dict[str, dict[str, str]] = {}
    for f in fields:
        fid = f.get("id")
        ftype = f.get("type")
        if fid and ftype in ("select", "radio", "multiselect"):
            options = f.get("config", {}).get("options", [])
            result[fid] = {
                str(opt.get("value", "")): str(opt.get("label", opt.get("value", "")))
                for opt in options
                if opt.get("value") is not None
            }
    return result


# ---------------------------------------------------------------------------
# GET /api/forms/{id}/analytics/trends
# ---------------------------------------------------------------------------

@router.get("/{form_id}/analytics/trends")
def analytics_trends(
    form_id: int,
    days: int = Query(default=30, ge=1, le=365, description="回溯天数"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """返回每日回复数趋势（group by date）。

    Response:
      { form_id, total, range_days, trends: [{date: "YYYY-MM-DD", count: N}, ...] }
    """
    form = get_owned_or_404(db, Form, form_id, user)
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    rows = (
        db.query(
            func.date(FormResponse.created_at).label("day"),
            func.count(FormResponse.id).label("cnt"),
        )
        .filter(
            FormResponse.form_id == form.id,
            FormResponse.created_at >= cutoff,
        )
        .group_by("day")
        .order_by("day")
        .all()
    )

    trends = [{"date": str(r.day), "count": r.cnt} for r in rows]
    total = sum(item["count"] for item in trends)

    return {
        "form_id": form.id,
        "total": total,
        "range_days": days,
        "trends": trends,
    }


# ---------------------------------------------------------------------------
# GET /api/forms/{id}/analytics/fields
# ---------------------------------------------------------------------------

def _compute_field_stats(
    field_id: str,
    field_type: str,
    answers: list[Any],
    options_map: dict[str, str],
) -> dict:
    """计算单个字段的分布统计。"""
    non_null = [a for a in answers if a is not None and a != ""]

    if field_type in ("select", "radio"):
        label_map = options_map
        counter: Counter = Counter()
        for val in non_null:
            label = label_map.get(str(val), str(val))
            counter[label] += 1
        return {
            "answered": len(non_null),
            "type": field_type,
            "distribution": dict(counter.most_common()),
        }

    if field_type == "multiselect":
        label_map = options_map
        counter: Counter = Counter()
        for val in non_null:
            if isinstance(val, list):
                for item in val:
                    label = label_map.get(str(item), str(item))
                    counter[label] += 1
            else:
                label = label_map.get(str(val), str(val))
                counter[label] += 1
        return {
            "answered": len(non_null),
            "type": field_type,
            "distribution": dict(counter.most_common()),
        }

    if field_type in ("number", "rating", "money"):
        nums = []
        for val in non_null:
            try:
                nums.append(float(val))
            except (TypeError, ValueError):
                continue
        if not nums:
            return {"answered": 0, "type": field_type, "stats": {}}
        return {
            "answered": len(nums),
            "type": field_type,
            "stats": {
                "min": min(nums),
                "max": max(nums),
                "avg": round(statistics.mean(nums), 2),
                "median": round(statistics.median(nums), 2),
                "count": len(nums),
            },
        }

    # text / textarea / 其他文本类型 → top 10 频率
    counter: Counter = Counter(str(v) for v in non_null if v is not None)
    top10 = counter.most_common(10)
    return {
        "answered": len(non_null),
        "type": field_type,
        "top": [{"value": v, "count": c} for v, c in top10],
    }


@router.get("/{form_id}/analytics/fields")
def analytics_fields(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """返回每字段分布统计。

    Response:
      { form_id, total_responses, fields: [{ id, label, type, ... }, ...] }
    """
    form = get_owned_or_404(db, Form, form_id, user)

    # 获取所有回复
    responses = (
        db.query(FormResponse)
        .filter(FormResponse.form_id == form.id)
        .order_by(FormResponse.id)
        .all()
    )

    label_map = _field_label_map(form)
    type_map = _field_type_map(form)
    options_map = _field_options_map(form)

    # 按字段收集答案
    field_answers: dict[str, list[Any]] = {}
    for resp in responses:
        answers = resp.answers or {}
        for fid in type_map:
            if fid in answers:
                field_answers.setdefault(fid, []).append(answers[fid])

    fields = []
    for fid, ftype in type_map.items():
        stats = _compute_field_stats(
            fid, ftype, field_answers.get(fid, []), options_map.get(fid, {})
        )
        fields.append({
            "id": fid,
            "label": label_map.get(fid, fid),
            "type": ftype,
            **stats,
        })

    return {
        "form_id": form.id,
        "total_responses": len(responses),
        "fields": fields,
    }


# ---------------------------------------------------------------------------
# GET /api/forms/{id}/analytics/export
# ---------------------------------------------------------------------------

@router.get("/{form_id}/analytics/export")
def analytics_export(
    form_id: int,
    days: int = Query(default=30, ge=1, le=365),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """导出分析报告（JSON 格式，含 trends + fields summary）。"""
    form = get_owned_or_404(db, Form, form_id, user)

    # 复用 trends 逻辑
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    trend_rows = (
        db.query(
            func.date(FormResponse.created_at).label("day"),
            func.count(FormResponse.id).label("cnt"),
        )
        .filter(
            FormResponse.form_id == form.id,
            FormResponse.created_at >= cutoff,
        )
        .group_by("day")
        .order_by("day")
        .all()
    )
    trends = [{"date": str(r.day), "count": r.cnt} for r in trend_rows]
    total_trend = sum(item["count"] for item in trends)

    # 复用 fields 逻辑
    responses = (
        db.query(FormResponse)
        .filter(FormResponse.form_id == form.id)
        .order_by(FormResponse.id)
        .all()
    )
    label_map = _field_label_map(form)
    type_map = _field_type_map(form)
    options_map = _field_options_map(form)

    field_answers: dict[str, list[Any]] = {}
    for resp in responses:
        answers = resp.answers or {}
        for fid in type_map:
            if fid in answers:
                field_answers.setdefault(fid, []).append(answers[fid])

    fields_summary = []
    for fid, ftype in type_map.items():
        stats = _compute_field_stats(
            fid, ftype, field_answers.get(fid, []), options_map.get(fid, {})
        )
        fields_summary.append({
            "id": fid,
            "label": label_map.get(fid, fid),
            "type": ftype,
            **stats,
        })

    return {
        "form_id": form.id,
        "form_name": form.name,
        "form_title": form.title,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "range_days": days,
        "summary": {
            "total_responses": len(responses),
            "total_trend_count": total_trend,
        },
        "trends": trends,
        "fields": fields_summary,
    }
