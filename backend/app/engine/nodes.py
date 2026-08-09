"""节点执行器：sql_source / transform / branch / output。

每个执行器输入 DataFrame（多入边已由引擎合并），输出 DataFrame。
SQL 模板参数 {{name}} 一律转成绑定参数，杜绝拼接注入。
"""
from __future__ import annotations

import ast
import csv
import io
import json
import operator as _op
import re
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from functools import cmp_to_key
from typing import Any, Callable, Protocol
from urllib.parse import quote

from sqlalchemy import create_engine, text

from .dsl import (
    Aggregation, BranchConfig, ColumnSchema, ComputeExpr, CsvSourceConfig,
    DataFrame, ExcelSourceConfig, FilterRule, HttpSourceConfig, JoinConfig,
    MapField, OutputConfig, SortField, SqlSourceConfig, StartConfig,
    TransformConfig, clean_value,
)
from .sqlguard import validate_readonly_sql

PARAM_RE = re.compile(r"""(['"]?)\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}\1""")


class ConnectionProvider(Protocol):
    """根据 datasource_id 返回 SQLAlchemy Engine（由上层注入，便于测试）。"""

    def __call__(self, datasource_id: int) -> Any: ...


class FileProvider(Protocol):
    """根据 file_id 返回上传文件的字节内容（由上层注入，便于测试）。"""

    def __call__(self, file_id: int) -> bytes: ...


# ---------- 参数解析 ----------

def resolve_value(expr: str, params: dict[str, Any]) -> Any:
    """把 'input.status' / 'input.min_amount' / 字面量 解析为实际值。"""
    expr = expr.strip()
    if expr.startswith("input."):
        key = expr[len("input."):]
        if key not in params:
            raise KeyError(f"缺少请求参数: {key}")
        return params[key]
    if expr in params:
        return params[expr]
    return expr


def render_sql_template(sql: str, param_map: dict[str, str], params: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """把 {{name}} 替换为 :name 绑定占位符，返回 (sql, 绑定值字典)。"""
    binds: dict[str, Any] = {}
    used: set[str] = set()

    def _repl(m: re.Match) -> str:
        name = m.group(2)
        used.add(name)
        return f":{name}"

    rendered = PARAM_RE.sub(_repl, sql)
    for name in used:
        if name in param_map:
            binds[name] = resolve_value(param_map[name], params)
        elif name in params:
            binds[name] = params[name]
        else:
            raise KeyError(f"SQL 参数 {name} 未提供（配置里没有，请求体里也没有）")
    return rendered, binds


# ---------- 安全表达式求值 ----------

_SAFE_BUILTINS: dict[str, Any] = {
    "int": int, "float": float, "str": str, "bool": bool, "len": len,
    "abs": abs, "round": round, "min": min, "max": max, "sum": sum,
    "lower": lambda s: s.lower() if isinstance(s, str) else s,
    "upper": lambda s: s.upper() if isinstance(s, str) else s,
    "strip": lambda s: s.strip() if isinstance(s, str) else s,
    "now": lambda: __import__("datetime").datetime.now().isoformat(),
}

_OPS: dict[type[ast.operator] | type[ast.cmpop] | type[ast.boolop] | type[ast.unaryop], Any] = {
    ast.Add: _op.add, ast.Sub: _op.sub, ast.Mult: _op.mul, ast.Div: _op.truediv,
    ast.FloorDiv: _op.floordiv, ast.Mod: _op.mod, ast.Pow: _op.pow,
    ast.Eq: _op.eq, ast.NotEq: _op.ne, ast.Lt: _op.lt, ast.LtE: _op.le,
    ast.Gt: _op.gt, ast.GtE: _op.ge, ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
    ast.Is: _op.is_, ast.IsNot: _op.is_not,
    ast.And: lambda a, b: a and b, ast.Or: lambda a, b: a or b,
    ast.USub: _op.neg, ast.UAdd: _op.pos, ast.Not: _op.not_,
}


def safe_eval(expr: str, context: dict[str, Any]) -> Any:
    """受限表达式求值：只允许算术/比较/布尔/取值，禁止属性访问与方法调用。"""
    tree = ast.parse(expr, mode="eval")
    return _eval_node(tree.body, context)


def _eval_node(node: ast.AST, ctx: dict[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, ctx)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in ctx:
            return ctx[node.id]
        if node.id in _SAFE_BUILTINS:
            return _SAFE_BUILTINS[node.id]
        raise NameError(f"未知变量: {node.id}")
    if isinstance(node, ast.BinOp):
        return _OPS[type(node.op)](_eval_node(node.left, ctx), _eval_node(node.right, ctx))
    if isinstance(node, ast.UnaryOp):
        return _OPS[type(node.op)](_eval_node(node.operand, ctx))
    if isinstance(node, ast.BoolOp):
        vals = [_eval_node(v, ctx) for v in node.values]
        return _OPS[type(node.op)](*vals) if len(vals) == 2 else (_OPS[type(node.op)](vals[0], vals[1]) if len(vals) == 2 else vals[0])
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, ctx)
        for op_, comp in zip(node.ops, node.comparators):
            right = _eval_node(comp, ctx)
            if not _OPS[type(op_)](left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.Subscript):
        base = _eval_node(node.value, ctx)
        idx = _eval_node(node.slice, ctx)
        return base[idx]
    if isinstance(node, ast.List):
        return [_eval_node(e, ctx) for e in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_eval_node(e, ctx) for e in node.elts)
    if isinstance(node, ast.Dict):
        return {_eval_node(k, ctx): _eval_node(v, ctx) for k, v in zip(node.keys, node.values)}
    if isinstance(node, ast.Call):
        fn = _eval_node(node.func, ctx)
        if fn not in _SAFE_BUILTINS.values():
            raise ValueError(f"禁止调用: {ast.dump(node.func)}")
        args = [_eval_node(a, ctx) for a in node.args]
        return fn(*args)
    if isinstance(node, ast.IfExp):
        return _eval_node(node.body, ctx) if _eval_node(node.test, ctx) else _eval_node(node.orelse, ctx)
    raise ValueError(f"不支持的表达式语法: {type(node).__name__}")


# ---------- 执行器 ----------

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


def _coerce_param(value: Any, ptype: str, name: str) -> Any:
    if value is None or ptype == "string" or ptype == "json":
        return value
    try:
        if ptype == "integer":
            return int(value)
        if ptype == "float":
            return float(value)
        if ptype == "boolean":
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "on")
            return bool(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"参数 {name} 需要 {ptype} 类型，收到: {value!r}") from exc
    return value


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


def _with_timeout(fn: Callable[[], Any], timeout_s: float) -> Any:
    """在独立线程执行 fn，超时则抛可读错误「SQL 执行超时（Ns）」。

    注意：超时后线程不强制终止（Python 无法安全杀线程），但方言级
    statement_timeout 会先让数据库侧终止查询，线程随之自然结束、连接归还；
    SQLite 无方言超时，本地查询挂起场景由该方案兜底。
    """
    ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sql-guard")
    fut = ex.submit(fn)
    try:
        return fut.result(timeout=timeout_s)
    except TimeoutError:
        raise RuntimeError(f"SQL 执行超时（{timeout_s:g}s）") from None
    finally:
        ex.shutdown(wait=False)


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


# ---------- http_source ----------

TEXT_PARAM_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


def render_text_template(template: str, param_map: dict[str, str], params: dict[str, Any]) -> str:
    """把 {{name}} 直接替换为解析后的参数值（用于 URL / 请求头 / body 模板）。

    注意：与 SQL 模板不同，这里不吞掉参数两侧的引号——JSON body 里的
    "\"query\": \"{{kw}}\"" 会原样保留引号，只替换 {{kw}} 本体。
    """

    def _repl(m: re.Match) -> str:
        name = m.group(1)
        if name in param_map:
            return str(resolve_value(param_map[name], params))
        if name in params:
            return str(params[name])
        raise KeyError(f"缺少请求参数: {name}")

    return TEXT_PARAM_RE.sub(_repl, template)


def _get_path(obj: Any, path: str) -> Any:
    """按点分路径取值：data.items → obj["data"]["items"]。数字段按列表下标。"""
    cur = obj
    for part in path.split("."):
        part = part.strip()
        if not part:
            continue
        if isinstance(cur, list) and part.isdigit():
            cur = cur[int(part)]
        elif isinstance(cur, dict):
            if part not in cur:
                raise ValueError(
                    f"data_path 路径 {path!r} 中找不到键 {part!r}（可选键: {sorted(cur)[:8]}）"
                )
            cur = cur[part]
        else:
            raise ValueError(f"data_path 路径 {path!r} 无法解析（到 {part!r} 处中断）")
    return cur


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

def _coerce_cell(value: str) -> Any:
    s = value.strip()
    if s == "":
        return None
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    return s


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


def _coerce_xlsx_cell(value: Any) -> Any:
    """xlsx 单元格 → 标量。openpyxl 已带类型（数字/字符串/日期/布尔），
    只做两件事：date/datetime → ISO 字符串；空字符串 → None。"""
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, str):
        return value.strip() if value.strip() else None
    return value


def execute_excel_source(cfg: ExcelSourceConfig, file_provider: FileProvider) -> DataFrame:
    if not cfg.file_id:
        raise RuntimeError("未选择文件：请先在属性面板上传 Excel/CSV 文件")
    content = file_provider(cfg.file_id)
    return parse_excel_bytes(content, cfg.filename or "data.xlsx", cfg.sheet, cfg.has_header)


def execute_transform(cfg: TransformConfig, df: DataFrame, overlay: dict[str, Any] | None = None) -> DataFrame:
    """overlay：请求参数上下文（如开始节点输出的参数），合并进表达式求值环境。"""
    op = cfg.operation
    if op == "map":
        return _transform_map(cfg.fields, df)
    if op == "filter":
        return _transform_filter(cfg.rules, df, overlay)
    if op == "aggregate":
        return _transform_aggregate(cfg.group_by, cfg.aggregations, df)
    if op == "dedup":
        return _transform_dedup(cfg.dedup_on, df)
    if op == "compute":
        return _transform_compute(cfg.expressions, df, overlay)
    if op == "sort":
        return _transform_sort(cfg.sort_by, df)
    if op == "limit":
        # limit 支持数字或表达式（如 input.top_n，由请求参数解析）
        limit = cfg.limit
        if isinstance(limit, str):
            limit = resolve_value(limit, overlay or {})
        try:
            limit = int(limit or 0)
        except (TypeError, ValueError):
            raise ValueError(f"limit 无法解析为数字: {cfg.limit!r}")
        return _transform_limit(limit, cfg.offset, df)
    raise ValueError(f"未知 transform 操作: {op}")


def execute_join(cfg: JoinConfig, left: DataFrame, right: DataFrame) -> DataFrame:
    """按 key 合并两个数据帧（内存 hash join）。

    inner: 只保留左右都命中的行；left: 保留左侧全部行，右侧缺失用 None。
    右侧的 join key 列不输出（与左侧 key 同值，避免冗余）；
    其余右侧字段与左侧重名且未指定 right_prefix 时自动加 "r_" 前缀。
    """
    right_map: dict[Any, list[dict]] = {}
    for rec in right.records:
        key = rec.get(cfg.right_key)
        right_map.setdefault(key, []).append(rec)

    left_fields = {c.name for c in left.schema}
    prefix = cfg.right_prefix or ""
    # 右侧输出字段：剔除 join key 列（与左侧 key 同值，避免冗余）
    right_field_names = [c.name for c in right.schema if c.name != cfg.right_key]

    out: list[dict] = []
    for lrec in left.records:
        lkey = lrec.get(cfg.left_key)
        matches = right_map.get(lkey) or []
        if not matches and cfg.join_type == "left":
            merged = dict(lrec)
            for f in right_field_names:
                merged[_rename_right(f, left_fields, prefix)] = None
            out.append(merged)
        elif matches:
            for rrec in matches:
                out.append(
                    _merge_join_rec(
                        lrec,
                        {k: v for k, v in rrec.items() if k != cfg.right_key},
                        left_fields,
                        prefix,
                    )
                )
    return DataFrame.from_records(out)


def _rename_right(k: str, left_fields: set[str], prefix: str) -> str:
    if k in left_fields:
        return f"{prefix}{k}" if prefix else f"r_{k}"
    return f"{prefix}{k}" if prefix else k


def _merge_join_rec(left: dict, right: dict, left_fields: set[str], prefix: str) -> dict:
    merged = dict(left)
    for k, v in right.items():
        if k == "":  # 跳过空列名（异常数据）
            continue
        merged[_rename_right(k, left_fields, prefix)] = v
    return merged


def _transform_sort(sort_by: list[SortField], df: DataFrame) -> DataFrame:
    if not sort_by:
        return df

    def _cmp(a: dict, b: dict) -> int:
        for s in sort_by:
            va, vb = a.get(s.field), b.get(s.field)
            if va is None and vb is None:
                continue
            if va is None:
                return 1  # None 恒排最后（升降序一致）
            if vb is None:
                return -1
            try:
                if va == vb:
                    continue
                less = va < vb
            except TypeError:
                less = str(va) < str(vb)
            if s.order == "desc":
                less = not less
            return -1 if less else 1
        return 0

    records = sorted(df.records, key=cmp_to_key(_cmp))
    return DataFrame.from_records(records)


def _transform_limit(limit: int, offset: int, df: DataFrame) -> DataFrame:
    if limit <= 0:
        limit = len(df.records)
    records = df.records[offset : offset + limit]
    return DataFrame.from_records(records)


def _transform_map(fields: list[MapField], df: DataFrame) -> DataFrame:
    if not fields:
        return df
    records = []
    for rec in df.records:
        out: dict[str, Any] = {}
        for f in fields:
            v = rec.get(f.field)
            if f.cast:
                v = _cast(v, f.cast)
            out[f.as_ or f.field] = v
        records.append(out)
    return DataFrame.from_records(records)


def _transform_filter(rules: list[FilterRule], df: DataFrame, overlay: dict[str, Any] | None = None) -> DataFrame:
    if not rules:
        return df
    overlay = overlay or {}
    out: list[dict] = []
    for rec in df.records:
        ok = True
        for r in rules:
            if not _match_rule(r, rec, overlay):
                ok = False
                break
        if ok:
            out.append(rec)
    return DataFrame.from_records(out)


def _match_rule(r: FilterRule, rec: dict, overlay: dict[str, Any] | None = None) -> bool:
    if r.expr is not None:
        return bool(safe_eval(r.expr, {**rec, **(overlay or {})}))
    v = rec.get(r.field)
    op = r.op
    if op == "eq":
        return v == r.value
    if op == "ne":
        return v != r.value
    if op == "gt":
        return _cmp(v, r.value, _op.gt)
    if op == "gte":
        return _cmp(v, r.value, _op.ge)
    if op == "lt":
        return _cmp(v, r.value, _op.lt)
    if op == "lte":
        return _cmp(v, r.value, _op.le)
    if op == "contains":
        return r.value in v if isinstance(v, (str, list, tuple, dict)) else False
    if op == "in":
        return v in (r.value or [])
    if op == "not_in":
        return v not in (r.value or [])
    if op == "is_null":
        return v is None
    if op == "not_null":
        return v is not None
    raise ValueError(f"未知过滤操作: {op}")


def _cmp(a: Any, b: Any, fn) -> bool:
    try:
        return fn(a, b)
    except TypeError:
        return False


def _transform_aggregate(group_by: list[str], aggs: list[Aggregation], df: DataFrame) -> DataFrame:
    buckets: dict[tuple, dict] = {}
    order: list[tuple] = []
    for rec in df.records:
        key = tuple(rec.get(g) for g in group_by)
        if key not in buckets:
            buckets[key] = {g: rec.get(g) for g in group_by}
            for a in aggs:
                buckets[key][a.as_ or f"{a.func}_{a.field}"] = _init_agg(a, rec)
            order.append(key)
        else:
            for a in aggs:
                _accum_agg(buckets[key], a, rec)
    records = [_finalize(buckets[k], aggs) for k in order]
    return DataFrame.from_records(records)


def _init_agg(a: Aggregation, rec: dict) -> Any:
    v = rec.get(a.field)
    if a.func == "sum":
        return v if v is not None else 0
    if a.func == "avg":
        return [v] if v is not None else []
    if a.func == "count":
        return 1
    if a.func == "count_distinct":
        return {v} if v is not None else set()
    return v  # min/max 初始值


def _accum_agg(row: dict, a: Aggregation, rec: dict) -> None:
    key = a.as_ or f"{a.func}_{a.field}"
    v = rec.get(a.field)
    cur = row[key]
    if a.func == "sum":
        row[key] = cur + (v or 0)
    elif a.func == "avg":
        if v is not None:
            cur.append(v)
    elif a.func == "count":
        row[key] = cur + 1
    elif a.func == "count_distinct":
        if v is not None:
            cur.add(v)
    elif a.func == "min":
        if v is not None and (cur is None or v < cur):
            row[key] = v
    elif a.func == "max":
        if v is not None and (cur is None or v > cur):
            row[key] = v


def _finalize(row: dict, aggs: list[Aggregation]) -> dict:
    out = dict(row)
    for a in aggs:
        key = a.as_ or f"{a.func}_{a.field}"
        if a.func == "avg":
            vals = out[key]
            out[key] = round(sum(vals) / len(vals), 6) if vals else None
        elif a.func == "sum":
            # P1-3：浮点累加也会产生噪声（28992.749999999996），统一保留 6 位
            out[key] = round(out[key], 6)
        elif a.func == "count_distinct":
            out[key] = len(out[key])
    return out


def _transform_dedup(dedup_on: list[str], df: DataFrame) -> DataFrame:
    if not dedup_on:
        dedup_on = [c.name for c in df.schema]
    seen: set[tuple] = set()
    out: list[dict] = []
    for rec in df.records:
        key = tuple(rec.get(f) for f in dedup_on)
        if key not in seen:
            seen.add(key)
            out.append(rec)
    return DataFrame.from_records(out)


def _transform_compute(exprs: list[ComputeExpr], df: DataFrame, overlay: dict[str, Any] | None = None) -> DataFrame:
    if not exprs:
        return df
    overlay = overlay or {}
    out: list[dict] = []
    for rec in df.records:
        r = dict(rec)
        for e in exprs:
            r[e.as_] = safe_eval(e.expr, {**r, **overlay})
        out.append(r)
    return DataFrame.from_records(out)


def _cast(v: Any, cast: str) -> Any:
    if cast == "int":
        return int(v) if v is not None else None
    if cast == "float":
        return float(v) if v is not None else None
    if cast == "str":
        return str(v) if v is not None else None
    if cast == "bool":
        return bool(v) if v is not None else None
    return v


def execute_branch(cfg: BranchConfig, df: DataFrame, overlay: dict[str, Any] | None = None) -> tuple[DataFrame, DataFrame]:
    """返回 (true_frame, false_frame)。overlay 为请求参数上下文。"""
    overlay = overlay or {}
    t_recs: list[dict] = []
    f_recs: list[dict] = []
    for rec in df.records:
        ctx = dict(rec)
        ctx.update(overlay)
        for var, src in cfg.variables.items():
            ctx[var] = resolve_value(src, ctx)
        try:
            matched = bool(safe_eval(cfg.condition, ctx))
        except Exception:
            matched = False
        (t_recs if matched else f_recs).append(rec)
    return DataFrame.from_records(t_recs), DataFrame.from_records(f_recs)


def execute_output(cfg: OutputConfig, df: DataFrame) -> Any:
    """输出节点：字段裁剪/重命名，返回最终 JSON 可序列化对象。"""
    if not cfg.fields:
        records = [dict(r) for r in df.records]
    else:
        records = []
        for rec in df.records:
            records.append({f.as_ or f.field: rec.get(f.field) for f in cfg.fields})
    out: dict[str, Any] = {"records": records, "count": len(records)}
    # W1：上游 SQL 结果被截断时把标记透传——开放端口响应/试运行面板可见
    if df.truncated:
        out["_truncated"] = True
        out["warning"] = df.warning or f"结果超过 {len(records)} 行已截断"
    return out


# ---------- union / constant / script ----------

def _align_schema(frames: list[DataFrame]) -> list[ColumnSchema]:
    """多个数据帧按字段名对齐出统一 schema（缺字段补 null）。"""
    names: list[str] = []
    seen: set[str] = set()
    for df in frames:
        for c in df.schema:
            if c.name not in seen:
                seen.add(c.name)
                names.append(c.name)
    return [ColumnSchema(name=n, type="string") for n in names]


def execute_union(cfg: UnionConfig, frames: list[DataFrame]) -> DataFrame:
    """集合运算：union / intersect / except（多输入）。"""
    frames = [f for f in frames if f.row_count > 0 or not f.schema]
    if not frames:
        return DataFrame.empty()
    if cfg.operation == "union":
        merged = frames[0]
        for df in frames[1:]:
            merged = merged.concat(df)
        # 统一 schema：每条记录补齐缺失字段为 null（避免下游 KeyError）
        names = [c.name for c in merged.schema]
        if names:
            merged.records = [
                {n: r.get(n) for n in names} for r in merged.records
            ]
        return merged
    # intersect / except：以第一个输入为准
    base = frames[0]
    others = frames[1:]
    if not others:
        return base
    other_keys: list[list[tuple]] = []
    for df in others:
        keys = [tuple(sorted((k, repr(v)) for k, v in r.items())) for r in df.records]
        other_keys.append(set(keys))
    if cfg.operation == "intersect":
        out = [
            r for r in base.records
            if all(tuple(sorted((k, repr(v)) for k, v in r.items())) in s for s in other_keys)
        ]
    else:  # except
        out = [
            r for r in base.records
            if not any(tuple(sorted((k, repr(v)) for k, v in r.items())) in s for s in other_keys)
        ]
    return DataFrame.from_records(out)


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


def execute_script(cfg: ScriptConfig, df: DataFrame, overlay: dict[str, Any] | None = None) -> DataFrame:
    """脚本节点：逐条表达式顺序求值，后一条可引用前一条产出的字段。"""
    if not cfg.expressions:
        return df
    overlay = overlay or {}
    out: list[dict] = []
    for rec in df.records:
        r = dict(rec)
        for e in cfg.expressions:
            r[e.as_] = safe_eval(e.expr, {**r, **overlay})
        out.append(r)
    return DataFrame.from_records(out)
