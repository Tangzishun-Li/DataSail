#!/usr/bin/env python3
"""I2 冒烟用故障注入代理：默认转发到真实后端，可经控制端点按 path/method 注入 500 / 挂起 / 断连，并记录每次请求。

用法: python3 e2e_i2_failproxy.py <listen_port> <upstream_base> <logfile>
控制: POST /__ctl {"mode": "normal"|"500"|"hang"|"drop", "paths": [...], "methods": [...]}
日志: 每次请求追加 {method, path, note} 写入 <logfile>（JSON 数组，冒烟脚本据此断言重试次数）
"""
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1])
UPSTREAM = sys.argv[2]
LOGFILE = sys.argv[3]

lock = threading.Lock()
mode = {"kind": "normal", "paths": [], "methods": []}
hits: list[dict] = []


def log_hit(method: str, path: str, note: str):
    with lock:
        hits.append({"method": method, "path": path, "note": note})
        # 原子写：先写临时文件再 rename，避免并发读者读到半截 JSON（冒烟脚本按此计数）
        tmp = LOGFILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(hits, f, ensure_ascii=False)
        os.replace(tmp, LOGFILE)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self): self.route()

    def do_POST(self): self.route()

    def do_PUT(self): self.route()

    def do_PATCH(self): self.route()

    def do_DELETE(self): self.route()

    # ---- 故障注入 ----
    def route(self):
        global mode
        path = self.path.split("?")[0]
        if path == "/__ctl":
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or b"{}")
            with lock:
                # reset=true：清空历史日志并重写文件（重启代理后计数基准用，避免读到旧进程的残留）
                if body.get("reset"):
                    hits.clear()
                    with open(LOGFILE, "w") as f:
                        json.dump(hits, f, ensure_ascii=False)
                mode = {"kind": body.get("mode", "normal"), "paths": body.get("paths", []), "methods": body.get("methods", [])}
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")
            return

        with lock:
            cur = dict(mode)
        matched = (not cur["paths"] or path in cur["paths"]) and (not cur["methods"] or self.command in cur["methods"])
        if matched and cur["kind"] == "500":
            log_hit(self.command, path, "500")
            body = json.dumps({"detail": "Internal Server Error"}).encode()
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if matched and cur["kind"] == "hang":
            log_hit(self.command, path, "hang")
            time.sleep(60)  # 挂起直到客户端超时断开
            return
        if matched and cur["kind"] == "drop":
            log_hit(self.command, path, "drop")
            self.connection.close()  # 立即断开 → 浏览器端网络错误
            return

        # ---- 正常：转发上游 ----
        log_hit(self.command, path, "proxy")
        body = None
        n = int(self.headers.get("Content-Length", 0))
        if n:
            body = self.rfile.read(n)
        qs = self.path.split("?", 1)[1] if "?" in self.path else ""
        headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "content-length", "connection", "accept-encoding")}
        req = urllib.request.Request(UPSTREAM + path + (f"?{qs}" if qs else ""), data=body, method=self.command, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read()
                self.send_response(r.status)
                for k, v in r.headers.items():
                    if k.lower() not in ("content-length", "transfer-encoding", "connection"):
                        self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        except urllib.error.HTTPError as e:
            data = e.read()
            self.send_response(e.code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except Exception:
            self.send_response(502)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"up")

    def log_message(self, format: str, *args):  # noqa: A002 — 静音默认访问日志
        pass


if __name__ == "__main__":
    print(f"failproxy listening on 127.0.0.1:{PORT} -> {UPSTREAM}, log={LOGFILE}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
