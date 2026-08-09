"""S2 运行详情快照：入参脱敏 + 输出预览（监控增强）。

供开放端口 / 试运行 / 定时任务 / Webhook 在执行路径创建 FlowRun 时使用：

- request_params_snapshot：脱敏后的入参快照；JSON 序列化超过 64KB 时降级为键名摘要。
- output_preview：响应预览（记录型输出取前 10 行 + total；其它形状原样返回，前端 JSON 展示）。

脱敏规则：键名（大小写不敏感，子串匹配）含 password / token / secret / authorization /
api_key 之一 → 该键值替换为「******」。嵌套 dict / list 递归处理，保证敏感键永不原文落库。
"""
from __future__ import annotations

import json
from typing import Any

# 敏感键名子串（小写比对）：命中即整值打码
SENSITIVE_KEY_SUBSTRINGS = ("password", "token", "secret", "authorization", "api_key")
MASK = "******"

# 入参快照 JSON 序列化上限（64KB，UTF-8 字节数）
MAX_PARAMS_JSON_BYTES = 64 * 1024

# 输出预览行数
PREVIEW_ROWS = 10


def is_sensitive_key(key: str) -> bool:
    """键名是否敏感：大小写不敏感、子串匹配。"""
    low = key.lower()
    return any(s in low for s in SENSITIVE_KEY_SUBSTRINGS)


def mask_params(params: Any) -> Any:
    """递归脱敏：键名命中敏感子串 → 值替换为 ******；普通键原样保留。"""
    if isinstance(params, dict):
        return {k: (MASK if is_sensitive_key(k) else mask_params(v)) for k, v in params.items()}
    if isinstance(params, list):
        return [mask_params(v) for v in params]
    return params


def request_params_snapshot(params: dict | None) -> dict | None:
    """脱敏后的入参快照；无参数返回 None（与「无参运行」兼容）。

    JSON 序列化超 64KB 时降级为 {__truncated__: True, keys: [...]}，避免大参数撑爆元数据库。
    """
    if not params:
        return None
    masked = mask_params(params)
    text = json.dumps(masked, ensure_ascii=False)
    if len(text.encode("utf-8")) <= MAX_PARAMS_JSON_BYTES:
        return masked
    return {"__truncated__": True, "keys": sorted(masked.keys())}


def output_preview(output: Any, limit: int = PREVIEW_ROWS) -> Any:
    """响应预览：记录型输出（裸 list 或 {records, ...}）取前 limit 行 + total；其它形状原样返回。"""
    if isinstance(output, list):
        return {"records": output[:limit], "total": len(output)}
    if isinstance(output, dict) and isinstance(output.get("records"), list):
        return {"records": output["records"][:limit], "total": len(output["records"]), "wrapped": True}
    return output
