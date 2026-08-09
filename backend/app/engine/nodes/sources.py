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
    # W1 引擎护栏：0 = 不限（对既有流程无感知变化）
    timeout_s = cfg.timeout or None
    max_rows = cfg.max_rows or None

    if max_rows is not None:
        sql = _wrap_limit(sql, max_rows)

    def _fetch() -> list[dict]:
        with engine.connect() as conn:
            try:
                _set_statement_timeout(conn, timeout_s)
                result = conn.execute(text(sql), binds)
                rows = result.mappings().all()
            finally:
                _set_statement_timeout(conn, None)  # 归还连接前复位，避免污染连接池
        return [dict(r) for r in rows]

    records = _with_timeout(_fetch, timeout_s) if timeout_s is not None else _fetch()
    truncated = max_rows is not None and len(records) > max_rows
    if truncated:
        records = records[:max_rows]

    df = DataFrame.from_records(records)
    if truncated:
        df.truncated = True
        df.warning = f"结果超过 {max_rows} 行已截断"
    return df


def _set_statement_timeout(conn, timeout_s: float | None) -> None:
    """尽力而为地为连接设置语句级超时（毫秒），并负责复位。

    MySQL 用 max_execution_time（仅 SELECT，5.7.8+）、PostgreSQL 用 SET LOCAL
    statement_timeout（事务级，事务结束自动失效，不会污染连接池）；SQLite 无对应
    机制，跳过。方言不支持/权限受限时静默降级——Python 侧并发超时兜底。
    timeout_s 为 None 时显式归零（MySQL 会话级变量必须手动复位，避免上一个请求的
    超时设置污染池化连接上的后续查询）。
    比 Python 侧超时多留 500ms 余量：让 Python 侧先抛统一可读错误，方言超时只负责
    在数据库侧真正终止查询（线程随之自然结束、连接归还）。
    """
    try:
        ms = 0 if timeout_s is None else int(timeout_s * 1000) + 500
        if conn.dialect.name == "mysql":
            conn.execute(text(f"SET SESSION max_execution_time = {ms}"))
        elif conn.dialect.name == "postgresql":
            conn.execute(text(f"SET LOCAL statement_timeout = {ms}"))
    except Exception:  # noqa: BLE001  MariaDB/旧版 MySQL/权限受限 → 忽略
        pass


def _wrap_limit(sql: str, limit: int) -> str:
    """把查询包成子查询加 LIMIT：行数上限在数据库侧生效，大表不会全量进内存。

    取 limit+1 行，用于区分「恰好 N 行」与「超过 N 行被截断」。
    """
    return f"SELECT * FROM (\n{sql}\n) AS _ds_guard LIMIT {limit + 1}"


def _with_timeout(fn, timeout_s: float) -> Any:
    """在独立线程执行 fn，超时则抛可读错误「SQL 执行超时（Ns）」。

    注意：超时后线程不强制终止（Python 无法安全杀线程），但方言级
    statement_timeout 会先让数据库侧终止查询，线程随之自然结束、连接归还；
    SQLite 无方言超时，本地查询挂起场景由该方案兜底。
    """
    from concurrent.futures import ThreadPoolExecutor

    ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sql-guard")
    fut = ex.submit(fn)
    try:
        return fut.result(timeout=timeout_s)
    except TimeoutError:
        raise RuntimeError(f"SQL 执行超时（{timeout_s:g}s）") from None
    finally:
        ex.shutdown(wait=False)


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


