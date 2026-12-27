"""P10-2：AI 回复分析 — 对文本回复做情感分析/关键词提取/分类。

- POST /api/forms/{form_id}/responses/ai-analysis；
- 入参 {response_ids?: list[int]（空=最近 50 条）, field_ids?: list[str]（空=全部文本类字段）}；
- 仅 text/textarea 答案参与分析；单次最多 200 条回复，每段文本截断 500 字符，超限 400；
- LLM 复用 .ai 的 _call_chat/_strip_code_fence（同一 OpenAI 兼容配置）；
  System prompt 要求输出一个 JSON：{"field_analyses":[{field_id,label,sentiment,
  keywords≤8,categories≤5}], "overall_summary":"中文 80-300 字"}；
- LLM 失败/非法 JSON 回退重试 1 次，仍失败 502 友好文案（不打断式降级，对齐 explain-error 模式）；
- 未配置 AI_API_KEY → 501（文案与 generate-flow 对齐，前端据此隐藏入口）。

P10-5 追加：POST /api/forms/{form_id}/responses/ai-report — AI 总结报告（文字+图表描述）。
- 入参 {days?: int（缺省 30，范围 1..365，越界 400）}，取近 N 天全部回复（上限 1000 条）
  做统计底稿（已删除/已归档排除）；
- 两层结构：
  a. compute_report_stats 纯函数跑本地统计（总回复数/每日趋势/每字段分布 top3/文本回复数），
     无 AI Key 也具备骨架能力，可独立单测；
  b. LLM 叙事层把统计摘要喂 _call_chat，要求输出 JSON {title, summary, highlights≤6,
     field_insights[{field_id,label,insight}], recommendations≤5}；
- 无 AI_API_KEY → 501（前端复用 /api/ai/status 隐藏入口）；LLM 失败重试 1 次仍失败 →
  不抛错而是降级返回：stats 照常 + narrative:null + degraded:true + degraded_reason 友好文案；
- 报告即时生成不落库（不改数据库表结构），导出/存档由前端自行处理。

配置来自 .env：AI_BASE_URL / AI_API_KEY / AI_MODEL（复用 app/config.py Settings）。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import Form, FormResponse, User
from ..services.encryption_service import decrypt_dict_answers, mask_dict_answers
from .ai import _call_chat, _strip_code_fence
from .deps import get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/forms", tags=["form-response-ai"])

# 参与分析的文本字段类型（其余类型一律跳过并计入 skipped_fields）
TEXT_FIELD_TYPES = ("text", "textarea")
# 单次分析回复数上限（超出 400）；未指定 response_ids 时默认取最近条数
MAX_RESPONSES = 200
DEFAULT_RECENT = 50
# 喂给 LLM 的单段文本截断长度（字符）
MAX_TEXT_CHARS = 500
AI_MAX_RETRIES = 1  # 失败回退重试次数（共 2 次调用）

SYSTEM_PROMPT = """你是 DataSail 数帆平台的表单数据分析员。用户会提供一份表单的若干文本回复（按字段分组），你的任务是对每个字段做：
1. 情感分析：统计正面/中性/负面回复的数量（positive/neutral/negative，三者之和应等于该字段的有效文本条数）；
2. 关键词提取：提取最能代表该字段内容的关键词（不超过 8 个，保留原文措辞）；
3. 分类归纳：把回复内容归纳成不超过 5 个主题类别（短语，如「价格问题」「功能建议」）；
4. 总体摘要：结合所有字段给出整体结论（中文 80-300 字，指出主要倾向、共性问题和值得关注的信号）。

硬性约束：
1. 只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字；
2. JSON 结构必须是 {"field_analyses": [{"field_id": "...", "label": "...", "sentiment": {"positive": 0, "neutral": 0, "negative": 0}, "keywords": ["..."], "categories": ["..."]}], "overall_summary": "..."}；
3. field_analyses 必须覆盖用户给出的每一个字段，field_id 原样使用用户提供的值，不要新增或遗漏；
4. sentiment 三个数字均为非负整数；keywords/categories 为字符串数组；
5. 不要臆造用户没有提供的回复内容。"""


class ResponseAiAnalysisRequest(BaseModel):
    """AI 回复分析入参：两个可选列表，均缺省 = 最近 50 条 × 全部文本类字段。"""

    response_ids: list[int] | None = Field(
        default=None, description="要分析的回复 id 列表（空/缺省 = 最近 50 条）"
    )
    field_ids: list[str] | None = Field(
        default=None, description="要分析的字段 id 列表（空/缺省 = 全部 text/textarea 字段）"
    )


@router.post("/{form_id}/responses/ai-analysis")
def ai_analyze_responses(
    form_id: int,
    body: ResponseAiAnalysisRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """AI 分析表单文本回复：情感分布 + 关键词 + 分类 + 总体摘要。

    - 仅 text/textarea 答案参与；非文本字段（含不存在的 field_id）进 skipped_fields；
    - response_ids 显式给出且超过 MAX_RESPONSES → 400；显式 id 不存在/不属于该表单则忽略；
    - 敏感字段（config.sensitive）与回复列表同口径：admin 解密参与分析，
      非 admin 遮蔽为 [ENCRYPTED] 后视为无有效文本；
    - 无任何有效文本 → 200 可解释空结果（analyzed_count=0，不调 LLM）。
    """
    if not settings.ai_api_key:
        raise HTTPException(status_code=501, detail="AI 未配置：请在 .env 设置 AI_API_KEY 后重启")

    form = get_owned_or_404(db, Form, form_id, user)
    fields_def = (form.definition or {}).get("fields") or []
    label_by_id = {f["id"]: f.get("label") or f["id"] for f in fields_def if f.get("id")}

    # ── 目标字段：仅文本类；显式指定的非文本/未知字段记入 skipped_fields ──
    requested_ids = [fid for fid in (body.field_ids or []) if isinstance(fid, str) and fid]
    skipped_fields: list[str] = []
    if requested_ids:
        target_ids = []
        for fid in requested_ids:
            fdef = next((f for f in fields_def if f.get("id") == fid), None)
            if fdef is not None and fdef.get("type") in TEXT_FIELD_TYPES:
                target_ids.append(fid)
            elif fid not in skipped_fields:
                skipped_fields.append(fid)
    else:
        target_ids = [
            f["id"] for f in fields_def if f.get("type") in TEXT_FIELD_TYPES and f.get("id")
        ]
    # 保序去重
    seen: set[str] = set()
    target_ids = [fid for fid in target_ids if not (fid in seen or seen.add(fid))]

    # ── 目标回复 ──
    query = (
        db.query(FormResponse)
        .filter(
            FormResponse.form_id == form.id,
            FormResponse.deleted_at.is_(None),
            FormResponse.archived_at.is_(None),
        )
    )
    if body.response_ids:
        if len(body.response_ids) > MAX_RESPONSES:
            raise HTTPException(
                status_code=400,
                detail=f"单次最多分析 {MAX_RESPONSES} 条回复，当前指定了 {len(body.response_ids)} 条",
            )
        responses = query.filter(FormResponse.id.in_(body.response_ids)).all()
        by_id = {r.id: r for r in responses}
        responses = [by_id[i] for i in dict.fromkeys(body.response_ids) if i in by_id]
    else:
        responses = query.order_by(FormResponse.created_at.desc(), FormResponse.id.desc()).limit(DEFAULT_RECENT).all()

    analyzed_count = len(responses)

    # ── 收集每字段文本（敏感字段与回复列表同口径）──
    def _display_answers(r: FormResponse) -> dict:
        if user.is_admin:
            return decrypt_dict_answers(r.answers or {}, fields_def)
        return mask_dict_answers(r.answers or {}, fields_def)

    empty_result = {
        "field_analyses": [],
        "overall_summary": "所选范围内没有可分析的文本内容。",
        "analyzed_count": analyzed_count,
        "skipped_fields": skipped_fields,
    }
    if not responses or not target_ids:
        return empty_result

    field_texts: dict[str, list[str]] = {}
    has_text = False
    for r in responses:
        answers = _display_answers(r)
        for fid in target_ids:
            val = answers.get(fid)
            if not isinstance(val, str):
                continue
            text = val.strip()
            # 非 admin 视角下敏感字段遮蔽占位符不参与分析（无信息量）
            if not text or text == "[ENCRYPTED]":
                continue
            field_texts.setdefault(fid, []).append(text[:MAX_TEXT_CHARS])
            has_text = True
    if not has_text:
        return empty_result

    # ── 组装 prompt 并调用 LLM（失败/非法 JSON 重试 1 次）──
    parts = [f"表单标题：{form.title}", "", f"以下是 {analyzed_count} 条回复的文本内容（按字段分组）：", ""]
    for fid in target_ids:
        texts = field_texts.get(fid, [])
        lines = "\n".join(f"{i}. {t}" for i, t in enumerate(texts, start=1)) or "（该字段无有效文本）"
        parts.append(f"【字段 {fid}】标签：{label_by_id.get(fid, fid)}\n{lines}")
        parts.append("")
    user_msg = "\n".join(parts).strip()

    parsed: dict | None = None
    last_detail = ""
    for attempt in range(AI_MAX_RETRIES + 1):
        hint = (
            "\n\n【上一次输出不是合法的分析 JSON，请严格按照约定结构重新输出完整 JSON。】"
            if attempt > 0
            else ""
        )
        try:
            content = _call_chat(
                [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_msg + hint},
                ]
            )
        except HTTPException as exc:
            last_detail = exc.detail if isinstance(exc.detail, str) else "AI 服务调用失败"
            continue
        parsed = _parse_analysis_result(content, target_ids, label_by_id)
        if parsed is not None:
            break
        last_detail = "AI 返回的不是有效的分析 JSON"
    if parsed is None:
        raise HTTPException(status_code=502, detail=f"AI 分析暂不可用，请稍后重试（{last_detail}）")

    return {
        "field_analyses": parsed["field_analyses"],
        "overall_summary": parsed["overall_summary"],
        "analyzed_count": analyzed_count,
        "skipped_fields": skipped_fields,
    }


def _parse_analysis_result(
    raw: str,
    expected_field_ids: list[str],
    label_by_id: dict[str, str],
) -> dict | None:
    """解析并校验 AI 输出的分析 JSON；非法/结构不符返回 None（调用方回退重试）。

    - field_analyses 必须是数组且每项结构完整；field_id 以本次请求的目标字段为准
      （LLM 多编的字段丢弃，label 一律以表单定义为准，防臆造）；
    - sentiment 三个数值非负化取整；keywords ≤ 8、categories ≤ 5 截断且仅保留非空字符串。
    """
    try:
        data: Any = json.loads(_strip_code_fence(raw))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None

    raw_items = data.get("field_analyses")
    if not isinstance(raw_items, list):
        return None
    summary = data.get("overall_summary")
    if not isinstance(summary, str) or not summary.strip():
        return None

    allowed = set(expected_field_ids)
    analyses: list[dict] = []
    for item in raw_items:
        if not isinstance(item, dict):
            return None
        fid = item.get("field_id")
        if not isinstance(fid, str) or fid not in allowed:
            continue  # 编造/无关字段直接丢弃
        sentiment_raw = item.get("sentiment")
        if not isinstance(sentiment_raw, dict):
            return None
        sentiment: dict[str, int] = {}
        for key in ("positive", "neutral", "negative"):
            val = sentiment_raw.get(key)
            if isinstance(val, bool) or not isinstance(val, (int, float)) or val < 0:
                sentiment[key] = 0
            else:
                sentiment[key] = int(val)

        def _clean_list(value: Any, limit: int) -> list[str]:
            if not isinstance(value, list):
                return []
            out: list[str] = []
            for v in value:
                if isinstance(v, str) and v.strip():
                    out.append(v.strip())
                if len(out) >= limit:
                    break
            return out

        analyses.append(
            {
                "field_id": fid,
                "label": label_by_id.get(fid, fid),
                "sentiment": sentiment,
                "keywords": _clean_list(item.get("keywords"), 8),
                "categories": _clean_list(item.get("categories"), 5),
            }
        )

    if not analyses:
        return None
    return {"field_analyses": analyses, "overall_summary": summary.strip()}


# ===========================================================================
# P10-5：AI 总结报告 — 本地统计底稿 + LLM 叙事层（文字+图表描述）
# ===========================================================================

# 报告统计窗口：days 缺省值与合法范围（越界 400）
REPORT_DEFAULT_DAYS = 30
REPORT_MIN_DAYS = 1
REPORT_MAX_DAYS = 365
# 统计底稿最多纳入的回复条数（按最新优先截断）
MAX_REPORT_RESPONSES = 1000

REPORT_SYSTEM_PROMPT = """你是 DataSail 数帆平台的表单数据分析师，需要基于给定的本地统计摘要撰写一份中文总结报告。
统计数据包括：总回复数、每日回复趋势（图表描述素材）、各字段答案分布 top3、文本类字段的高频词。

你的任务是输出一个 JSON 对象：
{"title": "报告标题", "summary": "执行摘要（中文 80-200 字）",
 "highlights": ["发现1", ...最多6条], "field_insights": [{"field_id": "...", "label": "...", "insight": "该字段的洞察，不超过60字"}],
 "recommendations": ["建议1", ...最多5条]}

硬性约束：
1. 只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字；
2. title 为简短报告标题；summary 为 80-200 字执行摘要，点出总量、趋势形态与最值得注意的信号；
3. highlights 是从统计数据中提炼的关键发现（每条一句话，可引用具体数字），最多 6 条；
4. field_insights 只针对用户给出的字段列表，field_id 原样使用提供的值，insight 不超过 60 字；
5. recommendations 是可执行的行动建议，最多 5 条；
6. 数字必须来自给定统计，不要臆造数据。"""


class ResponseAiReportRequest(BaseModel):
    """AI 总结报告入参：可选回溯天数（缺省 30 天）。"""

    days: int = Field(
        default=REPORT_DEFAULT_DAYS,
        ge=REPORT_MIN_DAYS,
        le=REPORT_MAX_DAYS,
        description="统计回溯天数（1..365）",
    )


def _format_value(value: Any) -> str:
    """把答案值转成可读字符串（list 用「、」拼接，其余 str()）。"""
    if isinstance(value, list):
        return "、".join(str(v) for v in value)
    return str(value)


def compute_report_stats(responses: list[FormResponse], fields: list[dict]) -> dict:
    """P10-5 本地统计底稿纯函数（不触 DB / LLM，可独立单测）。

    入参：
      responses: FormResponse ORM 对象列表（已过滤删除/归档，时间窗已应用）；
      fields: 表单 definition.fields 列表 [{id,type,label,options?,config?}]。

    返回结构：
      {total_responses, text_responses_count, daily_trend: {date: count},
       fields: {field_id: {type,label,total_answers,distribution:{value:count},
                           top3:[{value,count}],numeric_summary?}}}
      - 仅统计有答案的回复（answers 里出现该字段且非空）；distribution 键为选项
        label（无 options 的类型用答案原值）；number/rating/money 附 numeric_summary；
    """
    props: dict[str, dict] = {}
    for f in fields or []:
        fid = f.get("id")
        if not fid or not isinstance(fid, str):
            continue
        entry: dict = {"type": f.get("type"), "label": f.get("label") or fid, "total_answers": 0}
        if f.get("type") in ("select", "radio", "multiselect"):
            # 选项定义在 config.options（[{value,label}]，与 form_public/form_analytics 同口径）；
            # 答案存 value，统计时映射为 label 展示
            opts = (f.get("config") or {}).get("options")
            if isinstance(opts, list):
                value_to_label = {
                    str(o.get("value", o.get("label"))): str(o.get("label", o.get("value")))
                    for o in opts
                    if isinstance(o, dict) and o.get("value") is not None
                }
                entry["value_to_label"] = value_to_label
                entry["options"] = list(value_to_label.values())
        props[fid] = entry

    trend: dict[str, int] = {}
    total_text = 0

    for r in responses or []:
        created = r.created_at
        day = (
            created.strftime("%Y-%m-%d")
            if isinstance(created, datetime) and created.tzinfo is None
            else created.astimezone(timezone.utc).strftime("%Y-%m-%d")
            if isinstance(created, datetime)
            else str(created)[:10]
        )
        trend[day] = trend.get(day, 0) + 1

        answers = r.answers or {}
        for fid, prop in props.items():
            val = answers.get(fid)
            if val is None or val == "" or val == []:
                continue
            if isinstance(val, list):
                items = [_format_value(v) for v in val]
            elif isinstance(val, str):
                text = val.strip()
                if not text or text == "[ENCRYPTED]":
                    continue
                items = [text]
            else:
                items = [_format_value(val)]
            # select/radio/multiselect：value → label 展示映射
            v2l = prop.get("value_to_label")
            if v2l:
                items = [v2l.get(item, item) for item in items]
            prop["total_answers"] += 1
            dist = prop.setdefault("distribution", {})
            for item in items:
                dist[item] = dist.get(item, 0) + 1
            if prop["type"] in ("number", "rating", "money"):
                nums = []
                for item in items:
                    try:
                        nums.append(float(item))
                    except ValueError:
                        pass
                if nums:
                    summary = prop.get("numeric_summary") or {"min": nums[0], "max": nums[0], "sum": 0.0, "count": 0}
                    summary["min"] = min(summary["min"], *nums)
                    summary["max"] = max(summary["max"], *nums)
                    summary["sum"] += sum(nums)
                    summary["count"] += len(nums)
                    prop["numeric_summary"] = summary
            if prop["type"] in TEXT_FIELD_TYPES:
                total_text += len(items)

    # 组装输出：top3 + 均值化数字摘要
    out_fields: dict[str, dict] = {}
    for fid, prop in props.items():
        dist = prop.pop("distribution", {})
        top3 = sorted(dist.items(), key=lambda kv: kv[1], reverse=True)[:3]
        prop["top3"] = [{"value": k, "count": c} for k, c in top3]
        summary = prop.pop("numeric_summary", None)
        if summary is not None and summary["count"]:
            prop["avg"] = round(summary["sum"] / summary["count"], 2)
            prop["min"] = summary["min"]
            prop["max"] = summary["max"]
        out_fields[fid] = prop

    return {
        "total_responses": len(responses or []),
        "text_responses_count": total_text,
        "daily_trend": dict(sorted(trend.items())),
        "fields": out_fields,
    }


def _build_stats_digest(form_title: str, stats: dict) -> str:
    """把本地统计压缩成喂 LLM 的文本底稿。"""
    lines = [f"表单标题：{form_title}", "", f"统计范围总回复数：{stats['total_responses']}"]

    trend: dict[str, int] = stats["daily_trend"]
    if trend:
        days_sorted = sorted(trend.keys())
        peak_day = max(days_sorted, key=lambda d: trend[d])
        lines.append(
            f"每日趋势（共 {len(days_sorted)} 天有数据，首日 {days_sorted[0]}，末日 {days_sorted[-1]}）："
        )
        for d in days_sorted:
            lines.append(f"- {d}: {trend[d]} 条")
        lines.append(f"峰值日：{peak_day}（{trend[peak_day]} 条）")
    else:
        lines.append("每日趋势：所选范围内无回复。")

    lines.append("")
    for fid, prop in stats["fields"].items():
        head = f"【字段 {fid}】标签：{prop['label']}（类型 {prop['type']}，{prop['total_answers']} 条有效答案）"
        parts = [head]
        if prop.get("options"):
            parts.append(f"候选选项：{'、'.join(prop['options'])}")
        if prop.get("avg") is not None:
            parts.append(f"数值摘要：均值 {prop['avg']}，最小 {prop['min']}，最大 {prop['max']}")
        if prop.get("top3"):
            tops = "；".join(f"{item['value']}（{item['count']} 次）" for item in prop["top3"])
            parts.append(f"分布 top3：{tops}")
        lines.extend(parts)
        lines.append("")

    lines.append(f"文本类字段累计有效文本数：{stats['text_responses_count']}")
    return "\n".join(lines).strip()


def _parse_narrative(raw: str) -> dict | None:
    """解析并校验 AI 输出的叙事 JSON；非法/结构不符返回 None（调用方重试）。"""
    try:
        data: Any = json.loads(_strip_code_fence(raw))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None

    def _clean_str_list(value: Any, limit: int) -> list[str]:
        if not isinstance(value, list):
            return []
        out: list[str] = []
        for v in value:
            if isinstance(v, str) and v.strip():
                out.append(v.strip())
            if len(out) >= limit:
                break
        return out

    title = data.get("title")
    summary = data.get("summary")
    if not isinstance(title, str) or not title.strip():
        return None
    if not isinstance(summary, str) or not summary.strip():
        return None
    highlights = data.get("highlights")
    insights_raw = data.get("field_insights")
    recommendations = data.get("recommendations")
    if not isinstance(insights_raw, list):
        return None

    insights: list[dict] = []
    for item in insights_raw[:20]:
        if not isinstance(item, dict):
            continue
        fid = item.get("field_id")
        insight = item.get("insight")
        if isinstance(fid, str) and isinstance(insight, str) and fid and insight.strip():
            insights.append({"field_id": fid, "label": str(item.get("label") or fid), "insight": insight.strip()})

    return {
        "title": title.strip(),
        "summary": summary.strip(),
        "highlights": _clean_str_list(highlights, 6),
        "field_insights": insights,
        "recommendations": _clean_str_list(recommendations, 5),
    }


@router.post("/{form_id}/responses/ai-report")
def ai_generate_report(
    form_id: int,
    body: ResponseAiReportRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """AI 自动生成回复分析总结报告（本地统计必跑 + LLM 叙事尽力而为）。

    - 无 AI_API_KEY → 501；days 越界由 pydantic 校验 → 422/400 档；
    - 取近 N 天全部回复（排除已删/归档，上限 MAX_REPORT_RESPONSES）跑本地统计，
      敏感字段口径与 ai-analysis 相同（admin 解密 / 非 admin 遮蔽后视为空）；
    - LLM 失败重试 1 次，仍失败 → 降级返回 stats + narrative:null + degraded:true
      （友好文案 degraded_reason），本地统计骨架照常可用；
    - 报告即时生成不落库。
    """
    if not settings.ai_api_key:
        raise HTTPException(status_code=501, detail="AI 未配置：请在 .env 设置 AI_API_KEY 后重启")

    form = get_owned_or_404(db, Form, form_id, user)
    fields_def = (form.definition or {}).get("fields") or []

    cutoff = datetime.now(timezone.utc) - timedelta(days=body.days)
    query = (
        db.query(FormResponse)
        .filter(
            FormResponse.form_id == form.id,
            FormResponse.deleted_at.is_(None),
            FormResponse.archived_at.is_(None),
            FormResponse.created_at >= cutoff,
        )
        .order_by(FormResponse.created_at.desc(), FormResponse.id.desc())
    )
    total_in_window = query.count()
    responses = query.limit(MAX_REPORT_RESPONSES).all()

    # 敏感字段与回复列表同口径：admin 解密参与统计，非 admin 遮蔽
    display_responses: list[FormResponse] = []
    for r in responses:
        if user.is_admin:
            r.answers = decrypt_dict_answers(r.answers or {}, fields_def)
        else:
            r.answers = mask_dict_answers(r.answers or {}, fields_def)
        display_responses.append(r)

    stats = compute_report_stats(display_responses, fields_def)
    generated_at = datetime.now(timezone.utc).isoformat()

    narrative: dict | None = None
    last_detail = ""
    digest = _build_stats_digest(form.title or form.name, stats)
    for attempt in range(AI_MAX_RETRIES + 1):
        hint = (
            "\n\n【上一次输出不是合法的报告 JSON，请严格按照约定结构重新输出完整 JSON。】"
            if attempt > 0
            else ""
        )
        try:
            content = _call_chat(
                [
                    {"role": "system", "content": REPORT_SYSTEM_PROMPT},
                    {"role": "user", "content": digest + hint},
                ]
            )
        except HTTPException as exc:
            last_detail = exc.detail if isinstance(exc.detail, str) else "AI 服务调用失败"
            continue
        parsed = _parse_narrative(content)
        if parsed is not None:
            narrative = parsed
            break
        last_detail = "AI 返回的不是有效的报告 JSON"

    result = {
        "form_id": form.id,
        "range_days": body.days,
        "responses_in_window": total_in_window,
        "stats": stats,
        "narrative": narrative,
        "degraded": narrative is None,
        "generated_at": generated_at,
    }
    if narrative is None:
        result["degraded_reason"] = f"AI 叙事暂不可用，仅展示本地统计（{last_detail}）"
    return result
