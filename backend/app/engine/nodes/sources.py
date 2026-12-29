'''数据源节点执行器：start / sql_source / http_source / csv_source / excel_source / constant / form_source。
从 nodes.py 拆分（A6 结构优化）。'''
from __future__ import annotations

import csv
import io
import json
import random
import ssl
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from typing import Any, Callable
from urllib.parse import quote

import sqlparse
from sqlalchemy import text
from sqlparse import sql as _sql
from sqlparse.tokens import DML, Keyword, Punctuation, Wildcard

from ..dsl import (
    ColumnSchema, ConstantConfig, CsvSourceConfig, DataFrame, ExcelSourceConfig,
    FormSourceConfig, HttpSourceConfig, MockColumn, RunCancelled, SqlSourceConfig,
    StartConfig, clean_value,
)
from ..sqlguard import validate_readonly_sql
from ..lineage import FileRows, Lineage
from .file_import import _decode_csv_text, _text, file_revision, mapped_source
from .common import (
    ConnectionProvider, FileProvider, _coerce_cell, _coerce_param,
    _coerce_xlsx_cell, _get_path, render_sql_final, render_sql_template,
    render_text_template, safe_eval,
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


def execute_sql_source(
    cfg: SqlSourceConfig,
    params: dict[str, Any],
    provider: ConnectionProvider,
    flow_id: int | None = None,
    node_id: str | None = None,
    cancel_check: Callable[[], bool] | None = None,
    sql_sink: Callable[[str], None] | None = None,
) -> DataFrame:
    """SQL 数据源执行。

    W8 示例数据（mock）模式：cfg.mock_rows > 0 时不连接数据库，按字段字典
    （cfg.mock_columns，缺省从 SQL SELECT 列表解析列名）生成 N 行确定性假数据，
    种子 = flow_id + node_id，同参同结果、可复现。

    L2 协作式取消：cancel_check 非空时，分批读取循环内每 500 行检查一次，
    命中抛 RunCancelled（大结果集可在读取中途被取消，无需等查询跑完）。

    Run32-B：sql_sink 非空时，在 validate + render 成功后回调「参数渲染后的
    最终 SQL」（字面量内联版，供运行详情回显）。mock 模式不执行 SQL，不回调。
    """
    if cfg.mock_rows > 0:
        return execute_sql_source_mock(cfg, flow_id, node_id)
    validate_readonly_sql(cfg.sql)
    sql, binds = render_sql_template(cfg.sql, cfg.params, params)
    # Run32-B：渲染后的最终 SQL 回显（含参数真实值——敏感数据，仅 owner/管理员
    # 可见，见 routers/runs.py get_run；此处只回显模板渲染结果，不涉及 LIMIT 包装）
    if sql_sink is not None:
        sql_sink(render_sql_final(cfg.sql, cfg.params, params))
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
                rows: list[dict] = []
                for i, row in enumerate(result.mappings()):
                    rows.append(dict(row))
                    # L2：每 500 行一个取消检查点（大结果集中途可取消）
                    if cancel_check is not None and i % 500 == 0 and cancel_check():
                        raise RunCancelled("运行已取消")
            finally:
                _set_statement_timeout(conn, None)  # 归还连接前复位，避免污染连接池
        return rows

    records = _with_timeout(_fetch, timeout_s) if timeout_s is not None else _fetch()
    truncated = max_rows is not None and len(records) > max_rows
    if truncated:
        records = records[:max_rows]

    df = DataFrame.from_records(records)
    if truncated:
        df.truncated = True
        df.warning = f"结果超过 {max_rows} 行已截断"
    return df


# ---------- sql_source mock（W8：示例数据模式，无库跑通流程） ----------

def parse_select_columns(sql: str) -> list[str]:
    """从 SELECT 投影列表解析列名（mock 模式未声明字段字典时的兜底）。

    支持：裸列名、表前缀列（t.amount → amount）、别名（x AS y / x y → y）、
    函数/表达式（COUNT(*) → count）。解析失败或 SELECT * 返回空列表。
    """
    if not sql or not sql.strip():
        return []
    try:
        stmt = sqlparse.parse(sql)[0]
    except Exception:  # noqa: BLE001 —— 解析失败不影响 mock 生成（字段字典缺省为空）
        return []
    tokens = [t for t in stmt.tokens if not t.is_whitespace and not _is_comment(t)]
    sel_idx = next(
        (i for i, t in enumerate(tokens) if t.ttype is DML and t.value.upper() == "SELECT"),
        None,
    )
    if sel_idx is None:
        return []

    def _name(tok) -> str | None:
        if tok.ttype is Wildcard:
            return None
        alias = tok.get_alias() if isinstance(tok, (_sql.Identifier, _sql.IdentifierList)) else None
        raw = alias or (tok.get_real_name() or tok.get_name() if isinstance(tok, _sql.Identifier) else None)
        if not raw:
            return None
        return raw.strip().strip('"`[]\'').rstrip("]").strip()

    for t in tokens[sel_idx + 1:]:
        # SELECT 后第一个有效 token 即投影列表；遇到 FROM/关键字说明没有投影列
        if t.ttype in (Keyword, DML) and t.value.upper() in ("FROM", "INTO", "WHERE", "GROUP", "ORDER", "LIMIT"):
            break
        if isinstance(t, _sql.IdentifierList):
            names: list[str] = []
            for item in t.tokens:
                if item.is_whitespace or (item.ttype is Punctuation and item.value == ","):
                    continue
                if item.ttype in (Keyword, DML):  # 子查询等复杂结构：直接跳过该 token
                    continue
                n = _name(item)
                if n is not None:
                    names.append(n)
            return names
        n = _name(t)
        if n is not None:
            return [n]
        # 非 Identifier 的裸 token（如 * 或表达式）：不再深入，交给后续投影 token
        if t.ttype not in (Keyword, DML):
            continue
        break
    return []


def _is_comment(t) -> bool:
    return t.ttype in (sqlparse.tokens.Comment.Single, sqlparse.tokens.Comment.Multi) or (
        getattr(t, "ttype", None) is not None and "Comment" in str(t.ttype)
    )


def _mock_columns(cfg: SqlSourceConfig) -> list[MockColumn]:
    """字段字典：优先 cfg.mock_columns，缺省从 SQL SELECT 列表解析（类型默认 string）。"""
    if cfg.mock_columns:
        return list(cfg.mock_columns)
    names = parse_select_columns(cfg.sql) or ["col"]
    return [MockColumn(name=n, type="string") for n in names]


def _mock_value(col_type: str, name: str, idx: int, rng: random.Random, today: date) -> Any:
    """按字段类型生成假值：数字范围合理、日期近 90 天、字符串「字段名_序号」。"""
    if col_type == "number":
        return rng.randint(1, 9999)
    if col_type == "date":
        return (today - timedelta(days=rng.randint(0, 90))).isoformat()
    if col_type == "bool":
        return rng.choice([True, False])
    return f"{name}_{idx}"


def execute_sql_source_mock(cfg: SqlSourceConfig, flow_id: int | None, node_id: str | None) -> DataFrame:
    """生成 N 行确定性假数据，不连接数据库。

    种子 = flow_id + node_id：同一流程同一节点每次生成完全一致的结果，
    换节点/换流程则数据不同（演示时可观察差异）。
    """
    columns = _mock_columns(cfg)
    rng = random.Random(f"{flow_id}:{node_id}")
    today = datetime.now().date()
    records = [
        {c.name: _mock_value(c.type, c.name, i, rng, today) for c in columns}
        for i in range(cfg.mock_rows)
    ]
    return DataFrame.from_records(records)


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

# Run38-A：分页抓取累计行数硬上限（复用 SQL 护栏 max_rows 的截断语义）
_MAX_HTTP_ROWS = 50_000


def _http_fetch(
    url: str,
    headers: dict[str, str],
    data: bytes | None,
    method: str,
    timeout: float,
    ssl_verify: bool = True,
) -> tuple[int, bytes, dict[str, str], int]:
    """单次 HTTP 请求 → (status, raw, response_headers, elapsed_ms)。错误统一转可读 RuntimeError。

    ssl_verify=False 时以 CERT_NONE 上下文跳过证书校验（Run39-C：内网自签证书
    HTTPS API 场景；默认开启校验，仅限可信环境）。

    Run60-F：返回响应头（dict[str, str]，小写键名）和耗时毫秒，供调用方
    将 HTTP 元数据透出到 DataFrame / node_outputs 摘要。
    """
    import time as _time

    t0 = _time.monotonic()
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    if ssl_verify:
        opener = urllib.request.build_opener()
    else:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx))
    try:
        with opener.open(req, timeout=timeout) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            raw = resp.read()
            elapsed_ms = int((_time.monotonic() - t0) * 1000)
            return resp.status, raw, resp_headers, elapsed_ms
    except urllib.error.HTTPError as exc:
        resp_headers = {k.lower(): v for k, v in exc.headers.items()}
        detail = exc.read()[:300].decode("utf-8", errors="replace")
        elapsed_ms = int((_time.monotonic() - t0) * 1000)
        # HTTPError 同样携带响应头和耗时（限流场景 429/503 等需要 Retry-After 等头信息）
        raise RuntimeError(f"HTTP {exc.code}: {exc.reason}（{detail}）") from exc
    except urllib.error.URLError as exc:
        reason = exc.reason
        elapsed_ms = int((_time.monotonic() - t0) * 1000)
        if isinstance(reason, ssl.SSLError):
            raise RuntimeError(
                f"请求失败（证书验证失败，可在属性面板关闭 SSL 验证，仅限内网可信环境）: {reason}"
            ) from exc
        raise RuntimeError(f"请求失败: {reason}") from exc
    except TimeoutError as exc:
        elapsed_ms = int((_time.monotonic() - t0) * 1000)
        raise RuntimeError(f"请求超时（{timeout}s）") from exc


def _parse_http_response(raw: bytes, status: int, cfg: HttpSourceConfig) -> tuple[Any, list[dict]]:
    """解析单页响应 → (完整 payload, records)。

    records 按 data_path + 数组/对象规则提取（Run38-A 把原有单页解析逻辑
    提为内部函数，分页循环内每页复用）；payload 为原始解析结果，
    供分页游标 / 下一页 URL 探测使用。
    """
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        snippet = raw[:200].decode("utf-8", errors="replace")
        raise RuntimeError(f"响应不是合法 JSON（HTTP {status}）: {snippet}") from exc

    if cfg.data_path.strip():
        try:
            view = _get_path(payload, cfg.data_path.strip())
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
    else:
        view = payload

    if isinstance(view, list):
        records = [r for r in view if isinstance(r, dict)]
        if len(records) != len(view):
            raise RuntimeError("HTTP 响应数组含非对象元素，无法转为数据帧")
    elif isinstance(view, dict):
        records = [view]
    else:
        raise RuntimeError("HTTP 响应既不是对象也不是数组，无法转为数据帧")
    return payload, records


def _execute_http_single(
    cfg: HttpSourceConfig, params: dict[str, Any], extra_headers: dict[str, str] | None = None
) -> DataFrame:
    """分页关闭（pagination=none）时的单次请求路径：保持 Run38-A 之前行为。

    Run50-A：extra_headers 非空时合并到出站请求头（用户头覆盖节点同名配置头，
    含 Content-Type 默认值——用户显式设置即生效，未设置仍回落 JSON 默认）。

    Run60-F：响应元数据（status_code / headers / elapsed_ms）透出到 DataFrame，
    供 node_outputs 摘要展示。
    """
    url = render_text_template(cfg.url, cfg.params, params)
    # URL 中的非 ASCII 字符（如中文参数值）百分号编码，避免请求行编码失败
    url = quote(url, safe="/:?&=#%+,-.@~'")
    headers = {k: render_text_template(v, cfg.params, params) for k, v in cfg.headers.items()}
    if extra_headers:
        headers.update(extra_headers)
    data: bytes | None = None
    if cfg.method in ("POST", "PUT", "PATCH") and cfg.body.strip():
        body_text = render_text_template(cfg.body, cfg.params, params)
        data = body_text.encode("utf-8")
        headers.setdefault("Content-Type", "application/json")

    status, raw, resp_headers, elapsed_ms = _http_fetch(
        url, headers, data, cfg.method, cfg.timeout, cfg.ssl_verify
    )
    _, records = _parse_http_response(raw, status, cfg)
    df = DataFrame.from_records(records)
    df.http_status = status
    df.http_headers = resp_headers
    df.http_elapsed_ms = elapsed_ms
    return df


def _set_query_param(url: str, name: str, value: str) -> str:
    """在 URL 查询串中追加或替换 name=value，其它参数原样保留（不重编码）。"""
    from urllib.parse import urlsplit, urlunsplit

    parts = urlsplit(url)
    query = parts.query
    encoded = quote(str(value), safe="")
    prefix = name + "="
    if not query:
        new_query = prefix + encoded
    else:
        segs = query.split("&")
        replaced = False
        for i, seg in enumerate(segs):
            if seg.startswith(prefix):
                segs[i] = prefix + encoded
                replaced = True
        if not replaced:
            segs.append(prefix + encoded)
        new_query = "&".join(segs)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, parts.fragment))


def _as_str(v: Any) -> str:
    """标量（str/int/float）转字符串；空值/容器返回空串（视为无游标/无 URL）。"""
    if v is None or not isinstance(v, (str, int, float)):
        return ""
    s = str(v)
    return s if s else ""


# cursor 模式游标探测键（根对象与 data 子对象逐键探测）
_CURSOR_KEYS = ("next_cursor", "nextCursor", "next_page_token", "nextPageToken", "next", "cursor")


def _find_cursor(payload: Any) -> str:
    """从响应探测下一页游标：根对象与常见的 data 包装子对象。"""
    if not isinstance(payload, dict):
        return ""
    scopes = [payload]
    data = payload.get("data")
    if isinstance(data, dict):
        scopes.append(data)
    for scope in scopes:
        for key in _CURSOR_KEYS:
            v = _as_str(scope.get(key))
            if v:
                return v
    return ""


def _find_next_url(payload: Any, path: str) -> str:
    """按点分路径取下一页完整 URL；路径为空时自动探测 next / next_url / links.next。"""
    if path.strip():
        try:
            return _as_str(_get_path(payload, path.strip()))
        except ValueError:
            return ""
    if not isinstance(payload, dict):
        return ""
    for key in ("next_url", "next"):
        v = _as_str(payload.get(key))
        if v:
            return v
    links = payload.get("links")
    if isinstance(links, dict):
        v = _as_str(links.get("next"))
        if v:
            return v
    return ""


def execute_http_source(
    cfg: HttpSourceConfig,
    params: dict[str, Any],
    extra_headers: dict[str, str] | None = None,
) -> DataFrame:
    """HTTP 数据源执行：单次请求（none）或分页循环抓取（offset/cursor/next_url）。

    Run50-A：extra_headers 非空时每轮出站请求合并携带（用户头覆盖节点同名
    配置头），供 Webhook 投递的目标系统鉴权。

    Run38-A 分页语义：
      - offset：每轮 URL 写 offset_param（偏移 = 页序号×page_size）或 page_param
        （页码 1/2/3…）；page_size > 0 时同时写 page_size_param=page_size。
        返回行数 < page_size（页大小 0 时按空页）或达到 max_pages 停止。
      - cursor：每轮把上一轮响应探测到的游标写入 cursor_param；无游标停止。
      - next_url：按 next_url_path 取响应中下一页完整 URL 直接请求；无值停止；
        下一页 URL 与当前 URL 字节相同立即停止并 warning（防死循环）。
    每轮 records 全部拼进同一 DataFrame；累计超 5 万行截断并置 warning；
    达到 max_pages 置 warning「已达最大页数 N」。
    """
    if cfg.pagination == "none":
        return _execute_http_single(cfg, params, extra_headers)

    max_pages = cfg.max_pages or 1
    page_size = cfg.page_size or 0
    mode = cfg.pagination
    page_idx = 0
    done = False
    truncated = False
    warnings: list[str] = []
    all_records: list[dict] = []
    next_url: str | None = None  # next_url 模式：服务端给出的下一页完整 URL
    cursor: str = ""  # cursor 模式：上一轮响应探测出的游标
    # Run60-F：分页元数据累加器——status/headers 取最后一页，elapsed 累计全分页
    last_status: int = 0
    last_headers: dict[str, str] = {}
    total_elapsed_ms: int = 0

    while page_idx < max_pages:
        # 每轮渲染 url/headers/body（模板沿用 render_text_template）
        url = render_text_template(cfg.url, cfg.params, params)
        url = quote(url, safe="/:?&=#%+,-.@~'")
        if mode == "offset":
            if cfg.page_param.strip():
                url = _set_query_param(url, cfg.page_param.strip(), str(page_idx + 1))
            elif page_size > 0:
                url = _set_query_param(url, cfg.offset_param, str(page_idx * page_size))
            else:
                # 页大小未知（用接口默认）：按页码递增写入 offset_param，避免重复请求
                url = _set_query_param(url, cfg.offset_param, str(page_idx + 1))
            if page_size > 0:
                url = _set_query_param(url, cfg.page_size_param or "limit", str(page_size))
        elif mode == "cursor":
            if cursor:
                url = _set_query_param(url, cfg.cursor_param, cursor)
        elif mode == "next_url" and next_url is not None:
            url = next_url  # 服务端给出的完整 URL，直接请求（不再套模板/编码）
        headers = {k: render_text_template(v, cfg.params, params) for k, v in cfg.headers.items()}
        if extra_headers:
            headers.update(extra_headers)
        data: bytes | None = None
        if cfg.method in ("POST", "PUT", "PATCH") and cfg.body.strip():
            body_text = render_text_template(cfg.body, cfg.params, params)
            data = body_text.encode("utf-8")
            headers.setdefault("Content-Type", "application/json")

        status, raw, resp_headers, elapsed_ms = _http_fetch(
            url, headers, data, cfg.method, cfg.timeout, cfg.ssl_verify
        )
        payload, records = _parse_http_response(raw, status, cfg)

        all_records.extend(records)
        # Run60-F：累积分页元数据——last_status/last_headers 取最后一页，总耗时累加
        last_status = status
        last_headers = resp_headers
        total_elapsed_ms += elapsed_ms
        if len(all_records) > _MAX_HTTP_ROWS:
            all_records = all_records[:_MAX_HTTP_ROWS]
            truncated = True
            warnings.append(f"结果超过 {_MAX_HTTP_ROWS} 行已截断")
            done = True
            break

        if mode == "offset":
            if page_size > 0:
                if len(records) < page_size:
                    done = True
                    break
            elif not records:
                done = True
                break
        elif mode == "cursor":
            cursor = _find_cursor(payload)
            if not cursor:
                done = True
                break
        elif mode == "next_url":
            next_url = _find_next_url(payload, cfg.next_url_path)
            if not next_url:
                done = True
                break
            if next_url == url:
                warnings.append("下一页 URL 与当前 URL 相同，已停止分页（防死循环）")
                done = True
                break
        page_idx += 1

    if not done:
        warnings.append(f"已达最大页数 {max_pages}")

    df = DataFrame.from_records(all_records)
    # Run60-F：分页场景元数据——status/headers 取最后一页，elapsed 为全分页累计耗时
    df.http_status = last_status
    df.http_headers = last_headers
    df.http_elapsed_ms = total_elapsed_ms
    if truncated:
        df.truncated = True
    if warnings:
        df.warning = "；".join(warnings)
    return df


# ---------- csv_source ----------

def _csv_rows(text: str, delimiter: str = ","):
    """文件上传校验与 CSV 节点共用分隔符、空行和引号内换行规则。"""
    with io.StringIO(text) as stream:
        reader = csv.reader(stream, delimiter=delimiter or ",")
        line = 1
        for row in reader:
            if any(cell.strip() for cell in row):
                yield line, row
            # 引号内可能有换行，下一条记录的首行取决于 reader 实际读到的位置。
            line = reader.line_num + 1


def validate_csv_upload(content: bytes) -> None:
    """按运行期的自动编码逐行读到末尾，保留 CSV 解析错误，不构造整表数据帧。"""
    text, _ = _decode_csv_text(content)
    if not text.strip():
        return
    for _ in _csv_rows(text):
        pass


def execute_csv_source(
    cfg: CsvSourceConfig, *, origin: FileRows | None = None, revision: str = "",
) -> DataFrame:
    """粘贴 CSV（cfg.csv_text 已是 str）→ 数据帧。

    cfg.encoding 仅对「字节流形式的 CSV」有意义（excel_source 文件节点在
    parse_excel_bytes 里解码成文本后才走到这里）；字符串输入无编码问题，
    显式/auto 编码均不影响结果，保持既有行为。
    """
    if not cfg.csv_text.strip():
        return DataFrame.empty()
    rows = []
    for line, row in _csv_rows(cfg.csv_text, cfg.delimiter):
        if origin is not None and rows:
            origin.rows.append(line)
        rows.append(row)
    if not rows:
        return DataFrame.empty()

    if cfg.has_header:
        header = [h.strip() for h in rows[0]]
        if origin is not None:
            origin.bind(revision, "", {
                name: (i, name.removeprefix("\ufeff") if i == 0 else name)
                for i, name in enumerate(header)
            })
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
    content: bytes,
    filename: str,
    sheet: str = "",
    has_header: bool = True,
    encoding: str = "auto",
    *,
    origin: FileRows | None = None,
) -> DataFrame:
    """把上传文件字节解析成数据帧。xlsx 用 openpyxl；csv 用内置 csv 模块。

    解析规则与 csv_source 一致：首行可作列名、单元格自动识别 int/float/字符串。
    sheet 为空取第一个 sheet（仅 xlsx）；超过 5 万行截断并保留提示字段。
    encoding 仅 .csv 分支生效（auto=自动检测，显式编码失败报可读错误）；
    xlsx 忽略 encoding，行为不变。编码探测失败/宽松解码的 warning 挂
    DataFrame.warning（与截断 warning 同机制，运行详情可见）。
    """
    lower = filename.lower()
    if lower.endswith(".csv"):
        text, warning = _decode_csv_text(content, encoding)
        df = execute_csv_source(
            CsvSourceConfig(csv_text=text, delimiter=",", has_header=has_header, encoding=encoding),
            origin=origin,
            revision=file_revision(content, encoding=encoding) if origin is not None else "",
        )
        if warning:
            df.warning = warning
        return df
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
        for line, row in enumerate(ws.iter_rows(values_only=True), 1):
            values = list(row)
            if any(v is not None and str(v).strip() != "" for v in values):
                if origin is not None and rows:
                    origin.rows.append(line)
                rows.append(values)
            if len(rows) > 50_000:
                break
    finally:
        wb.close()

    if not rows:
        return DataFrame.empty()
    if has_header:
        header = [str(h).strip() if h is not None else f"col{i}" for i, h in enumerate(rows[0])]
        if origin is not None:
            origin.bind(file_revision(content, sheet=ws.title), ws.title, {
                name: (i, _text(rows[0][i]).strip()) for i, name in enumerate(header)
            })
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


def execute_excel_source(
    cfg: ExcelSourceConfig, file_provider: FileProvider, *, source_node_id: str | None = None,
) -> DataFrame:
    if not cfg.file_id:
        raise RuntimeError("未选择文件：请先在属性面板上传 Excel/CSV 文件")
    content = file_provider(cfg.file_id)
    origin = FileRows(source_node_id, cfg.file_id) if source_node_id and cfg.has_header else None
    if cfg.import_spec is not None:
        frame = mapped_source(content, cfg, origin=origin)
    else:
        frame = parse_excel_bytes(
            content, cfg.filename or "data.xlsx", cfg.sheet, cfg.has_header, cfg.encoding,
            origin=origin,
        )
    if origin is not None and len(origin.rows) == frame.row_count:
        frame._lineage = origin
    elif source_node_id:
        # 无表头的历史配置无法安全打开单元格，仍需屏蔽下游转换异常的原值。
        frame._lineage = Lineage()
    return frame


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


def execute_form_source(
    cfg: FormSourceConfig,
    db: Any,
    params: dict[str, Any] | None = None,
) -> DataFrame:
    """表单回复 → DataFrame（Run65-P1-5，与 csv_source 同级数据源）。

    查询 form_responses 表，按 mode 过滤后展平 answers JSON → 扁平行。
    - all: 全部回复
    - recent: 倒序取最近 limit 条
    - since: 增量读取（cfg.since_time 或 params["since"] ISO 时间戳）
    include_metadata=True 时追加 _submitted_at / _response_id / _ip 列。
    filter 为 safe_eval 沙箱表达式，对展平后每行过滤（True 保留）。
    fields 非空时仅投影指定列（含元数据列需显式列出）。
    """
    from sqlalchemy import asc, desc

    from ...models.forms import FormResponse  # 延迟导入避免循环

    params = params or {}
    columns = [FormResponse.answers]
    if cfg.include_metadata:
        columns.extend((FormResponse.id, FormResponse.created_at, FormResponse.respondent_ip))
    q = db.query(*columns).filter(
        FormResponse.form_id == cfg.form_id, FormResponse.deleted_at.is_(None)
    )

    # ── mode 过滤 ──
    since_str = cfg.since_time or params.get("since", "")
    if cfg.mode == "since" and since_str:
        try:
            since_dt = datetime.fromisoformat(since_str)
        except (ValueError, TypeError):
            raise ValueError(
                f"since 时间格式无效: {since_str}（需 ISO 格式，如 2026-01-01T00:00:00）"
            )
        q = q.filter(FormResponse.created_at >= since_dt)
    if cfg.mode == "recent":
        q = q.order_by(desc(FormResponse.created_at))
        if cfg.limit > 0:
            q = q.limit(cfg.limit)
    else:
        q = q.order_by(asc(FormResponse.created_at))
        if cfg.limit > 0:
            q = q.limit(cfg.limit)

    # 按批读取，不为全部回复保留 ORM 对象。过滤仍能使用投影前的字段。
    flat_records: list[dict[str, Any]] = []
    for resp in q.yield_per(500):
        rec: dict[str, Any] = {}
        # answers 展开：{field_id: value} → 每个 field_id 一列
        answers = resp.answers or {}
        if isinstance(answers, dict):
            rec.update(answers)
        # 元数据列
        if cfg.include_metadata:
            rec["_submitted_at"] = resp.created_at.isoformat() if resp.created_at else ""
            rec["_response_id"] = resp.id
            rec["_ip"] = resp.respondent_ip or ""
        if cfg.filter:
            try:
                if not safe_eval(cfg.filter, rec):
                    continue
            except Exception:
                # filter 表达式求值失败（变量不存在/类型错误）→ 保留该行
                pass
        flat_records.append({f: rec.get(f) for f in cfg.fields} if cfg.fields else rec)

    if not flat_records:
        return DataFrame.empty()
    return DataFrame.from_records(flat_records)


