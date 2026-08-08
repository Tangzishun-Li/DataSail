"""运行结果快照与两次运行对比（D2：数据对账 / 监控变化）。

快照（result_snapshot 列，每次运行写入）：
- 结果 ≤ DIFF_LIMIT 行时存全部行（complete=True，可做完整 diff）；
- 超出仅存前 PREVIEW_ROWS 行 + 每列 hash/min/max（complete=False，diff 时仅给汇总）；
- 非列表输出（标量 / 无输出节点）不存快照。

diff 语义（对比上限 1 万行，超出仅给汇总）：
- 找到唯一键列（如 id）时按主键配对 → 新增/删除/修改；
- 无唯一键时按整行值多重集比对 → 只能区分新增/删除（相同值视为未变）。
"""
from __future__ import annotations

import hashlib
import zlib
from typing import Any

# 对比上限：超出仅给汇总（快照也只存前 N 行，不存全量）
DIFF_LIMIT = 10_000
# 超出上限时快照中保留的前 N 行（预览用途，不参与 diff）
PREVIEW_ROWS = 100

# ---------- 快照构建 ----------


def _extract_records(output: Any) -> list[dict] | None:
    """从流程输出提取记录列表，兼容两种形状：裸 list / {records, count}。"""
    if isinstance(output, list):
        return output
    if isinstance(output, dict) and isinstance(output.get("records"), list):
        return output["records"]
    return None


def _col_stats(values: list[Any]) -> dict:
    """单列统计：确定性 hash（跨进程稳定）+ min/max（安全比较，不抛类型错误）。"""
    h = 0
    mn = mx = None
    for v in values:
        h = (h * 31 + zlib.crc32(repr(v).encode("utf-8", "replace"))) & 0xFFFFFFFF
        if v is None:
            continue
        k = _cmp_key(v)
        if mn is None or k < mn:
            mn = k
        if mx is None or k > mx:
            mx = k
    return {
        "hash": f"{h:08x}",
        "min": None if mn is None else mn[1],
        "max": None if mx is None else mx[1],
    }


def _cmp_key(v: Any) -> tuple:
    """排序键：按类型分层，保证跨类型比较不抛异常、数值顺序正确。"""
    if isinstance(v, bool):
        return (1, repr(v))
    if isinstance(v, (int, float)):
        return (2, v)
    if isinstance(v, str):
        return (3, v)
    return (4, repr(v))


def build_snapshot(output: Any) -> dict | None:
    """从流程输出构建结果快照；非列表输出返回 None（不落库）。"""
    records = _extract_records(output)
    if records is None:
        return None
    columns: list[str] = []
    seen: set[str] = set()
    for rec in records:
        for k in rec.keys():
            if k not in seen:
                seen.add(k)
                columns.append(k)
    row_count = len(records)
    complete = row_count <= DIFF_LIMIT
    rows = records if complete else records[:PREVIEW_ROWS]
    col_stats = {c: _col_stats([r.get(c) for r in records]) for c in columns}
    return {
        "columns": columns,
        "row_count": row_count,
        "complete": complete,
        "rows": rows,
        "col_stats": col_stats,
    }


# ---------- diff ----------


def _find_key(columns: list[str], old_rows: list[dict], new_rows: list[dict]) -> str | None:
    """找唯一键列：两遍数据中均无 None 且值互不重复的第一列。"""
    for col in columns:
        ok = True
        for rows in (old_rows, new_rows):
            seen: set[tuple] = set()
            for r in rows:
                v = r.get(col)
                if v is None:
                    ok = False
                    break
                k = _cmp_key(v)
                if k in seen:
                    ok = False
                    break
                seen.add(k)
            if not ok:
                break
        if ok:
            return col
    return None


def _row_id(row: dict, key: str | None) -> tuple:
    """行的配对标识：有主键用主键值，否则用整行规范化值。"""
    if key is not None:
        return (0, _cmp_key(row.get(key)))
    return (1, tuple(sorted((c, _cmp_key(row.get(c))) for c in row)))


def compute_diff(old: dict, new: dict) -> dict:
    """完整 diff（两者快照均 complete）。返回 {summary, rows}。

    配对规则：有唯一主键时按主键配对（可识别修改）；无主键时按整行值
    多重集配对（重复值按数量配平，只能区分新增/删除）。
    """
    columns: list[str] = []
    seen: set[str] = set()
    for c in old.get("columns", []) + new.get("columns", []):
        if c not in seen:
            seen.add(c)
            columns.append(c)
    old_rows: list[dict] = old.get("rows") or []
    new_rows: list[dict] = new.get("rows") or []

    key = _find_key(columns, old_rows, new_rows)

    def rid(r: dict) -> tuple:
        return _row_id(r, key)

    old_counts: dict[tuple, int] = {}
    old_first: dict[tuple, dict] = {}
    for r in old_rows:
        i = rid(r)
        old_counts[i] = old_counts.get(i, 0) + 1
        old_first.setdefault(i, r)
    new_counts: dict[tuple, int] = {}
    for r in new_rows:
        i = rid(r)
        new_counts[i] = new_counts.get(i, 0) + 1

    added = modified = unchanged = removed = 0
    rows: list[dict] = []
    emitted_new: dict[tuple, int] = {}
    for r in new_rows:
        i = rid(r)
        n = emitted_new.get(i, 0)
        if key is not None:
            if i not in old_counts:
                added += 1
                rows.append({"state": "added", "old": None, "new": r})
            elif old_first[i] != r:
                modified += 1
                rows.append({"state": "modified", "old": old_first[i], "new": r})
            else:
                unchanged += 1
                rows.append({"state": "unchanged", "old": None, "new": r})
        else:
            # 多重集：数量配平 —— new 中出现次数不超过 old 的视为未变
            if n < old_counts.get(i, 0):
                unchanged += 1
                rows.append({"state": "unchanged", "old": None, "new": r})
            else:
                added += 1
                rows.append({"state": "added", "old": None, "new": r})
        emitted_new[i] = n + 1

    emitted_old: dict[tuple, int] = {}
    for r in old_rows:
        i = rid(r)
        if key is not None:
            if i in new_counts:
                continue  # 同主键已在 new 侧输出（unchanged/modified）
        elif emitted_old.get(i, 0) < new_counts.get(i, 0):
            emitted_old[i] = emitted_old.get(i, 0) + 1
            continue  # 已被 new 侧配平
        removed += 1
        rows.append({"state": "removed", "old": r, "new": None})

    summary = {
        "old_row_count": old.get("row_count", 0),
        "new_row_count": new.get("row_count", 0),
        "added": added,
        "removed": removed,
        "modified": modified,
        "unchanged": unchanged,
        "columns": columns,
        "key": key,
        "full": True,
        "col_changed": [],
    }
    return {"summary": summary, "rows": rows, "note": None}


def summarize_diff(old: dict, new: dict, note: str) -> dict:
    """汇总式对比（快照缺失 / 超出 1 万行）：行数差异 + 列统计变化，无差异行。"""
    old_stats: dict = old.get("col_stats") or {}
    new_stats: dict = new.get("col_stats") or {}
    col_changed = [
        c for c in new_stats
        if old_stats.get(c, {}).get("hash") != new_stats[c].get("hash")
    ]
    columns: list[str] = []
    seen: set[str] = set()
    for c in old.get("columns", []) + new.get("columns", []):
        if c not in seen:
            seen.add(c)
            columns.append(c)
    summary = {
        "old_row_count": old.get("row_count", 0),
        "new_row_count": new.get("row_count", 0),
        "added": None,
        "removed": None,
        "modified": None,
        "unchanged": None,
        "columns": columns,
        "key": None,
        "full": False,
        "col_changed": col_changed,
    }
    return {"summary": summary, "rows": [], "note": note}


def compare_snapshots(old: dict | None, new: dict | None) -> dict:
    """两次运行的对比入口：两者快照齐全且 complete → 完整 diff，否则汇总。"""
    if old is None or new is None:
        note = "运行结果快照不完整（该运行可能失败、被限流或无结果输出），无法对比差异行，仅提供行数信息"
        return summarize_diff(old or {}, new or {}, note)
    if not (old.get("complete") and new.get("complete")):
        note = "结果超过 1 万行，超出对比上限：仅提供汇总（行数差异 + 每列 hash/min/max 变化）"
        return summarize_diff(old, new, note)
    return compute_diff(old, new)


def snapshot_fingerprint(snap: dict | None) -> str:
    """快照整体指纹（可选项：未来用于快速判断两次运行结果是否相同）。"""
    if snap is None:
        return ""
    return hashlib.md5(
        repr(snap.get("col_stats")).encode("utf-8", "replace")
    ).hexdigest()[:16]
