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

# M4 节点级输出快照：单节点预览行数（与 output_preview 同量级）与全量 JSON 字节上限。
# 超限时逐节点降级行数，仍超则丢弃 records 只留行数/字段摘要（避免大结果集撑库）。
NODE_PREVIEW_ROWS = 10
NODE_PREVIEW_ROWS_MIN = 3
MAX_NODE_OUTPUTS_JSON_BYTES = 64 * 1024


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
    """响应预览：记录型输出（裸 list 或 {records, ...}）取前 limit 行 + total；其它形状原样返回。

    Run40-E：输出节点 dict 若带 _masked_columns（脱敏列清单），预览同样透传
    （运行详情预览表据此显示列头 🔒 已脱敏提示）。
    """
    if isinstance(output, list):
        return {"records": output[:limit], "total": len(output)}
    if isinstance(output, dict) and isinstance(output.get("records"), list):
        preview: dict[str, Any] = {"records": output["records"][:limit], "total": len(output["records"]), "wrapped": True}
        if output.get("_masked_columns"):
            preview["_masked_columns"] = output["_masked_columns"]
        return preview
    return output


def _json_bytes(obj: Any) -> int:
    """JSON 序列化字节数（UTF-8）。不可序列化时视为超限（走截断降级，不让运行报错）。"""
    try:
        return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))
    except TypeError:
        return MAX_NODE_OUTPUTS_JSON_BYTES + 1


def node_preview(result: Any, nid: str, records: list[dict]) -> dict:
    """调试与运行记录共用展示副本。输出帧已打码，其他帧只在此处对命中列打码。"""
    columns = getattr(result, "node_masks", {}).get(nid, [])
    if columns and nid not in getattr(result, "masked_frames", ()):
        from .engine.nodes.outputs import apply_mask

        records = apply_mask(records, set(columns))
    return {"records": records, "_masked_columns": columns}


def node_outputs_snapshot(result: Any) -> dict | None:
    """RunResult → 节点级输出摘要（M4：全量运行落库，用于定位失败节点）。

    与试运行面板同形状（schema/records/cached/_truncated/warning/mocked），另附：
    - row_count：该节点实际总行数（records 只是预览前 N 行）；
    - status / error：该节点执行状态与错误信息（失败节点无输出帧也进快照，方便
      排查「定时/Webhook 运行挂在哪」）。

    防撑库：每节点 records 只留前 NODE_PREVIEW_ROWS 行；全量 JSON 超
    MAX_NODE_OUTPUTS_JSON_BYTES 时逐节点降级到 NODE_PREVIEW_ROWS_MIN 行，
    仍超则丢弃全部 records 只留行数/字段摘要，并标记顶层 __records_dropped__。
    无任何节点输出时返回 None（与老数据 null 语义一致）。
    """
    node_outputs = getattr(result, "node_outputs", None) or {}
    snapshot: dict[str, Any] = {
        nid: {
            "schema": [c.model_dump() for c in df.schema],
            **node_preview(result, nid, df.records[:NODE_PREVIEW_ROWS]),
            "row_count": len(df.records),
            "cached": bool(getattr(result, "node_cached", {}).get(nid, False)),
            "_truncated": df.truncated,
            "warning": df.warning,
            "mocked": bool(getattr(result, "node_mocked", {}).get(nid, False)),
            "status": getattr(result, "node_status", {}).get(nid, "ok"),
            "error": getattr(result, "node_errors", {}).get(nid, ""),
            # Run60-F：HTTP 响应元数据透出——仅非 None 时写入快照（避免膨胀非 HTTP 节点）
            **(
                {
                    "http_status": df.http_status,
                    "http_headers": df.http_headers,
                    "http_elapsed_ms": df.http_elapsed_ms,
                }
                if df.http_status is not None
                else {}
            ),
        }
        for nid, df in node_outputs.items()
    }
    # 失败节点也进快照（引擎只把成功帧放进 node_outputs，失败节点信息在 status/errors 里）
    for nid, st in (getattr(result, "node_status", {}) or {}).items():
        if nid not in snapshot and st == "error":
            snapshot[nid] = {
                "schema": [],
                "records": [],
                "row_count": 0,
                "cached": False,
                "_truncated": False,
                "warning": "",
                "mocked": False,
                "status": "error",
                "error": (getattr(result, "node_errors", {}) or {}).get(nid, ""),
            }
    if not snapshot:
        return None
    if _json_bytes(snapshot) > MAX_NODE_OUTPUTS_JSON_BYTES:
        reduced = {nid: {**v, "records": v["records"][:NODE_PREVIEW_ROWS_MIN]} for nid, v in snapshot.items()}
        if _json_bytes(reduced) <= MAX_NODE_OUTPUTS_JSON_BYTES:
            snapshot = reduced
        else:
            snapshot = {
                "__records_dropped__": True,
                **{nid: {**v, "records": []} for nid, v in snapshot.items()},
            }
    return snapshot
