"""结果导出共享工具：records / 快照 → CSV 文本 / xlsx 字节（openpyxl，零新依赖）。

三处导出（runs.py 运行导出、open.py 开放端口、shares.py 分享运行）共用同一单元格口径，
与既有 CSV 完全一致（_export_cell / _csv_cell 的语义）：
- None → 空串
- dict / list → JSON 文本（ensure_ascii=False，中文正常）
- 其余保持原生类型（xlsx 中数字仍是数字、布尔仍是布尔）

xlsx 统一：单 sheet「结果」，首行表头加粗；内容纯数据（meta 走响应头，与 CSV 一致）。
"""
from __future__ import annotations

import io
import json
from datetime import date, datetime, time, timedelta
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# 单 sheet 名称：结果（中文 sheet 名 Excel/WPS 均兼容）
SHEET_NAME = "结果"
_HEADER_FONT = Font(bold=True)

# openpyxl 原生支持的单元格类型；其余类型（bytes/Decimal/枚举等）转 JSON 文本兜底
_XLSX_NATIVE = (str, int, float, bool, datetime, date, time, timedelta)


def cell_value(v: Any) -> Any:
    """单元格口径：None → 空串；dict/list → JSON 文本；其余原样返回。"""
    if v is None:
        return ""
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return v


def records_to_csv(records: list[dict]) -> str:
    """records（list[dict]）→ CSV 文本（不含 BOM，调用方按需加）。列按记录中首次出现顺序收集。"""
    import csv

    fields: list[str] = []
    for rec in records:
        for k in rec.keys():
            if k not in fields:
                fields.append(k)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(fields)
    for rec in records:
        w.writerow([cell_value(rec.get(f)) for f in fields])
    return buf.getvalue()


def records_to_xlsx(records: list[dict]) -> bytes:
    """records（list[dict]）→ xlsx 字节：单 sheet「结果」，表头行加粗，列按首次出现顺序收集。"""
    fields: list[str] = []
    for rec in records:
        for k in rec.keys():
            if k not in fields:
                fields.append(k)
    return _build_xlsx(fields, records)


def snapshot_to_xlsx(snap: dict) -> bytes:
    """运行快照（{rows, columns}）→ xlsx 字节：列以快照 columns 为准（与 CSV 导出同口径）。"""
    return _build_xlsx(snap.get("columns") or [], snap.get("rows") or [])


def _build_xlsx(fields: list[str], rows: list[dict]) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None  # 新建工作簿必有默认 sheet
    ws.title = SHEET_NAME
    ws.append(fields)
    for c in ws[1]:
        c.font = _HEADER_FONT
    for rec in rows:
        ws.append([_xlsx_cell(rec.get(f)) for f in fields])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _xlsx_cell(v: Any) -> Any:
    if v is None:
        return ""
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, _XLSX_NATIVE):
        return v
    return json.dumps(v, ensure_ascii=False, default=str)
