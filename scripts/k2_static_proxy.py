#!/usr/bin/env python3
"""K2 冒烟辅助：静态托管 frontend/dist + 反代 /api、/share 到后端（替代 vite dev/preview，负载低）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/k2_static_proxy.py <dist_dir> <backend_port> <port>
"""
import json
import mimetypes
import os
import sys
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

DIST = sys.argv[1] if len(sys.argv) > 1 else "dist"
BACKEND = sys.argv[2] if len(sys.argv) > 2 else "8033"
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 5203


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=DIST, **k)

    def _proxy(self, method: str):
        url = f"http://127.0.0.1:{BACKEND}{self.path}"
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else None
        req = urllib.request.Request(url, data=body, method=method)
        for h in ("Content-Type", "Authorization"):
            if self.headers.get(h):
                req.add_header(h, self.headers[h])
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
                self.send_response(r.status)
                self.send_header("Content-Type", r.headers.get("Content-Type", "application/json"))
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        except urllib.error.HTTPError as e:
            data = e.read()
            self.send_response(e.code)
            self.send_header("Content-Type", e.headers.get("Content-Type", "application/json"))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/api/") or self.path.startswith("/share/"):
            return self._proxy("GET")
        return super().do_GET()

    def do_POST(self):
        if self.path.startswith("/api/") or self.path.startswith("/share/"):
            return self._proxy("POST")
        return super().do_POST()

    def do_PUT(self):
        if self.path.startswith("/api/") or self.path.startswith("/share/"):
            return self._proxy("PUT")
        return super().do_PUT()

    def do_PATCH(self):
        if self.path.startswith("/api/") or self.path.startswith("/share/"):
            return self._proxy("PATCH")
        return super().do_PATCH()

    def do_DELETE(self):
        if self.path.startswith("/api/") or self.path.startswith("/share/"):
            return self._proxy("DELETE")
        return super().do_DELETE()

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print(f"static {os.path.abspath(DIST)} + proxy /api -> 127.0.0.1:{BACKEND} on :{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
