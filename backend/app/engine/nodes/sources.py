'''数据源节点执行器：start / sql_source / http_source / csv_source / excel_source / constant。
从 nodes.py 拆分（A6 结构优化）。'''
from __future__ import annotations

import csv
import io
import json
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import quote

from sqlalchemy import text

from ..dsl import (
    ColumnSchema, ConstantConfig, CsvSourceConfig, DataFrame, ExcelSourceConfig,
    HttpSourceConfig, SqlSourceConfig, StartConfig, clean_value,
)
from ..sqlguard import validate_readonly_sql
from .common import (
    ConnectionProvider, FileProvider, _coerce_cell, _coerce_param,
    _coerce_xlsx_cell, _get_path, render_sql_template, render_text_template,
)

def execute_start(cfg: StartConfig, params: dict[str, Any]) -> DataFrame:
    """开始节点：校验/补全请求参数，输出单行数据帧（name -> 值）。

    缺失的必填参数抛 ValueError；声明了 default 的自动补默认值；
    未声明但请求体携带的参数原样透传（供 {{name}} 直接引用）。
    """
    out: dict[str, Any] = {}
    declared: set[str] = set()
    missing: list[str] = []
    for p in cfg.params:
        declared.add(p.name)
        if p.name in params:
            out[p.name] = _coerce_param(params[p.name], p.type, p.name)
        elif p.default is not None:
            out[p.name] = p.default
        elif p.required:
            missing.append(p.name)
    if missing:
        raise ValueError(f"缺少必填参数: {', '.join(missing)}")
    for k, v in params.items():
        if k not in declared:
            out[k] = v
    return DataFrame.from_records([out])


def execute_sql_source(cfg: SqlSourceConfig, params: dict[str, Any], provider: ConnectionProvider) -> DataFrame:
    validate_readonly_sql(cfg.sql)
    sql, binds = render_sql_template(cfg.sql, cfg.params, params)
    engine = provider(cfg.datasource_id)
    with engine.connect() as conn:
        result = conn.execute(text(sql), binds)
        rows = result.mappings().all()
    records = [dict(r) for r in rows]
    return DataFrame.from_records(records)


# ---------- http_source ----------

def execute_http_source(cfg: HttpSourceConfig, params: dict[str, Any]) -> DataFrame:
    url = render_text_template(cfg.url, cfg.params, params)
    # URL 中的非 ASCII 字符（如中文参数值）百分号编码，避免请求行编码失败
    url = quote(url, safe="/:?&=#%+,-.@~'")
    headers = {k: render_text_template(v, cfg.params, params) for k, v in cfg.headers.items()}
    data: bytes | None = None
    if cfg.method in ("POST", "PUT", "PATCH") and cfg.body.strip():
        body_text = render_text_template(cfg.body, cfg.params, params)
        data = body_text.encode("utf-8")
        headers.setdefault("Content-Type", "application/json")

    req = urllib.request.Request(url, data=data, headers=headers, method=cfg.method)
    try:
        with urllib.request.urlopen(req, timeout=cfg.timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:300].decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {exc.reason}（{detail}）") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"请求失败: {exc.reason}") from exc
    except TimeoutError as exc:
        raise RuntimeError(f"请求超时（{cfg.timeout}s）") from exc

    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        snippet = raw[:200].decode("utf-8", errors="replace")
        raise RuntimeError(f"响应不是合法 JSON（HTTP {status}）: {snippet}") from exc

    if cfg.data_path.strip():
        try:
            payload = _get_path(payload, cfg.data_path.strip())
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc

    if isinstance(payload, list):
        records = [r for r in payload if isinstance(r, dict)]
        if len(records) != len(payload):
            raise RuntimeError("HTTP 响应数组含非对象元素，无法转为数据帧")
    elif isinstance(payload, dict):
        records = [payload]
    else:
        raise RuntimeError("HTTP 响应既不是对象也不是数组，无法转为数据帧")

    return DataFrame.from_records(records)


# ---------- csv_source ----------

def execute_csv_source(cfg: CsvSourceConfig) -> DataFrame:
    if not cfg.csv_text.strip():
        return DataFrame.empty()
    reader = csv.reader(io.StringIO(cfg.csv_text), delimiter=cfg.delimiter or ",")
    rows = [r for r in reader if any(cell.strip() for cell in r)]
    if not rows:
        return DataFrame.empty()

    if cfg.has_header:
        header = [h.strip() for h in rows[0]]
        body = rows[1:]
    else:
        width = max(len(r) for r in rows)
        header = [f"col{i}" for i in range(width)]
        body = rows

    records: list[dict[str, Any]] = []
    for r in body:
        rec: dict[str, Any] = {}
        for i, name in enumerate(header):
            rec[name] = _coerce_cell(r[i]) if i < len(r) else None
        records.append(rec)
    return DataFrame.from_records(records)


# ---------- excel_source（Run 13：Excel/CSV 文件数据源） ----------

# 文件名后缀白名单（上传接口同样校验）
EXCEL_EXTENSIONS = (".xlsx", ".xlsm", ".csv")


def parse_excel_bytes(
    content: bytes, filename: str, sheet: str = "", has_header: bool = True
) -> DataFrame:
    """把上传文件字节解析成数据帧。xlsx 用 openpyxl；csv 用内置 csv 模块。

    解析规则与 csv_source 一致：首行可作列名、单元格自动识别 int/float/字符串。
    sheet 为空取第一个 sheet（仅 xlsx）；超过 5 万行截断并保留提示字段。
    """
    lower = filename.lower()
    if lower.endswith(".csv"):
        text = content.decode("utf-8-sig", errors="replace")
        return execute_csv_source(
            CsvSourceConfig(csv_text=text, delimiter=",", has_header=has_header)
        )
    if not lower.endswith(EXCEL_EXTENSIONS):
        raise RuntimeError(f"不支持的文件类型: {filename}（仅支持 .xlsx / .csv）")

    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Excel 文件解析失败（不是有效的 .xlsx?）: {exc}") from exc
    try:
        ws = wb[sheet] if sheet and sheet in wb.sheetnames else wb[wb.sheetnames[0]]
        rows: list[list[Any]] = []
        for row in ws.iter_rows(values_only=True):
            values = list(row)
            if any(v is not None and str(v).strip() != "" for v in values):
                rows.append(values)
            if len(rows) > 50_000:
                break
    finally:
        wb.close()

    if not rows:
        return DataFrame.empty()
    if has_header:
        header = [str(h).strip() if h is not None else f"col{i}" for i, h in enumerate(rows[0])]
        body = rows[1:]
    else:
        width = max(len(r) for r in rows)
        header = [f"col{i}" for i in range(width)]
        body = rows

    records: list[dict[str, Any]] = []
    for r in body:
        rec: dict[str, Any] = {}
        for i, name in enumerate(header):
            if i < len(r):
                rec[name] = _coerce_xlsx_cell(r[i])
            else:
                rec[name] = None
        records.append(rec)
    return DataFrame.from_records(records)


def execute_excel_source(cfg: ExcelSourceConfig, file_provider: FileProvider) -> DataFrame:
    if not cfg.file_id:
        raise RuntimeError("未选择文件：请先在属性面板上传 Excel/CSV 文件")
    content = file_provider(cfg.file_id)
    return parse_excel_bytes(content, cfg.filename or "data.xlsx", cfg.sheet, cfg.has_header)


def execute_constant(cfg: ConstantConfig) -> DataFrame:
    """常量节点：内联数据直接作为数据帧。"""
    records = [dict(r) for r in cfg.rows]
    if cfg.fields:
        # P1-3：直构 DataFrame 也走浮点清理（from_records 的 clean_records 不适用此路径）
        out = [{f: clean_value(r.get(f)) for f in cfg.fields} for r in records]
        return DataFrame(
            schema=[ColumnSchema(name=f) for f in cfg.fields],
            records=out,
        )
    return DataFrame.from_records(records)


