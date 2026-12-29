"""带映射的 Excel / CSV 导入。预览和执行逐行共用同一份转换规则。"""
from __future__ import annotations

import codecs
import csv
import hashlib
import heapq
import io
import json
import re
from collections.abc import Callable, Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..dsl import DataFrame, ExcelSourceConfig, ImportColumn, ImportSpec, clean_value
from .common import _coerce_cell

if TYPE_CHECKING:
    from ..lineage import FileRows

_SAMPLE_ROWS = 8
_ISSUE_LIMIT = 50
_MAX_BATCH_BYTES = 10 * 1024 * 1024
_SALES = {"商品": "text", "销量": "number", "单价": "number"}
_INVENTORY = {"商品": "text", "当前库存": "number", "门店": "text", "SKU": "text"}
_NUMBER = re.compile(r"[+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_PRECISION_NOTE = "流程中的数字最多保留 6 位小数，如需完整保留原文请改用文本"


class FileRevisionError(ValueError):
    """定位和修正必须对应预览过的同一份文件、工作表和编码。"""

    def __init__(self):
        super().__init__("文件、工作表或编码已变化，请重新预览并确认原表位置")


IssueCode = Literal["empty", "number", "range"]


class _CellIssue(ValueError):
    def __init__(self, code: IssueCode, message: str):
        super().__init__(message)
        self.code = code


class IssueFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int | None = Field(default=None, ge=0, strict=True)
    code: IssueCode | None = None
    value: str | None = None

    def matches(self, index: int, code: IssueCode, original: str) -> bool:
        # 空字符串表示只匹配空原值。筛选始终依据原值，已修正成功的单元格不再入选。
        return (
            (self.index is None or self.index == index)
            and (self.code is None or self.code == code)
            and (self.value is None or self.value == original)
        )


class BatchCorrection(IssueFilter):
    index: int = Field(ge=0, strict=True)
    replacement: str = Field(max_length=32767)


class FocusCell(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row: int = Field(ge=1, strict=True)
    index: int = Field(ge=0, strict=True)
    revision: str | None = None


class IssueQuery(BaseModel):
    issue_filter: IssueFilter | None = None
    issue_offset: int = Field(default=0, ge=0, strict=True)
    issue_limit: int = Field(default=_ISSUE_LIMIT, ge=1, le=200, strict=True)
    focus: FocusCell | None = None
    batch: BatchCorrection | None = None
    # 仅新建流程时预览补货量。保存后以画布上的计算节点为准。
    inventory_threshold: int | None = Field(default=None, gt=0, le=2**53 - 1, strict=True)

    def expected_revision(self, spec: ImportSpec | None, *, exporting: bool) -> str | None:
        # 普通映射仍可按列名适配新版文件。指定原始位置、分页或导出时严格核对版本。
        paged = bool({"issue_offset", "issue_limit"} & self.model_fields_set)
        if exporting or paged or self.batch or self.issue_filter:
            if not spec:
                raise ValueError("请先完成字段映射")
        elif not self.focus:
            return None
        source = self.focus.revision if self.focus else None
        expected = spec.revision if spec else source
        if not expected or (source is not None and source != expected):
            raise FileRevisionError()
        return expected


@dataclass
class InventoryPreview:
    threshold: int
    count: int
    quantity: str
    rows: list[dict[str, Any]]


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
    issue_filtered: int = 0
    issue_groups: list[dict[str, Any]] = field(default_factory=list)
    invalid_fixes: list[dict[str, int]] = field(default_factory=list)
    focus: dict[str, Any] | None = None
    focus_context: list[dict[str, Any]] = field(default_factory=list)
    batch: dict[str, Any] | None = None
    inventory: InventoryPreview | None = None


IssueSink = Callable[[PreparedFile, ImportColumn, dict[str, Any]], None]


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


def file_revision(content: bytes, *, sheet: str = "", encoding: str = "auto") -> str:
    digest = hashlib.sha256(content)
    if sheet:
        digest.update(b"\0excel\0" + sheet.encode())
    else:
        digest.update(b"\0csv\0" + (encoding or "auto").strip().lower().encode())
    return digest.hexdigest()


@contextmanager
def _open_rows(
    content: bytes, filename: str, sheet: str, encoding: str,
    *, expected_revision: str | None = None,
):
    def report_for(title: str) -> PreparedFile:
        revision = file_revision(content, sheet=title, encoding=encoding)
        if expected_revision is not None and expected_revision != revision:
            raise FileRevisionError()
        return PreparedFile(title, revision)

    if filename.lower().endswith(".csv"):
        report = report_for("")
        text, warning = _decode_csv_text(content, (encoding or "auto").strip())
        if warning:
            report.warnings.append(warning)
        yield report, _csv_rows(text)
        return

    if not filename.lower().endswith((".xlsx", ".xlsm")):
        raise ValueError("请使用 .csv、.xlsx 或 .xlsm 文件")
    import openpyxl

    selected = report_for(sheet) if sheet else None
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
        report = selected or report_for(ws.title)
        yield report, _sheet_rows(ws)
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
    if spec.mode == "inventory" and (
        not {"商品", "当前库存"} <= targets.keys() or not targets.items() <= _INVENTORY.items()
    ):
        raise ValueError("库存预警需要商品（文本）、当前库存（数字），可保留门店和 SKU（文本）")
    return bound


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (date, time)):
        return value.isoformat()
    return str(value)


def _nonempty(row: Sequence[Any]) -> bool:
    return any(v is not None and (not isinstance(v, str) or v.strip()) for v in row)


def _convert(value: Any, column: ImportColumn, required: bool) -> Any:
    text = _text(value).strip()
    if not text:
        if required or column.kind == "number":
            raise _CellIssue("empty", "不能为空")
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
        raise _CellIssue("number", "需要填写数字，例如 12 或 3.5")
    number = _coerce_cell(numeric.replace(",", ""))
    # 过长的编号在浏览器接收为数字时会失真。自动模式保留原文。
    if abs(number) > 2**53 - 1:
        if column.kind == "auto":
            return text
        raise _CellIssue("range", "超出可准确表示的数字范围，请核对数值或改用文本")
    return number


def _cell(line: int, index: int, original: str, current: str) -> dict[str, Any]:
    return {"row": line, "index": index, "value": original, "current": current}


class _IssueReview:
    """一次扫描完成修正模拟、全表分类和分页。下载时直接逐条交给 CSV 写入器。"""

    def __init__(
        self, report: PreparedFile, columns: list[ImportColumn], required: bool,
        query: IssueQuery, sink: IssueSink | None,
    ):
        self.report = report
        self.query = query
        self.sink = sink
        self.groups: dict[tuple[int, IssueCode], dict[str, Any]] = {}
        batch = query.batch
        if not batch:
            return
        column = next((col for col in columns if col.index == batch.index), None)
        if column is None:
            raise ValueError("批量修正需要选择已映射的原列")
        try:
            self.converted = _convert(batch.replacement, column, required)
        except _CellIssue as exc:
            raise ValueError(f"「{column.target}」的替换值{exc}") from exc
        report.batch = {"count": 0, "rows": [], "sample": [], "replacement": batch.replacement}
        # 按确认后需要写入流程的修正大小限制单次操作，避免把重复长文本放大数万倍。
        template = {"row": 0, "index": batch.index, "value": batch.replacement}
        self.fix_bytes = len(json.dumps(template, ensure_ascii=False, separators=(",", ":")).encode())
        self.batch_bytes = 1  # 方括号和元素间逗号，行号另算（模板中 0 占一字节）。

    def resolve(
        self, line: int, col: ImportColumn, original: str, current: str,
        error: _CellIssue, changed: bool, focused: bool,
    ) -> Any:
        report = self.report
        batch = self.query.batch
        if batch and report.batch is not None and batch.matches(col.index, error.code, original):
            self.batch_bytes += self.fix_bytes + len(str(line))
            if self.batch_bytes > _MAX_BATCH_BYTES:
                raise ValueError("本次修正超过 10 MiB，请按原值分批修正、缩短替换值或拆分原文件")
            report.batch["count"] += 1
            report.batch["rows"].append(line)
            if len(report.batch["sample"]) < _SAMPLE_ROWS:
                report.batch["sample"].append(_cell(line, col.index, original, current))
            if focused:
                report.focus = dict(_cell(line, col.index, original, batch.replacement), code="", message="")
            return self.converted

        report.issue_count += 1
        key = (col.index, error.code)
        if key not in self.groups:
            group = {
                "index": col.index, "code": error.code, "message": f"「{col.target}」{error}", "count": 0,
            }
            self.groups[key] = group
            report.issue_groups.append(group)
        group = self.groups[key]
        group["count"] += 1
        if changed and self.sink is None:
            report.invalid_fixes.append({"row": line, "index": col.index})

        selected = self.query.issue_filter
        matched = selected is None or selected.matches(col.index, error.code, original)
        if matched:
            report.issue_filtered += 1
        on_page = matched and self.query.issue_offset < report.issue_filtered <= (
            self.query.issue_offset + self.query.issue_limit
        )
        if focused or on_page or (matched and self.sink is not None):
            issue = dict(_cell(line, col.index, original, current), code=error.code, message=group["message"])
            if focused:
                report.focus = issue
            if self.sink is not None and matched:
                self.sink(report, col, issue)
            elif on_page:
                report.issues.append(issue)
        return None


def _scan(
    report: PreparedFile,
    rows: Iterable[tuple[int, Sequence[Any]]],
    spec: ImportSpec | None,
    records: list[dict[str, Any]] | None,
    *,
    origin: FileRows | None = None,
    query: IssueQuery | None = None,
    issue_sink: IssueSink | None = None,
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
    if origin is not None:
        origin.bind(report.revision, report.sheet, {
            col.target: (col.index, headers[col.index]) for col in columns
        })
    fixes = {(fix.row, fix.index): fix.value for fix in spec.fixes} if spec else {}
    if spec and len(fixes) != len(spec.fixes):
        raise ValueError("同一单元格存在多条修正，请只保留一条")
    query = query or IssueQuery()
    focus = query.focus
    if focus and focus.index >= len(headers):
        raise ValueError(f"找不到原表第 {focus.index + 1} 列，请重新选择列")
    required = spec is not None and spec.mode in ("sales", "inventory")
    review = _IssueReview(report, columns, required, query, issue_sink)
    threshold = query.inventory_threshold if (
        spec and spec.mode == "inventory" and records is None and issue_sink is None and not query.batch
    ) else None
    # 与新建流程的计算、筛选及稳定排序一致。统计整表，内存中只保留缺口最大的几行。
    low_stock: list[tuple[int | float, int, list[Any]]] = []
    shortage_count = 0
    quantity = Decimal(0)

    for line, row in iterator:
        if not _nonempty(row):
            report.skipped += 1
            continue
        report.total += 1
        if report.sheet and report.total > 50_000:
            raise ValueError("此工作表超过 5 万行数据，请先拆分工作表，避免汇总遗漏")
        if len(row) > len(headers) and _nonempty(row[len(headers):]):
            raise ValueError(f"第 {line} 行比表头多出数据，请检查列数和分隔符")
        if origin is not None:
            origin.rows.append(line)
        sample = records is None and issue_sink is None and report.total <= _SAMPLE_ROWS
        if sample:
            values = [_text(v) for v in row[:len(headers)]]
            values.extend([""] * (len(headers) - len(values)))
            report.sample.append({"row": line, "values": values})
        focus_index = None
        if focus and focus.row == line:
            focus_index = focus.index
            raw = _text(row[focus.index]) if focus.index < len(row) else ""
            report.focus = dict(_cell(line, focus.index, raw, raw), code="", message="")
            # 原始行可能在预览样本之外。只在有文件读取权的定位请求中取相邻列，
            # 另取前两列便于核对订单等关键信息。上下文不进入运行记录和流程 DSL。
            if issue_sink is None:
                nearby = {0, 1, *range(focus.index - 2, focus.index + 3)}
                report.focus_context = [
                    {"index": i, "value": _text(row[i]) if i < len(row) else ""}
                    for i in sorted(nearby) if 0 <= i < len(headers)
                ]
        if not spec:
            continue

        result = {}
        for col in columns:
            original = row[col.index] if col.index < len(row) else None
            correction = fixes.pop((line, col.index), None)
            value = correction if correction is not None else original
            focused = col.index == focus_index
            if focused and report.focus is not None:
                report.focus["current"] = _text(value)
            try:
                converted = _convert(value, col, required)
            except _CellIssue as exc:
                if records is not None:
                    detail = f"原表第 {line} 行第 {col.index + 1} 列「{col.target}」{exc}，请在文件节点修正"
                    if origin is not None:
                        raise origin.invalid(detail, col.target) from exc
                    raise ValueError(detail) from exc
                converted = review.resolve(
                    line, col, _text(original), _text(value), exc, correction is not None, focused,
                )
            if issue_sink is not None:
                continue
            cleaned = clean_value(converted)
            if sample or records is not None or threshold is not None:
                result[col.target] = cleaned
            if cleaned != converted and _PRECISION_NOTE not in report.warnings:
                report.warnings.append(_PRECISION_NOTE)
        if sample:
            report.preview.append({"row": line, "values": list(result.values())})
        if threshold is not None and not report.issue_count and result["当前库存"] < threshold:
            shortage = clean_value(threshold - result["当前库存"])
            shortage_count += 1
            quantity += Decimal(str(shortage))
            item = (shortage, -line, [*result.values(), threshold, shortage])
            if len(low_stock) < _SAMPLE_ROWS:
                heapq.heappush(low_stock, item)
            else:
                heapq.heappushpop(low_stock, item)
        if records is not None:
            records.append(result)

    if fixes:
        line, index = next(iter(fixes))
        raise ValueError(f"找不到修正对应的第 {line} 行第 {index + 1} 列，请移除该修正或重新选列")
    if spec and not report.total:
        raise ValueError("表头下没有可用数据，请确认所选工作表或文件")
    if focus and report.focus is None:
        raise ValueError(f"找不到原表第 {focus.row} 行的数据，请重新定位")
    if threshold is not None and not report.issue_count:
        report.inventory = InventoryPreview(
            threshold=threshold, count=shortage_count, quantity=format(quantity, "f"),
            rows=[{"row": -line, "values": values} for _, line, values in sorted(low_stock, reverse=True)],
        )


def prepare_file(
    content: bytes, filename: str, sheet: str, encoding: str, import_spec: ImportSpec | None,
    *, records: list[dict[str, Any]] | None = None,
    origin: FileRows | None = None,
    query: IssueQuery | None = None,
    issue_sink: IssueSink | None = None,
) -> PreparedFile:
    """仅预览时保留样本和问题计数，实际运行时收集全部记录并拒绝带错运行。"""
    query = query or IssueQuery()
    revision = query.expected_revision(import_spec, exporting=issue_sink is not None)
    with _open_rows(content, filename, sheet, encoding, expected_revision=revision) as (report, rows):
        _scan(report, rows, import_spec, records, origin=origin, query=query, issue_sink=issue_sink)
        return report


def mapped_source(content: bytes, cfg: ExcelSourceConfig, *, origin: FileRows | None = None) -> DataFrame:
    if not cfg.has_header:
        raise ValueError("字段映射需要表头，请启用首行作为表头")
    records = []
    report = prepare_file(
        content, cfg.filename, cfg.sheet, cfg.encoding, cfg.import_spec, records=records, origin=origin,
    )
    frame = DataFrame.from_records(records)
    frame.warning = "。".join(report.warnings)
    return frame
