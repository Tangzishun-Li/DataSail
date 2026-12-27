"""带映射的 Excel / CSV 导入。预览和执行逐行共用同一份转换规则。"""
from __future__ import annotations

import codecs
import csv
import hashlib
import io
import re
from collections.abc import Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, time
from typing import Any

from ..dsl import DataFrame, ExcelSourceConfig, ImportColumn, ImportSpec, clean_value
from .common import _coerce_cell

_SAMPLE_ROWS = 8
_ISSUE_LIMIT = 50
_SALES = {"商品": "text", "销量": "number", "单价": "number"}
_NUMBER = re.compile(r"[+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_PRECISION_NOTE = "流程中的数字最多保留 6 位小数，如需完整保留原文请改用文本"


@dataclass
class PreparedFile:
    sheet: str
    revision: str
    headers: list[str] = field(default_factory=list)
    total: int = 0
    skipped: int = 0
    sample: list[dict[str, Any]] = field(default_factory=list)
    preview: list[dict[str, Any]] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)
    issue_count: int = 0
    warnings: list[str] = field(default_factory=list)
    header_row: int | None = None


# Run 38-B：CSV 字节流编码（Windows Excel 另存 CSV 常见 GBK/GB18030）。
# 显式编码解码失败时，错误文案里的可读名（latin-1 永不失败，兜底出口）。
_CSV_ENCODING_LABELS = {
    "utf-8": "UTF-8",
    "gbk": "GBK",
    "gb18030": "GB18030",
    "latin-1": "latin-1",
}


def _decode_csv_text(raw: bytes, encoding: str = "auto") -> tuple[str, str | None]:
    """把 CSV 字节流解码成文本，返回 (text, warning)。

    auto 模式探测链：BOM（utf-8-sig）→ UTF-8 严格 → GB18030（GBK 超集，
    覆盖 GB2312/GBK）→ 回退 utf-8-sig 宽松解码并返回 warning
    （「编码自动检测失败，已按 UTF-8 宽松解码」，挂 DataFrame.warning 用户可见）。
    显式编码（utf-8/gbk/gb18030/latin-1）严格解码，失败抛可读错误
    （如「文件不是有效的 GBK 编码」），不再静默吞掉乱码。
    """
    enc = (encoding or "auto").strip().lower()
    if enc == "auto":
        if raw.startswith(codecs.BOM_UTF8):
            return raw.decode("utf-8-sig"), None
        for candidate in ("utf-8", "gb18030"):
            try:
                return raw.decode(candidate), None
            except UnicodeDecodeError:
                continue
        return (
            raw.decode("utf-8-sig", errors="replace"),
            "编码自动检测失败，已按 UTF-8 宽松解码",
        )
    if enc not in _CSV_ENCODING_LABELS:
        raise RuntimeError(f"未知编码: {enc}（可选 auto/utf-8/gbk/gb18030/latin-1）")
    try:
        return raw.decode(enc), None
    except UnicodeDecodeError as exc:
        raise RuntimeError(f"文件不是有效的 {_CSV_ENCODING_LABELS[enc]} 编码") from exc


def _csv_rows(text: str):
    # 手动选择 UTF-8 编码时也应去掉 Excel 导出的 BOM。
    reader = csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    while True:
        # 引号内可包含换行，使用记录开始的行号，不按读出的记录数编号。
        start = reader.line_num + 1
        try:
            row = next(reader)
        except StopIteration:
            return
        except csv.Error as exc:
            raise ValueError(f"第 {start} 行的 CSV 格式有误，请检查引号和分隔符") from exc
        yield start, row


def _sheet_rows(ws):
    line = 1
    try:
        for row in ws.iter_rows(values_only=True):
            yield line, row
            line += 1
    except Exception as exc:
        # 只读模式按需解析工作表，格式错误可能到第二张表才会出现。
        raise ValueError(f"无法读取「{ws.title}」第 {line} 行附近的数据，请重新保存工作簿") from exc


@contextmanager
def _open_rows(content: bytes, filename: str, sheet: str, encoding: str):
    digest = hashlib.sha256(content)
    if filename.lower().endswith(".csv"):
        encoding = (encoding or "auto").strip().lower()
        text, warning = _decode_csv_text(content, encoding)
        digest.update(b"\0csv\0" + encoding.encode())
        report = PreparedFile("", digest.hexdigest())
        if warning:
            report.warnings.append(warning)
        yield report, _csv_rows(text)
        return

    if not filename.lower().endswith((".xlsx", ".xlsm")):
        raise ValueError("请使用 .csv、.xlsx 或 .xlsm 文件")
    import openpyxl

    try:
        book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:
        raise ValueError("无法读取工作簿，请重新另存为 .xlsx 文件") from exc
    try:
        if not book.worksheets:
            raise ValueError("文件中没有可读取的工作表")
        if sheet and sheet not in {ws.title for ws in book.worksheets}:
            raise ValueError(f"找不到工作表「{sheet}」，请重新选择工作表")
        ws = book[sheet] if sheet else book.worksheets[0]
        digest.update(b"\0excel\0" + ws.title.encode())
        yield PreparedFile(ws.title, digest.hexdigest()), _sheet_rows(ws)
    finally:
        book.close()


def _bind_columns(report: PreparedFile, spec: ImportSpec) -> list[ImportColumn]:
    if not 1 <= len(spec.columns) <= 512:
        raise ValueError("请选择 1 至 512 列")
    changed = spec.revision != report.revision
    if spec.fixes and changed:
        raise ValueError("文件、工作表或编码已变化，请清除旧修正后重新确认数据")

    positions: dict[str, list[int]] = {}
    for i, name in enumerate(report.headers):
        positions.setdefault(name, []).append(i)

    bound = []
    targets = {}
    used = set()
    for col in spec.columns:
        target = col.target.strip()
        if not 1 <= len(target) <= 128:
            raise ValueError(f"第 {col.index + 1} 列的输出字段名需要 1 至 128 个字符")
        if target in targets:
            raise ValueError(f"输出字段「{target}」重名，请改用不同的名称")
        matches = positions.get(col.source, [])
        if not matches:
            name = col.source or f"第 {col.index + 1} 列"
            raise ValueError(f"找不到「{target}」对应的原列「{name}」，请重新选择列")
        # 重名、空表头只能在原文件上用位置区分，不能跨版本猜测。
        index = col.index
        if changed and (not col.source or len(matches) > 1):
            raise ValueError(f"「{target}」对应的列名为空或重名，请重新选择并确认列的位置")
        if index not in matches:
            if not changed or spec.fixes:
                raise ValueError(f"第 {index + 1} 列与「{target}」所选表头不符，请重新确认映射")
            index = matches[0]
        if index in used:
            raise ValueError(f"第 {index + 1} 列已被选过，请为「{target}」选择其他列")
        used.add(index)
        targets[target] = col.kind
        bound.append(col.model_copy(update={"index": index, "target": target}))

    if spec.mode == "sales" and targets != _SALES:
        raise ValueError("销售汇总需要商品（文本）、销量（数字）、单价（数字）三列")
    return bound


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (date, time)):
        return value.isoformat()
    return str(value)


def _nonempty(row: Sequence[Any]) -> bool:
    return any(v is not None and (not isinstance(v, str) or v.strip()) for v in row)


def _convert(value: Any, column: ImportColumn, sales: bool) -> Any:
    text = _text(value).strip()
    if not text:
        if sales or column.kind == "number":
            raise ValueError("不能为空")
        return None
    if column.kind == "text":
        return text
    if column.kind == "auto":
        if isinstance(value, bool):
            return value
        # 常见订单编号和邮编保留前导零。
        if re.match(r"[+-]?0\d", text):
            return text

    numeric = text.replace("，", ",")
    if not _NUMBER.fullmatch(numeric):
        if column.kind == "auto":
            return text
        raise ValueError("需要填写数字，例如 12 或 3.5")
    number = _coerce_cell(numeric.replace(",", ""))
    # 过长的编号在浏览器接收为数字时会失真。自动模式保留原文。
    if abs(number) > 2**53 - 1:
        if column.kind == "auto":
            return text
        raise ValueError("超出可准确表示的数字范围，请核对数值或改用文本")
    return number


def _scan(
    report: PreparedFile,
    rows: Iterable[tuple[int, Sequence[Any]]],
    spec: ImportSpec | None,
    records: list[dict[str, Any]] | None,
) -> None:
    iterator = iter(rows)
    for line, row in iterator:
        if _nonempty(row):
            report.header_row = line
            report.headers = [_text(cell).strip() for cell in row]
            break
    else:
        raise ValueError("表格为空，请选择包含表头和数据的工作表或文件")

    headers = report.headers
    if "" in headers or len(headers) != len(set(headers)):
        report.warnings.append("部分表头为空或重名，请按列的位置选择字段")
    columns = _bind_columns(report, spec) if spec else []
    fixes = {(fix.row, fix.index): fix.value for fix in spec.fixes} if spec else {}
    if spec and len(fixes) != len(spec.fixes):
        raise ValueError("同一单元格存在多条修正，请只保留一条")

    for line, row in iterator:
        if not _nonempty(row):
            report.skipped += 1
            continue
        report.total += 1
        if report.sheet and report.total > 50_000:
            raise ValueError("此工作表超过 5 万行数据，请先拆分工作表，避免汇总遗漏")
        if len(row) > len(headers) and _nonempty(row[len(headers):]):
            raise ValueError(f"第 {line} 行比表头多出数据，请检查列数和分隔符")
        sample = records is None and report.total <= _SAMPLE_ROWS
        if sample:
            values = [_text(v) for v in row[:len(headers)]]
            values.extend([""] * (len(headers) - len(values)))
            report.sample.append({"row": line, "values": values})
        if not spec:
            continue

        result = {}
        for col in columns:
            original = row[col.index] if col.index < len(row) else None
            value = fixes.pop((line, col.index), original)
            try:
                converted = _convert(value, col, spec.mode == "sales")
            except ValueError as exc:
                message = f"「{col.target}」{exc}"
                if records is not None:
                    raise ValueError(f"原表第 {line} 行第 {col.index + 1} 列{message}，请在文件节点修正") from exc
                report.issue_count += 1
                if len(report.issues) < _ISSUE_LIMIT:
                    report.issues.append({
                        "row": line, "index": col.index, "value": _text(original), "message": message,
                    })
                converted = None
            result[col.target] = clean_value(converted)
            if result[col.target] != converted and _PRECISION_NOTE not in report.warnings:
                report.warnings.append(_PRECISION_NOTE)
        if sample:
            report.preview.append({"row": line, "values": list(result.values())})
        if records is not None:
            records.append(result)

    if fixes:
        line, index = next(iter(fixes))
        raise ValueError(f"找不到修正对应的第 {line} 行第 {index + 1} 列，请移除该修正或重新选列")
    if spec and not report.total:
        raise ValueError("表头下没有可用数据，请确认所选工作表或文件")


def prepare_file(
    content: bytes, filename: str, sheet: str, encoding: str, import_spec: ImportSpec | None,
    *, records: list[dict[str, Any]] | None = None,
) -> PreparedFile:
    """仅预览时保留样本和问题计数，实际运行时收集全部记录并拒绝带错运行。"""
    with _open_rows(content, filename, sheet, encoding) as (report, rows):
        _scan(report, rows, import_spec, records)
        return report


def mapped_source(content: bytes, cfg: ExcelSourceConfig) -> DataFrame:
    if not cfg.has_header:
        raise ValueError("字段映射需要表头，请启用首行作为表头")
    records = []
    report = prepare_file(
        content, cfg.filename, cfg.sheet, cfg.encoding, cfg.import_spec, records=records,
    )
    frame = DataFrame.from_records(records)
    frame.warning = "。".join(report.warnings)
    return frame
