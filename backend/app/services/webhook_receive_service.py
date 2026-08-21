"""第三方表单 Webhook 入站解析器（Run65 P7-2）。

支持 Typeform / JotForm / Tally 三种平台 payload，各自解析为统一中间格式：
    {answers: {external_field_id: value}, respondent_ip, created_at}

调用方（form_webhook_receive 路由）拿到 answers 后按映射配置的
field_mapping（{external_field_id: dataSail_field_id}）转换为 DataSail
answers JSON（{field_id: value}，与 form_public 提交口径一致）。

参考 docs/iterations/run65-form-collection/research-form-builder-comparison.md
第三节各平台 Webhook payload 格式。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


# ---------------------------------------------------------------------------
# 统一输出结构
# ---------------------------------------------------------------------------

def _empty_result() -> dict[str, Any]:
    return {"answers": {}, "respondent_ip": "", "created_at": None}


def _parse_created_at(raw: Any) -> str | None:
    """尽力把各平台时间字段转成 ISO 字符串；失败返回 None（落库用当前时间）。"""
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Typeform 解析器
# ---------------------------------------------------------------------------
# payload 结构（form_response 事件）:
# {
#   "event_type": "form_response",
#   "form_response": {
#     "form_id": "abc123",
#     "submitted_at": "2026-08-21T08:00:00Z",
#     "answers": [
#       {"field": {"id": "f1", "type": "text"}, "type": "text", "text": "张三"},
#       {"field": {"id": "f2"}, "type": "number", "number": 5},
#       {"field": {"id": "f3"}, "type": "choice", "choice": {"label": "选项A"}},
#       {"field": {"id": "f4"}, "type": "choices", "choices": {"labels": ["A","B"]}},
#     ]
#   }
# }

def _parse_typeform(payload: dict[str, Any]) -> dict[str, Any]:
    """解析 Typeform form_response payload。"""
    form_response = payload.get("form_response")
    if not isinstance(form_response, dict):
        raise ValueError("Typeform payload 缺少 form_response 字段")

    answers_list = form_response.get("answers", [])
    if not isinstance(answers_list, list):
        raise ValueError("Typeform form_response.answers 不是数组")

    result = _empty_result()
    for ans in answers_list:
        if not isinstance(ans, dict):
            continue
        field = ans.get("field") or {}
        field_id = field.get("id", "")
        if not field_id:
            continue
        value = _extract_typeform_value(ans, ans.get("type", ""))
        if value is not None:
            result["answers"][field_id] = value
    result["created_at"] = _parse_created_at(form_response.get("submitted_at"))
    return result


def _extract_typeform_value(ans: dict[str, Any], ans_type: str) -> Any:
    """从 Typeform answer 对象按类型提取值；未知类型做通用兜底。"""
    if ans_type == "choice":
        choice = ans.get("choice") or {}
        other = choice.get("other")
        if other:
            return other
        return choice.get("label", "")
    if ans_type == "choices":
        choices = ans.get("choices") or {}
        return choices.get("labels", [])
    # text/email/number/boolean/date/url/phone_number/file_url 及未知类型：
    # 直接按键名取，取不到再通用兜底
    direct = ans.get(ans_type)
    if direct is not None and not isinstance(direct, (dict, list)):
        return direct
    for key in ("text", "email", "number", "boolean", "date", "url",
                "phone_number", "file_url"):
        if key in ans:
            val = ans[key]
            if isinstance(val, dict):
                return val.get("label", val.get("other", str(val)))
            return val
    return None


# ---------------------------------------------------------------------------
# JotForm 解析器
# ---------------------------------------------------------------------------
# JotForm Webhook POST body 为扁平 KV（rawRequest 或顶层）:
# {"rawRequest": {"q3_name": "张三", "q4_email[]": ["a@b.com"], ...}}
# 或 {"q3_name": "张三", ...}
# 键格式 Q{数字}_{名称} / q{数字}_{名称} / 纯 {数字}；取 _ 后的名称做 external id，
# 无名称的纯数字键保留原键（映射表里用原键配置）。

def _parse_jotform(payload: dict[str, Any]) -> dict[str, Any]:
    """解析 JotForm Webhook payload（扁平 KV）。"""
    raw = payload.get("rawRequest")
    if raw is None:
        raw = {k: v for k, v in payload.items() if k not in ("formID", "submissionID",
                                                             "formTitle", "ip", "apiKey")}
    if not isinstance(raw, dict):
        raise ValueError("JotForm payload rawRequest 不是对象")

    result = _empty_result()
    for key, value in raw.items():
        field_id = key
        low = key.lower()
        if low.startswith("q"):
            body = key[1:]
            num, sep, name = body.partition("_")
            if num.isdigit():
                field_id = name if (sep and name) else num
        value = _normalize_jotform_value(value)
        if value is not None:
            result["answers"][field_id] = value
    result["respondent_ip"] = str(payload.get("ip", "") or "")
    result["created_at"] = _parse_created_at(payload.get("createdAt") or payload.get("created_at"))
    return result


def _normalize_jotform_value(value: Any) -> Any:
    """JotForm 值标准化：list → 过滤空值；dict → 取 answer/text；其余原样。"""
    if isinstance(value, list):
        return [v for v in value if v not in ("", None)]
    if isinstance(value, dict):
        return value.get("answer", value.get("text", str(value)))
    return value


# ---------------------------------------------------------------------------
# Tally 解析器
# ---------------------------------------------------------------------------
# payload 结构（form_response 事件）:
# {
#   "eventType": "form_response",
#   "createdAt": "...",
#   "data": {
#     "formId": "form_x", "responseId": "resp_x",
#     "answers": [
#       {"questionId": "q1", "type": "TEXT", "value": "张三"},
#       {"questionId": "q2", "type": "MULTI_SELECT", "value": ["A","B"]},
#     ]
#   }
# }

def _parse_tally(payload: dict[str, Any]) -> dict[str, Any]:
    """解析 Tally form_response payload。"""
    data = payload.get("data")
    if data is None:
        data = payload
    if not isinstance(data, dict):
        raise ValueError("Tally payload data 不是对象")

    answers_list = data.get("answers")
    if answers_list is None:
        answers_list = data.get("fields")
    if not isinstance(answers_list, list):
        raise ValueError("Tally payload answers/fields 不是数组")

    result = _empty_result()
    for field in answers_list:
        if not isinstance(field, dict):
            continue
        question_id = field.get("questionId") or field.get("key", "")
        if not question_id:
            continue
        value = _extract_tally_value(field)
        if value is not None:
            result["answers"][question_id] = value
    result["created_at"] = _parse_created_at(
        data.get("createdAt") or payload.get("createdAt")
    )
    return result


def _extract_tally_value(field: dict[str, Any]) -> Any:
    """Tally 值提取：value 原样为主；SELECT 单选取 option/label。"""
    raw_value = field.get("value")
    if raw_value is None:
        return None
    field_type = str(field.get("type", ""))
    if field_type in ("SELECT", "OPTION_SELECT") and isinstance(raw_value, dict):
        return raw_value.get("option") or raw_value.get("label") or str(raw_value)
    if field_type == "CHECKBOXES" and isinstance(raw_value, list):
        return raw_value
    if field_type == "BOOLEAN":
        return bool(raw_value)
    if field_type in ("NUMBER", "RATING"):
        try:
            return float(raw_value)
        except (ValueError, TypeError):
            return raw_value
    if isinstance(raw_value, list):
        # MULTI_SELECT 等：列表原样
        return raw_value
    if isinstance(raw_value, dict):
        return raw_value.get("option") or raw_value.get("label") or str(raw_value)
    return raw_value


# ---------------------------------------------------------------------------
# 解析器注册 + 字段映射
# ---------------------------------------------------------------------------

PARSERS = {
    "typeform": _parse_typeform,
    "jotform": _parse_jotform,
    "tally": _parse_tally,
}

SUPPORTED_PLATFORMS = tuple(PARSERS.keys())


def parse_payload(platform: str, payload: dict[str, Any]) -> dict[str, Any]:
    """按平台解析 payload → 统一格式 {answers, respondent_ip, created_at}。

    Raises ValueError：未知平台或 payload 结构不符合预期。
    """
    parser = PARSERS.get(platform)
    if parser is None:
        raise ValueError(f"不支持的 webhook 平台: {platform}")
    return parser(payload)


def apply_field_mapping(
    parsed: dict[str, Any], field_mapping: dict[str, str]
) -> dict[str, Any]:
    """把解析结果的 external field id 按映射表转为 DataSail field id。

    - 映射表为空 → 原样保留 external id（前端可见原始键，便于补配置）。
    - external id 不在映射表 → 保留原键（不丢数据）。
    - 返回新 dict，不修改入参。
    """
    answers: dict[str, Any] = parsed.get("answers", {})
    if not field_mapping:
        return {**parsed, "answers": dict(answers)}
    mapped: dict[str, Any] = {}
    for ext_id, value in answers.items():
        mapped[field_mapping.get(ext_id, ext_id)] = value
    return {**parsed, "answers": mapped}
