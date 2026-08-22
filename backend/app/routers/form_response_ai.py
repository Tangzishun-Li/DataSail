"""P10-2：AI 回复分析 — 对文本回复做情感分析/关键词提取/分类。

- POST /api/forms/{form_id}/responses/ai-analysis；
- 入参 {response_ids?: list[int]（空=最近 50 条）, field_ids?: list[str]（空=全部文本类字段）}；
- 仅 text/textarea 答案参与分析；单次最多 200 条回复，每段文本截断 500 字符，超限 400；
- LLM 复用 .ai 的 _call_chat/_strip_code_fence（同一 OpenAI 兼容配置）；
  System prompt 要求输出一个 JSON：{"field_analyses":[{field_id,label,sentiment,
  keywords≤8,categories≤5}], "overall_summary":"中文 80-300 字"}；
- LLM 失败/非法 JSON 回退重试 1 次，仍失败 502 友好文案（不打断式降级，对齐 explain-error 模式）；
- 未配置 AI_API_KEY → 501（文案与 generate-flow 对齐，前端据此隐藏入口）。

配置来自 .env：AI_BASE_URL / AI_API_KEY / AI_MODEL（复用 app/config.py Settings）。
"""
from __future__ import annotations

import json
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
        responses = query.order_by(FormResponse.created_at.desc()).limit(DEFAULT_RECENT).all()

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
