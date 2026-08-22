"""P10-1：AI 生成表单 — 自然语言描述 → 表单 definition JSON。
P10-3：智能推荐字段 — 按表单主题推荐需要的字段。

复用 E4 AI 生成流程的 LLM 基础设施（app/routers/ai.py 的 _call_chat /
_strip_code_fence，OpenAI 兼容 /chat/completions，30s 超时）：

- POST /api/forms/ai/generate 入参 {prompt, form_title?}；system prompt 描述
  表单 definition 结构与 18 种字段类型 + 4 种布局元素（00-架构设计 第三节）；
- 生成结果复用 forms.py 的 _validate_definition 校验（422 失败）；字段 id
  规范化为 f_ 前缀 + 唯一（冲突时重排 f_ai1/f_ai2…）；
- 校验失败带错误清单回退重试 1 次（对齐 ai.py _generate_valid_dsl 模式），
  仍失败则 422 逐条列出；
- POST /api/forms/ai/suggest-fields 入参 {topic, existing_fields?}；输出
  {suggested_fields, tips}，type 白名单过滤（非法丢该条）、同 label 去重、
  ≤12 条；LLM 失败重试 1 次后 200 友好降级 degraded=true（建议性功能，
  降级优于报错，对齐 explain-error 不打断原则）；
- 未配置 AI_API_KEY → 501（与 generate-flow 同口径，前端按 /api/ai/status
  隐藏入口）；
- generate 不直接创建表单：返回 {definition, fields_summary, warnings}，
  前端拿到 definition 后进编辑器让用户确认。

路由注册顺序：main.py 中本 router 必须在 forms.router 之前 include，
避免 /api/forms/{form_id} 动态路由把 "ai" 吞成 form_id。
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..config import settings
from .ai import _call_chat, _strip_code_fence
from .deps import get_current_user
from .forms import _validate_definition

router = APIRouter(prefix="/api/forms/ai", tags=["form-ai"])

FORM_AI_MAX_RETRIES = 1  # 校验失败回退重试次数（共 2 次调用，对齐 ai.py）

# 字段类型菜单（00-架构设计 第三节：18 种输入字段）
FIELD_TYPES = [
    "text", "textarea", "number", "date", "datetime", "select", "multiselect",
    "radio", "checkbox", "email", "rating", "file", "phone", "url", "id_card",
    "address", "signature", "money",
]
# 布局元素（非输入）
LAYOUT_TYPES = ["section", "divider", "description", "hidden"]

SYSTEM_PROMPT = f"""你是 DataSail 数帆低代码平台的表单设计师。用户用中文描述需求，你输出一份可直接使用的表单 definition（JSON）。

definition 结构：
{{"fields": [{{"id": "f_xxx", "type": "...", "label": "字段名称", "placeholder": "占位提示", "description": "辅助说明", "required": true, "config": {{}}, "visible": true, "conditions": []}}], "layout": {{"columns": 1, "submit_text": "提交", "success_message": "感谢您的填写！"}}}}

字段类型（type 只能取以下值）：
输入字段：{", ".join(FIELD_TYPES)}
布局元素（非输入，label 即展示文本）：{", ".join(LAYOUT_TYPES)}

各类型 config 要点：
- text/textarea：{{"max_length": 数字}}（textarea 可加 rows）；number：{{"min": 数字, "max": 数字, "step": 数字}}；
- date/datetime：{{}}（可选 min_date/max_date）；rating：{{"min": 1, "max": 5}}；
- select/multiselect/radio/checkbox：options 必须放在 config 里，形如 {{"options": [{{"label": "选项名", "value": "选项值"}}]}}（value 与 label 可同值）；
- file：{{"accept": "image/*", "max_size_mb": 10, "max_files": 3}}；phone：{{"format": "cn"}}（或 "intl"）；
- url：{{}}；id_card：{{}}；address：{{}}；signature：{{}}；money：{{"currency": "CNY"}}；
- email：{{}}；section：{{}}（分节标题）；divider：{{}}（分隔线）；description：{{"text": "说明文字"}}；hidden：{{"value": "预填值"}}。

规则：
1. fields 非空，每个字段必须有 id/type/label；id 以 f_ 开头且互不相同；
2. 按用户描述选择合适的字段类型与必填性；选项类字段给出合理的中文选项（3-6 个）；
3. layout.columns 通常为 1，信息密集的登记表可用 2；
4. 只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字。"""


class FormAiGenerateRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000, description="中文自然语言描述")
    form_title: str | None = Field(default=None, max_length=256, description="可选：生成表单的标题")


@router.post("/generate")
def generate_form(body: FormAiGenerateRequest, user=Depends(get_current_user)):
    """自然语言 → 校验通过的表单 definition。非法时带错误回退重试 1 次，仍非法则 422 逐条列出。"""
    if not settings.ai_api_key:
        raise HTTPException(status_code=501, detail="AI 未配置：请在 .env 设置 AI_API_KEY 后重启")

    definition, errors, warnings = _generate_valid_definition(body.prompt, body.form_title)
    if definition is None:
        detail = "表单定义校验失败（AI 重试后仍不通过）：\n" + "\n".join(f"- {e}" for e in errors)
        raise HTTPException(status_code=422, detail=detail)

    fields_summary = [
        {"type": f.get("type", ""), "label": f.get("label", "")} for f in definition.get("fields", [])
    ]
    return {
        "definition": definition,
        "fields_summary": fields_summary,
        "warnings": warnings or None,
    }


# ---------- 内部实现 ----------

def _normalize_field_ids(definition: dict) -> list[str]:
    """字段 id 规范化为 f_ 前缀 + 全表唯一；冲突/缺失时重排 f_ai1/f_ai2…

    返回 warnings（发生了重排时提示旧 id → 新 id；同表 conditions 引用按
    同一映射同步重写，条件逻辑不受影响）。
    """
    warnings: list[str] = []
    fields = definition.get("fields")
    if not isinstance(fields, list):
        return warnings

    seen: set[str] = set()
    renamed: list[tuple[str, str]] = []  # (旧 id, 新 id)
    counter = 0

    def _next_id() -> str:
        nonlocal counter
        counter += 1
        return f"f_ai{counter}"

    for f in fields:
        if not isinstance(f, dict):
            continue
        fid = f.get("id")
        if not isinstance(fid, str) or not fid.strip() or fid.strip() in seen:
            new_id = _next_id()
            renamed.append((fid if isinstance(fid, str) else "", new_id))
            f["id"] = new_id
            seen.add(new_id)
        else:
            fid = fid.strip()
            if fid != f.get("id"):
                renamed.append((f.get("id") or "", fid))
            f["id"] = fid
            seen.add(fid)

    if renamed:
        warnings.append(
            "部分字段 id 缺失或重复，已自动重排为 " + "、".join(f"{old or '(空)'} → {new}" for old, new in renamed)
        )
        # conditions 里引用的字段 id 同步重写（旧 id → 新 id）
        id_map = {old: new for old, new in renamed if old}
        for f in fields:
            if not isinstance(f, dict):
                continue
            conds = f.get("conditions")
            if isinstance(conds, list):
                for c in conds:
                    if isinstance(c, dict) and isinstance(c.get("field_id"), str) and c["field_id"] in id_map:
                        c["field_id"] = id_map[c["field_id"]]
    return warnings


def _validate_generated_definition(raw: str) -> tuple[dict | None, list[str], list[str]]:
    """校验 AI 返回的表单 definition：JSON 解析 → 结构 → 复用 forms._validate_definition。

    返回 (definition, errors, warnings)；errors 非空即非法，逐条可读。
    """
    errors: list[str] = []
    warnings: list[str] = []

    try:
        defn = json.loads(_strip_code_fence(raw))
    except json.JSONDecodeError as exc:
        return None, [f"AI 返回的不是有效 JSON（{exc}）"], []

    if not isinstance(defn, dict):
        return None, ["AI 返回的 JSON 顶层必须是对象 { fields, layout }"], []

    fields = defn.get("fields")
    if not isinstance(fields, list) or len(fields) == 0:
        errors.append("definition.fields 必须是非空数组")
        return None, errors, []

    # 字段类型白名单（18 输入 + 4 布局元素）：未知类型直接拒（对齐架构文档字段菜单）
    for i, f in enumerate(fields):
        if isinstance(f, dict):
            ftype = f.get("type")
            if ftype not in FIELD_TYPES and ftype not in LAYOUT_TYPES:
                errors.append(
                    f"definition.fields[{i}] 未知字段类型「{ftype}」，可选：{', '.join(FIELD_TYPES + LAYOUT_TYPES)}"
                )
    if errors:
        return None, errors, []

    # 字段 id 规范化（f_ 前缀 + 唯一）
    warnings.extend(_normalize_field_ids(defn))

    # 复用创建/更新表单的同一校验器（fields 非空 + 每字段 id/type/label）
    try:
        _validate_definition(defn)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        errors.append(detail)
        return None, errors, []

    if not isinstance(defn.get("layout"), dict):
        defn["layout"] = {}

    return defn, [], warnings


def _generate_valid_definition(
    prompt: str, form_title: str | None
) -> tuple[dict | None, list[str], list[str]]:
    """最多 2 次调用（首次 + 校验失败回退 1 次）。返回 (definition, errors, warnings)。"""
    last_errors: list[str] = []
    for attempt in range(FORM_AI_MAX_RETRIES + 1):
        user_msg = f"表单标题：{form_title}\n\n{prompt}" if form_title else prompt
        if last_errors:
            user_msg += (
                "\n\n【上一次输出的 definition 未通过校验，错误如下】\n"
                + "\n".join(f"- {e}" for e in last_errors)
                + "\n请修正后重新输出完整的 definition JSON。"
            )
        content = _call_chat(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ]
        )
        defn, errors, warnings = _validate_generated_definition(content)
        if defn is not None:
            return defn, [], warnings
        last_errors = errors
    return None, last_errors, []


# ---------- P10-3：智能推荐字段 ----------

SUGGEST_MAX_FIELDS = 12          # 推荐结果条数上限（防刷屏）
SUGGEST_REASON_MAX = 40          # 单条 reason 最大长度（字）
SUGGEST_OPTIONS_RANGE = (3, 6)   # select 类 options 数量合法区间

SUGGEST_SYSTEM_PROMPT = f"""你是 DataSail 数帆低代码平台的表单设计顾问。用户给出表单主题（可附已有字段），你推荐还需要的字段。

只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字：
{{"suggested_fields": [{{"type": "...", "label": "字段名称", "required": true, "reason": "≤{SUGGEST_REASON_MAX} 字的推荐理由"}}], "tips": "一句中文整体建议"}}

字段类型（type 只能取以下值）：{", ".join(FIELD_TYPES)}

规则：
1. suggested_fields 推荐 3~12 个字段；与已有字段重复（label 相同）的不要再推荐；
2. 按主题选择合适的类型与必填性；reason 简短说明为什么需要这个字段；
3. select/multiselect/radio/checkbox 类必须带 options: [{{"label": "选项名", "value": "选项值"}}]（value 与 label 可同值），3-6 个选项；其他类型不要 options；
4. tips 是针对整个表单设计的一句中文建议。"""


class SuggestFieldItem(BaseModel):
    type: str = Field(min_length=1)
    label: str = Field(min_length=1)


class FormAiSuggestRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=500, description="表单主题描述")
    existing_fields: list[SuggestFieldItem] = Field(
        default_factory=list, max_length=100, description="编辑器已有字段（同 label 不再推荐）"
    )


@router.post("/suggest-fields")
def suggest_fields(body: FormAiSuggestRequest, user=Depends(get_current_user)):
    """按主题推荐字段：建议性功能，降级优于报错——LLM 失败重试 1 次后返回 200 + degraded。

    校验规则：type 白名单过滤（非法 type 丢弃该条而非 422）；existing_fields 同 label
    去重；结果截断到 ≤12 条。
    """
    if not settings.ai_api_key:
        raise HTTPException(status_code=501, detail="AI 未配置：请在 .env 设置 AI_API_KEY 后重启")

    existing_labels = {f.label.strip() for f in body.existing_fields if f.label.strip()}
    existing_desc = (
        "已有字段（不要重复推荐）：" + "、".join(sorted(existing_labels))
        if existing_labels
        else "暂无已有字段"
    )
    user_msg = f"表单主题：{body.topic}\n{existing_desc}"

    suggestions: list[dict] = []
    tips = ""
    for attempt in range(FORM_AI_MAX_RETRIES + 1):  # 失败回退重试 1 次（对齐 generate）
        try:
            content = _call_chat(
                [
                    {"role": "system", "content": SUGGEST_SYSTEM_PROMPT},
                    {"role": "user", "content": user_msg},
                ]
            )
            parsed = _parse_suggestions(content, existing_labels)
        except HTTPException:
            if attempt >= FORM_AI_MAX_RETRIES:
                break  # 重试后仍失败 → 友好降级，不把 502 抛给用户
            continue
        suggestions, tips = parsed
        break

    if not suggestions and not tips:
        return {
            "suggested_fields": [],
            "tips": "AI 推荐暂时不可用，请稍后再试",
            "degraded": True,
        }
    return {
        "suggested_fields": suggestions,
        "tips": tips or None,
        "degraded": False,
    }


def _parse_suggestions(raw: str, existing_labels: set[str]) -> tuple[list[dict], str]:
    """解析并校验 LLM 输出：JSON 解析 → type 白名单过滤 → label 去重 → 截断 ≤12 条。

    select 类缺/多 options 时丢弃该条（选项类没有选项就没有意义）；其余类型剥掉
    多余 options。返回 (suggested_fields, tips)。
    """
    try:
        data = json.loads(_strip_code_fence(raw))
    except json.JSONDecodeError:
        raise ValueError("not json") from None
    if not isinstance(data, dict):
        raise ValueError("not an object")

    raw_items = data.get("suggested_fields")
    raw_items = raw_items if isinstance(raw_items, list) else []

    out: list[dict] = []
    seen_labels: set[str] = set(existing_labels)  # 已有字段同 label 不再推荐
    lo, hi = SUGGEST_OPTIONS_RANGE
    for item in raw_items:
        if not isinstance(item, dict) or len(out) >= SUGGEST_MAX_FIELDS:
            break
        ftype = item.get("type")
        label = item.get("label")
        if not isinstance(ftype, str) or ftype not in FIELD_TYPES:  # 白名单过滤：非法 type 丢该条
            continue
        if not isinstance(label, str) or not label.strip():
            continue
        label = label.strip()
        if label in seen_labels:
            continue
        reason_raw = item.get("reason")
        reason = reason_raw.strip()[:SUGGEST_REASON_MAX] if isinstance(reason_raw, str) else ""

        field: dict[str, Any] = {
            "type": ftype,
            "label": label,
            "required": bool(item.get("required")),
            "reason": reason,
        }
        if field["type"] in ("select", "multiselect", "radio", "checkbox"):
            opts = item.get("options")
            if not isinstance(opts, list) or not (lo <= len(opts) <= hi):
                continue  # 选项类必须带 3-6 个合法 options，否则丢弃该条
            clean_opts = [
                {"label": str(o.get("label", "")), "value": str(o.get("value", ""))}
                for o in opts
                if isinstance(o, dict)
            ]
            if not (lo <= len(clean_opts) <= hi):
                continue
            field["config"] = {"options": clean_opts}
        out.append(field)
        seen_labels.add(label)

    tips_raw = data.get("tips")
    tips = tips_raw.strip() if isinstance(tips_raw, str) else ""
    return out, tips
