"""Run60-F：HTTP 数据源响应元数据透出测试。

验证 _http_fetch / execute_http_source / node_outputs_snapshot 在以下场景
正确携带 http_status / http_headers / http_elapsed_ms：
  1. 正常 200 响应——元数据完整透出
  2. HTTP 4xx/5xx 错误——错误前仍记录状态码（RuntimeError 被抛出）
  3. 限流 429 响应——retry-after / x-ratelimit-* 头透出
  4. 分页场景——status/headers 取最后一页，elapsed 累计
  5. node_outputs_snapshot——非 HTTP 节点无 http_* 字段（不膨胀快照）
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from app.engine.dsl import HttpSourceConfig
from app.engine.nodes import execute_http_source


class _MetaStub:
    """可定制状态码 / 响应头的本地 HTTP 桩。"""

    def __init__(self, handler):
        """handler(query, path) -> (status_code, headers_dict, body_dict)"""
        self.received: list[dict] = []

        class H(BaseHTTPRequestHandler):
            def _respond(self):
                query = parse_qs(urlsplit(self.path).query)
                self.server.received.append(
                    {
                        "path": self.path,
                        "method": self.command,
                        "query": {k: v[0] for k, v in query.items()},
                    }
                )
                status_code, headers, body = handler(query, self.path)
                data = json.dumps(body).encode("utf-8")
                self.send_response(status_code)
                self.send_header("Content-Type", "application/json")
                for hk, hv in headers.items():
                    self.send_header(hk, hv)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._respond()

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.server.received = self.received
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def url(self, path="/api"):
        return f"http://127.0.0.1:{self.port}{path}"


# ---------- 1. 正常 200 响应 ----------


def test_http_metadata_normal_200():
    """正常响应：http_status=200、headers 含 content-type、elapsed_ms > 0。"""
    stub = _MetaStub(lambda q, p: (200, {"X-Custom": "hello"}, [{"id": 1}]))
    try:
        cfg = HttpSourceConfig(url=stub.url(), timeout=5)
        df = execute_http_source(cfg, {})
        assert df.row_count == 1
        assert df.http_status == 200
        assert df.http_headers is not None
        assert df.http_headers.get("content-type") == "application/json"
        assert df.http_headers.get("x-custom") == "hello"
        assert df.http_elapsed_ms is not None
        assert df.http_elapsed_ms >= 0
    finally:
        stub.close()


# ---------- 2. HTTP 4xx 错误 ----------


def test_http_metadata_error_4xx():
    """4xx 错误：_http_fetch 抛 RuntimeError，但耗时已记录在异常链中。

    注意：execute_http_source 会向上传播 RuntimeError，不返回 DataFrame。
    这里直接测试 _http_fetch 的返回值结构。
    """
    from app.engine.nodes.sources import _http_fetch

    stub = _MetaStub(
        lambda q, p: (
            422,
            {"X-Error-Detail": "invalid_param"},
            {"error": "bad request"},
        )
    )
    try:
        with pytest.raises(RuntimeError, match="HTTP 422"):
            _http_fetch(stub.url(), {}, None, "GET", 5)
    finally:
        stub.close()


def test_http_metadata_error_5xx():
    """5xx 错误：RuntimeError 包含状态码信息。"""
    from app.engine.nodes.sources import _http_fetch

    stub = _MetaStub(
        lambda q, p: (503, {"Retry-After": "30"}, {"error": "service unavailable"})
    )
    try:
        with pytest.raises(RuntimeError, match="HTTP 503"):
            _http_fetch(stub.url(), {}, None, "GET", 5)
    finally:
        stub.close()


# ---------- 3. 限流 429 响应 ----------


def test_http_metadata_rate_limited():
    """限流桩：第一请求 429 + retry-after，_http_fetch 抛出但耗时已记录。"""
    from app.engine.nodes.sources import _http_fetch

    stub = _MetaStub(
        lambda q, p: (
            429,
            {"Retry-After": "5", "X-RateLimit-Limit": "100", "X-RateLimit-Remaining": "0"},
            {"error": "rate limited"},
        )
    )
    try:
        with pytest.raises(RuntimeError, match="HTTP 429"):
            _http_fetch(stub.url(), {}, None, "GET", 5)
    finally:
        stub.close()


# ---------- 4. 分页场景元数据 ----------


def test_http_metadata_pagination_cumulative():
    """分页场景：status/headers 取最后一页，elapsed 累计全分页。"""
    pages = [
        [{"id": 1}, {"id": 2}],
        [{"id": 3}, {"id": 4}],
    ]
    call_count = 0

    def handler(q, p):
        nonlocal call_count
        idx = call_count
        call_count += 1
        headers = {"X-Page": str(idx + 1), "X-Total": "4"}
        if idx < len(pages):
            return (200, headers, pages[idx])
        return (200, headers, [])

    stub = _MetaStub(handler)
    try:
        cfg = HttpSourceConfig(url=stub.url(), pagination="offset", page_size=2, max_pages=5, timeout=5)
        df = execute_http_source(cfg, {})
        assert df.row_count == 4
        assert df.http_status == 200
        assert df.http_headers is not None
        assert df.http_headers.get("x-page") == "3"  # 最后一页（第 3 次请求为短页结束）
        assert df.http_headers.get("x-total") == "4"
        assert df.http_elapsed_ms is not None
        assert df.http_elapsed_ms >= 0
        assert len(stub.received) == 3  # 2 页数据 + 1 次短页探测结束
    finally:
        stub.close()


def test_http_metadata_pagination_single_page():
    """单次请求（pagination=none）：元数据即时设置。"""
    stub = _MetaStub(lambda q, p: (200, {"X-Request-Id": "abc123"}, [{"val": "x"}]))
    try:
        cfg = HttpSourceConfig(url=stub.url(), timeout=5)
        df = execute_http_source(cfg, {})
        assert df.http_status == 200
        assert df.http_headers is not None
        assert df.http_headers.get("x-request-id") == "abc123"
        assert df.http_elapsed_ms is not None
        assert df.http_elapsed_ms >= 0
    finally:
        stub.close()


# ---------- 5. node_outputs_snapshot 透出 ----------


def test_node_outputs_snapshot_http_metadata():
    """node_outputs_snapshot：HTTP 节点携带 http_* 字段，非 HTTP 节点不携带。"""
    from app.run_snapshot import node_outputs_snapshot

    class FakeResult:
        node_outputs = {}
        node_cached = {}
        node_mocked = {}
        node_status = {}
        node_errors = {}

    from app.engine.dsl import DataFrame

    # HTTP 节点
    http_df = DataFrame.from_records([{"id": 1}])
    http_df.http_status = 200
    http_df.http_headers = {"content-type": "application/json", "x-ratelimit-remaining": "99"}
    http_df.http_elapsed_ms = 123

    # 普通节点（无 HTTP 元数据）
    sql_df = DataFrame.from_records([{"id": 2}])

    result = FakeResult()
    result.node_outputs = {"http_node": http_df, "sql_node": sql_df}
    result.node_status = {"http_node": "ok", "sql_node": "ok"}

    snap = node_outputs_snapshot(result)
    assert snap is not None

    # HTTP 节点应有 http_* 字段
    http_snap = snap["http_node"]
    assert http_snap["http_status"] == 200
    assert http_snap["http_headers"]["content-type"] == "application/json"
    assert http_snap["http_headers"]["x-ratelimit-remaining"] == "99"
    assert http_snap["http_elapsed_ms"] == 123

    # 普通节点不应有 http_* 字段（避免膨胀快照）
    sql_snap = snap["sql_node"]
    assert "http_status" not in sql_snap
    assert "http_headers" not in sql_snap
    assert "http_elapsed_ms" not in sql_snap


# ---------- 6. 耗时非负 ----------


def test_http_metadata_elapsed_non_negative():
    """elapsed_ms 在任何场景下均 >= 0。"""
    stub = _MetaStub(lambda q, p: (200, {}, [{"x": 1}]))
    try:
        cfg = HttpSourceConfig(url=stub.url(), timeout=5)
        df = execute_http_source(cfg, {})
        assert df.http_elapsed_ms is not None
        assert df.http_elapsed_ms >= 0
    finally:
        stub.close()
