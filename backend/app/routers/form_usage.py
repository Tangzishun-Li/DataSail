"""表单使用统计 API（Run65 Phase 11-3）。

单一端点：
  GET /api/forms/{form_id}/usage — 使用量/完成率/平均耗时/近 14 天趋势/状态分布

统计口径（编排者裁定，纯 SQL 聚合即时计算，不改表结构）：
  - 使用量 total_responses = FormResponse 总数（排除 deleted_at 非空；archived 也计入使用量）
  - 完成率 completion_rate = status != 'error'（含 submitted/processed 等成功口径）占比；分母 = 使用量
  - 平均耗时 avg_duration_seconds = 同 respondent_ip 相邻两条 created_at 差值的中位数（秒，1 位小数）；
    样本 <2 → null（不硬造数字）
  - 近 14 天趋势 daily_trend = 按 date(created_at) 分组计数，缺数日补 0，恰好 14 项
"""
from __future__ import annotations

import statistics
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Form, FormResponse, User
from .deps import get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/forms", tags=["form-usage"])

TREND_DAYS = 14


def _compute_usage(db: Session, form: Form) -> dict[str, Any]:
    """纯 SQL 聚合计算使用统计底稿。"""
    base = db.query(FormResponse).filter(
        FormResponse.form_id == form.id,
        FormResponse.deleted_at.is_(None),  # 排除已删除回复（回收站不计入使用量）
    )

    # 使用量 + by_status（group by status 全量返回，前端不必猜）
    status_rows = (
        db.query(FormResponse.status, func.count(FormResponse.id))
        .filter(
            FormResponse.form_id == form.id,
            FormResponse.deleted_at.is_(None),
        )
        .group_by(FormResponse.status)
        .all()
    )
    by_status = {str(status): int(cnt) for status, cnt in status_rows}
    total_responses = sum(by_status.values())

    # 完成率：status != 'error' 视为成功口径（含 submitted/processed 及未来新增状态）
    completed_count = sum(
        cnt for status, cnt in by_status.items() if status != "error"
    )
    completion_rate = (
        round(completed_count / total_responses, 2) if total_responses > 0 else 0.0
    )

    # 平均耗时：同 respondent_ip 相邻两条 created_at 差值的中位数（秒）。
    # 只取非空 IP 的提交序列，按 (respondent_ip, created_at, id) 排序后做窗口差分。
    rows = (
        db.query(FormResponse.respondent_ip, FormResponse.created_at)
        .filter(
            FormResponse.form_id == form.id,
            FormResponse.deleted_at.is_(None),
            FormResponse.respondent_ip != "",
        )
        .order_by(FormResponse.respondent_ip, FormResponse.created_at, FormResponse.id)
        .all()
    )
    gaps: list[float] = []
    prev_ip = None
    prev_ts = None
    for ip, ts in rows:
        if prev_ip == ip and prev_ts is not None and ts is not None:
            delta = (ts - prev_ts).total_seconds()
            if delta >= 0:
                gaps.append(delta)
        prev_ip = ip
        prev_ts = ts

    avg_duration_seconds: float | None = None
    if len(gaps) >= 2:
        median = statistics.median(gaps)
        # SQLite 存储精度有限，负零/极小值规整；保留 1 位小数
        avg_duration_seconds = round(abs(median), 1)

    # 近 14 天趋势：按 date(created_at) 分组计数，缺数日补 0，恰好 TREND_DAYS 项
    today = datetime.now(timezone.utc).date()
    start_date = today - timedelta(days=TREND_DAYS - 1)
    start_dt = datetime(start_date.year, start_date.month, start_date.day, tzinfo=timezone.utc)
    trend_rows = (
        db.query(func.date(FormResponse.created_at), func.count(FormResponse.id))
        .filter(
            FormResponse.form_id == form.id,
            FormResponse.deleted_at.is_(None),
            FormResponse.created_at >= start_dt,
        )
        .group_by(func.date(FormResponse.created_at))
        .all()
    )
    counts_by_day = {str(day): int(cnt) for day, cnt in trend_rows}
    daily_trend = []
    for offset in range(TREND_DAYS):
        d = start_date + timedelta(days=offset)
        key = d.isoformat()
        daily_trend.append({"date": key, "count": counts_by_day.get(key, 0)})

    return {
        "total_responses": total_responses,
        "completed_count": completed_count,
        "completion_rate": completion_rate,
        "avg_duration_seconds": avg_duration_seconds,
        "daily_trend": daily_trend,
        "by_status": by_status,
    }


@router.get("/{form_id}/usage")
def form_usage(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """表单使用统计（使用量/完成率/平均耗时/14 天趋势/状态分布）。"""
    form = get_owned_or_404(db, Form, form_id, user)
    payload = _compute_usage(db, form)
    return {"form_id": form.id, **payload}