"""Run38-A：HTTP 数据源分页抓取（offset / cursor / next_url 三模式）测试。

用本地 http.server 桩覆盖：
  - none 模式（老 DSL 零感知）单次请求
  - offset 两页拼接（3+3+2）、offset/limit 参数逐轮写入、短页自然结束
  - offset + page_param 按页码翻页
  - cursor 两页（next_cursor 写入 cursor 参数，无游标停止）
  - next_url 两页（自动探测 next_url / 显式 next_url_path 点分路径）
  - max_pages 截断 warning（已达最大页数 N）
  - next_url 同 URL 死循环保护（立即停止 + warning）
  - 累计行数超上限截断（monkeypatch _MAX_HTTP_ROWS）
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

from app.engine.dsl import HttpSourceConfig
from app.engine.nodes import execute_http_source


class _PagedStub:
    """本地分页桩：handler(query) -> 响应体 JSON；记录收到的请求。"""

    def __init__(self, handler):
        self.received: list[dict] = []

        class H(BaseHTTPRequestHandler):
            def _respond(self):
                query = parse_qs(urlsplit(self.path).query)
                self.server.received.append(
                    {
                        "path": self.path,
                        "method": self.command,
                        "query": {k: v[0] for k, v in query.items()},
                        "body": self.rfile.read(
                            int(self.headers.get("Content-Length", 0))
                        ).decode("utf-8", errors="replace"),
                    }
                )
                payload = handler(query)
                data = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._respond()

            def log_message(self, *args):  # 静默
                pass

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.server.received = self.received
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def url(self, path="/api"):  # noqa: A003
        return f"http://127.0.0.1:{self.port}{path}"


def test_pagination_none_single_page():
    """老 DSL（无 pagination 字段）走单次请求路径：默认关闭、行为不变。"""
    items = [{"id": i} for i in range(5)]
    stub = _PagedStub(lambda q: items)
    try:
        cfg = HttpSourceConfig(url=stub.url(), timeout=5)
        assert cfg.pagination == "none"
        df = execute_http_source(cfg, {})
        assert df.row_count == 5
        assert len(stub.received) == 1
        assert df.warning == ""
    finally:
        stub.close()


def test_pagination_offset_pages_join():
    """offset 模式：3+3+2 三页拼接，offset/limit 逐轮写入，短页自然结束无 warning。"""
    all_items = [{"id": i, "name": f"n{i}"} for i in range(8)]

    def handler(q):
        offset = int(q.get("offset", ["0"])[0])
        limit = int(q.get("limit", ["3"])[0])
        return all_items[offset:offset + limit]

    stub = _PagedStub(handler)
    try:
        cfg = HttpSourceConfig(url=stub.url(), pagination="offset", page_size=3, max_pages=10, timeout=5)
        df = execute_http_source(cfg, {})
        assert df.row_count == 8
        assert [r["id"] for r in df.records] == list(range(8))
        assert len(stub.received) == 3
        assert stub.received[0]["query"] == {"offset": "0", "limit": "3"}
        assert stub.received[1]["query"] == {"offset": "3", "limit": "3"}
        assert stub.received[2]["query"] == {"offset": "6", "limit": "3"}
        assert df.warning == ""
    finally:
        stub.close()


def test_pagination_offset_page_param_mode():
    """offset 模式 + page_param：按页码 1/2/3… 翻页（2+2+1 短页结束）。"""
    all_items = [{"id": i} for i in range(5)]

    def handler(q):
        page = int(q.get("page", ["1"])[0])
        start = (page - 1) * 2
        return all_items[start:start + 2]

    stub = _PagedStub(handler)
    try:
        cfg = HttpSourceConfig(
            url=stub.url(), pagination="offset", page_size=2, page_param="page", max_pages=10, timeout=5
        )
        df = execute_http_source(cfg, {})
        assert [r["id"] for r in df.records] == [0, 1, 2, 3, 4]
        assert len(stub.received) == 3
        assert stub.received[0]["query"] == {"page": "1", "limit": "2"}
        assert stub.received[1]["query"] == {"page": "2", "limit": "2"}
        assert stub.received[2]["query"] == {"page": "3", "limit": "2"}
        assert df.warning == ""
    finally:
        stub.close()


def test_pagination_cursor_two_pages():
    """cursor 模式：next_cursor 写入 cursor 参数，无游标停止。"""
    def handler(q):
        cur = q.get("cursor", [""])[0]
        if not cur:
            return {"items": [{"id": 1}, {"id": 2}], "next_cursor": "c1"}
        assert cur == "c1"
        return {"items": [{"id": 3}], "next_cursor": ""}

    stub = _PagedStub(handler)
    try:
        cfg = HttpSourceConfig(url=stub.url(), pagination="cursor", data_path="items", timeout=5)
        df = execute_http_source(cfg, {})
        assert [r["id"] for r in df.records] == [1, 2, 3]
        assert len(stub.received) == 2
        assert stub.received[0]["query"] == {}
        assert stub.received[1]["query"] == {"cursor": "c1"}
        assert df.warning == ""
    finally:
        stub.close()


def test_pagination_next_url_two_pages():
    """next_url 模式：响应 next_url 直接作为下一页请求地址（自动探测）。"""
    def handler(q):
        page = q.get("page", ["1"])[0]
        if page == "1":
            return {"items": [{"id": 1}], "next_url": stub.url("/api?page=2")}
        return {"items": [{"id": 2}]}

    stub = _PagedStub(handler)
    try:
        cfg = HttpSourceConfig(url=stub.url(), pagination="next_url", data_path="items", timeout=5)
        df = execute_http_source(cfg, {})
        assert [r["id"] for r in df.records] == [1, 2]
        assert len(stub.received) == 2
        assert stub.received[0]["path"] == "/api"
        assert stub.received[1]["path"] == "/api?page=2"
        assert df.warning == ""
    finally:
        stub.close()


def test_pagination_next_url_explicit_path():
    """next_url 模式 + next_url_path：按点分路径（data.next）取下一页 URL。"""
    def handler(q):
        page = q.get("page", ["1"])[0]
        if page == "1":
            return {"data": {"items": [{"id": 1}], "next": stub.url("/api?page=2")}}
        return {"data": {"items": [{"id": 2}]}}

    stub = _PagedStub(handler)
    try:
        cfg = HttpSourceConfig(
            url=stub.url(), pagination="next_url", next_url_path="data.next", data_path="data.items", timeout=5
        )
        df = execute_http_source(cfg, {})
        assert [r["id"] for r in df.records] == [1, 2]
        assert len(stub.received) == 2
        assert stub.received[1]["path"] == "/api?page=2"
        assert df.warning == ""
    finally:
        stub.close()


def test_pagination_max_pages_warning():
    """offset 模式接口永不短页：达到 max_pages 截断并置 warning「已达最大页数 N」。"""
    def handler(q):
        return [{"id": 1}, {"id": 2}]  # 永远满页

    stub = _PagedStub(handler)
    try:
        cfg = HttpSourceConfig(url=stub.url(), pagination="offset", page_size=2, max_pages=3, timeout=5)
        df = execute_http_source(cfg, {})
        assert df.row_count == 6
        assert len(stub.received) == 3
        assert "已达最大页数 3" in df.warning
    finally:
        stub.close()


def test_pagination_next_url_same_url_stops():
    """next_url 模式返回与当前 URL 相同的下一页：立即停止并 warning（防死循环）。"""
    def handler(q):
        return {"items": [{"id": 1}], "next_url": stub.url("/api")}

    stub = _PagedStub(handler)
    try:
        cfg = HttpSourceConfig(url=stub.url(), pagination="next_url", data_path="items", timeout=5)
        df = execute_http_source(cfg, {})
        assert df.row_count == 1
        assert len(stub.received) == 1  # 只请求了一次即停止
        assert "相同" in df.warning and "死循环" in df.warning
    finally:
        stub.close()


def test_pagination_cumulative_rows_truncated(monkeypatch):
    """累计行数超上限：截断并置 warning（复用 SQL max_rows 语义）。"""
    import app.engine.nodes.sources as sources_mod

    monkeypatch.setattr(sources_mod, "_MAX_HTTP_ROWS", 5)

    def handler(q):
        return [{"id": i} for i in range(3)]  # 每页 3 行

    stub = _PagedStub(handler)
    try:
        cfg = HttpSourceConfig(url=stub.url(), pagination="offset", page_size=3, max_pages=10, timeout=5)
        df = execute_http_source(cfg, {})
        assert df.row_count == 5
        assert df.truncated is True
        assert "结果超过 5 行已截断" in df.warning
        assert len(stub.received) == 2  # 第二页拼入即超限，不再请求第三页
    finally:
        stub.close()
