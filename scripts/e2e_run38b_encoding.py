#!/usr/bin/env python3
"""Run 38-B E2E 冒烟：CSV/Excel 文件节点编码支持（GBK 自动检测 + 显式选择）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5302/8052，仅动这两个端口），结束清理进程与临时文件。
用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run38b_encoding.py

覆盖（Run38-B 验收）：
1) API 上传一个 GBK 编码 CSV（姓名/城市 中文列）→ 建 excel_source 流程；
2) 显式 GBK 模式：debug-run → 中文列不乱码（张三/北京），warning 为空；
3) auto 模式同文件：debug-run → 自动识别成功，同样不乱码；
4) 显式 utf-8 遇 GBK 文件：debug-run → 200 + node_errors 可读错误
   「文件不是有效的 UTF-8 编码」（不再静默乱码）；
5) 预览端点：?encoding=gbk / auto → 中文正确；?encoding=utf-8 → 400；
6) UI 链路：画布点 excel 节点 → 属性面板「编码」下拉四选项齐全
   （自动检测/UTF-8/GBK/GB18030）+ hint「仅 .csv 生效」→ 选 GBK →
   试运行 → 输出节点悬浮预览中文不乱码 → DSL 已持久化 encoding=gbk；
7) 全程 0 JS error；结束清理（进程、隔离库、预览配置、API 侧流程/文件）。
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E38B_API_PORT", "5302"))
WEB_PORT = int(os.environ.get("E2E38B_WEB_PORT", "8052"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run38B 编码冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", raw: bool = False, timeout: int = 30):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
            blob = r.read()
            return r.status, blob if raw else (json.loads(blob) if blob else None)
    except urllib.error.HTTPError as e:
        blob = e.read()
        return e.code, blob if raw else (json.loads(blob) if blob else None)


def _ports_free() -> bool:
    for port in PORTS:
        r = subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True)
        if r.stdout.strip():
            return False
    return True


_our_pgids: list[int] = []


def _kill_ports():
    for pgid in _our_pgids:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pgid, sig)
            except (ProcessLookupError, PermissionError):
                pass
    time.sleep(1)
    for port in PORTS:
        subprocess.run(f"lsof -ti tcp:{port} | xargs kill -9 2>/dev/null", shell=True)


def _wait_ready(timeout: int = 120) -> bool:
    for _ in range(timeout):
        try:
            with urllib.request.urlopen(API + "/api/health", timeout=2) as r:
                b_ok = r.status == 200
            with urllib.request.urlopen(BASE + "/", timeout=2) as r:
                f_ok = r.status == 200
            if b_ok and f_ok:
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def upload_csv(token: str, filename: str, raw_bytes: bytes) -> int:
    boundary = "----run38bboundary"
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
        f"Content-Type: text/csv\r\n\r\n"
    ).encode("utf-8") + raw_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(API + "/api/files", method="POST", data=body)
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())["id"]


def excel_flow_dsl(file_id: int, encoding: str, label: str) -> dict:
    return {
        "nodes": [
            {
                "id": "n1", "type": "excel_source", "label": label,
                "position": {"x": 40, "y": 120},
                "config": {"file_id": file_id, "filename": "Run38B_名单.csv", "has_header": True, "encoding": encoding},
            },
            {"id": "n2", "type": "output", "label": "输出", "position": {"x": 260, "y": 120}, "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run38b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d38b-preview.config.ts"
    admin_token = ""
    flow_ids: list[int] = []
    file_id = 0

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()
        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            f"    port: {WEB_PORT},\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "    proxy: {\n"
            f"      '/api': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
            f"      '/share': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
            "    },\n"
            "  },\n"
            "})\n",
            encoding="utf-8",
        )
        if not (ROOT / "frontend" / "dist" / "index.html").exists():
            print("dist 缺失，先 vite build …")
            r = subprocess.run(
                ["node", "node_modules/vite/bin/vite.js", "build"],
                cwd=ROOT / "frontend",
                capture_output=True,
                text=True,
            )
            assert r.returncode == 0, r.stderr[-2000:]

        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["DATASAIL_DATABASE_URL"] = f"sqlite:///{db_path}"
        env["DATASAIL_JWT_SECRET"] = f"run38b-{stamp}-secret-0123456789abcdef"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
            cwd=ROOT / "backend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        _our_pgids.append(backend_proc.pid)
        frontend_proc = subprocess.Popen(
            ["npx", "vite", "preview", "--config", preview_cfg.name],
            cwd=ROOT / "frontend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        _our_pgids.append(frontend_proc.pid)
        check("自管服务就绪（后端 %d + 前端 %d）" % (API_PORT, WEB_PORT), _wait_ready(), f"db={db_path.name}")

        # ---------- 1. 登录（O4 首登改密兼容）+ 上传 GBK 编码 CSV ----------
        st, raw = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        login = raw or {}
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and (raw2 or {}).get("ok") is True, str(raw2)[:80])
            _, raw2b = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = (raw2b or {}).get("access_token", "")
        assert admin_token, "登录失败"

        # GBK 编码字节流：张三=GBK D5C5（严格 UTF-8 必失败 → auto 落到 GB18030 分支）
        gbk_text = "姓名,城市\n张三,北京\n李四,上海\n"
        gbk_bytes = gbk_text.encode("gbk")
        file_id = upload_csv(admin_token, "Run38B_名单.csv", gbk_bytes)
        check("API 上传 GBK 编码 CSV", file_id > 0, f"file_id={file_id}")

        # ---------- 2. 显式 GBK 模式：试运行中文列不乱码 ----------
        st, raw = http("/api/flows", "POST", {"name": f"{PREFIX}-显式GBK-{stamp}", "description": "", "dsl": excel_flow_dsl(file_id, "gbk", "GBK文件")}, admin_token)
        flow_gbk = raw or {}
        flow_gbk_id = flow_gbk.get("id", -1)
        check("建流程（encoding=gbk）", st == 201 and flow_gbk_id > 0, str(st))
        flow_ids.append(flow_gbk_id)

        st, dbg = http(f"/api/flows/{flow_gbk_id}/debug-run", "POST", {"params": {}}, admin_token)
        records = (dbg or {}).get("output", {}).get("records", []) if isinstance((dbg or {}).get("output"), dict) else []
        names = [r.get("姓名", "") for r in records]
        cities = [r.get("城市", "") for r in records]
        check("显式 GBK 试运行 200", st == 200 and not (dbg or {}).get("error"), str(st))
        check("显式 GBK 中文列不乱码（张三/李四）", names == ["张三", "李四"], str(names))
        check("显式 GBK 城市列正确（北京/上海）", cities == ["北京", "上海"], str(cities))
        n1 = (dbg or {}).get("node_outputs", {}).get("n1", {})
        check("显式 GBK 无 warning", n1.get("warning", "") == "", str(n1.get("warning", ""))[:60])

        # ---------- 3. auto 模式同文件：自动识别成功 ----------
        st, raw = http("/api/flows", "POST", {"name": f"{PREFIX}-auto-{stamp}", "description": "", "dsl": excel_flow_dsl(file_id, "auto", "自动文件")}, admin_token)
        flow_auto_id = (raw or {}).get("id", -1)
        check("建流程（encoding=auto）", st == 201 and flow_auto_id > 0, str(st))
        flow_ids.append(flow_auto_id)

        st, dbg = http(f"/api/flows/{flow_auto_id}/debug-run", "POST", {"params": {}}, admin_token)
        records = (dbg or {}).get("output", {}).get("records", []) if isinstance((dbg or {}).get("output"), dict) else []
        names = [r.get("姓名", "") for r in records]
        check("auto 试运行 200", st == 200 and not (dbg or {}).get("error"), str(st))
        check("auto 自动识别 GBK 成功（张三/李四）", names == ["张三", "李四"], str(names))
        n1 = (dbg or {}).get("node_outputs", {}).get("n1", {})
        check("auto 命中 GB18030 分支无 warning", n1.get("warning", "") == "", str(n1.get("warning", ""))[:60])

        # ---------- 4. 显式 utf-8 遇 GBK 文件：可读错误（不再静默乱码） ----------
        st, raw = http("/api/flows", "POST", {"name": f"{PREFIX}-错码-{stamp}", "description": "", "dsl": excel_flow_dsl(file_id, "utf-8", "错码文件")}, admin_token)
        flow_bad_id = (raw or {}).get("id", -1)
        check("建流程（encoding=utf-8）", st == 201 and flow_bad_id > 0, str(st))
        flow_ids.append(flow_bad_id)

        st, dbg = http(f"/api/flows/{flow_bad_id}/debug-run", "POST", {"params": {}}, admin_token)
        err = (dbg or {}).get("error", "") or ""
        node_err = str((dbg or {}).get("node_errors", {}).get("n1", ""))
        check("显式 utf-8 遇 GBK → 200 + 可读错误", st == 200 and "文件不是有效的 UTF-8 编码" in (err + node_err), f"err={err[:60]} node={node_err[:60]}")

        # ---------- 5. 预览端点 encoding 参数 ----------
        st, pv = http(f"/api/files/{file_id}/preview?encoding=gbk", token=admin_token)
        pv_ok = st == 200 and (pv or {}).get("schema", [{}])[0].get("name") == "姓名" and (pv or {}).get("records", [{}])[0].get("姓名") == "张三"
        check("预览 encoding=gbk 中文正确", pv_ok, str((pv or {}).get("schema"))[:40])
        st, pv = http(f"/api/files/{file_id}/preview", token=admin_token)
        pv_ok = st == 200 and (pv or {}).get("records", [{}])[0].get("姓名") == "张三"
        check("预览默认 auto 自动识别 GBK", pv_ok, "")
        st, _ = http(f"/api/files/{file_id}/preview?encoding=utf-8", token=admin_token)
        check("预览 encoding=utf-8 遇 GBK → 400 可读错误", st == 400, str(st))

        # ---------- 6. UI 链路：面板编码下拉 → 选 GBK → 试运行 → 预览不乱码 ----------
        # 用 auto 流程（UI 上把编码从「自动检测」切到 GBK，验证整条链路）
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)

            page.goto(BASE + f"/#/flows/{flow_auto_id}")
            page.wait_for_selector(".react-flow__node", timeout=15000)
            page.wait_for_timeout(2500)  # 画布加载 + 自动保存

            # 点 excel 节点 → 属性面板
            node = page.locator(".react-flow__node", has_text="自动文件").first
            node.click()
            page.wait_for_selector("span.label:has-text('编码')", timeout=10000)
            enc_label = page.locator("span.label", has_text="编码")
            check("属性面板出现「编码」下拉", enc_label.count() >= 1, "")
            check("Excel 面板 hint「仅 .csv 生效」", page.locator("text=仅 .csv 生效").count() >= 1, "")

            # 打开下拉 → 四选项齐全 → 选 GBK
            enc_field = enc_label.first.locator("xpath=..")
            enc_field.locator("[data-testid=ds-select]").wait_for(state="visible", timeout=5000)
            enc_field.locator("[data-testid=ds-select]").click()
            page.wait_for_selector("button:has-text('GB18030')", timeout=5000)
            for opt in ("自动检测", "UTF-8", "GBK", "GB18030"):
                if page.locator(f"button:has-text('{opt}')").count() == 0:
                    check(f"编码下拉含「{opt}」", False, "")
            check("编码下拉四选项齐全（自动检测/UTF-8/GBK/GB18030）", True, "")
            page.locator("button:has-text('GBK')").click()
            page.wait_for_timeout(500)

            # 试运行（编辑器运行前 ensureSaved 自动保存 → encoding 落库，轮询等 PUT 生效）
            page.get_by_text("试运行", exact=True).first.click()
            enc_saved = ""
            for _ in range(20):
                st, flow = http(f"/api/flows/{flow_auto_id}/dsl", token=admin_token)
                for nd in (flow or {}).get("nodes", []):
                    if nd.get("type") == "excel_source":
                        enc_saved = nd.get("config", {}).get("encoding", "")
                if enc_saved == "gbk":
                    break
                page.wait_for_timeout(500)
            check("试运行前自动保存：UI 选 GBK 已持久化到 DSL", enc_saved == "gbk", f"encoding={enc_saved}")

            # 等运行完成：输出节点出现「成功」状态 → 悬浮输出节点看预览表
            # （HoverPreview 挂 portal，用全局定位）
            page.wait_for_selector(".react-flow__node:has-text('输出'):has-text('成功')", timeout=20000)
            page.wait_for_timeout(800)
            page.locator(".react-flow__node", has_text="输出").first.hover()
            page.wait_for_selector(".ds-col-resizer", timeout=8000)
            check("试运行后输出悬浮预览表出现", page.locator(".ds-col-resizer").count() >= 1, "")
            check("预览表含「张三」", page.locator("text=张三").count() >= 1, "")
            check("预览表含「北京」", page.locator("text=北京").count() >= 1, "")
            preview_txt = page.locator("text=行 · 前").first.inner_text() if page.locator("text=行 · 前").count() else ""
            check("预览无替换符乱码（\\ufffd）", "\ufffd" not in preview_txt, preview_txt[:60])
            browser.close()
        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        # API 侧清理（尽力而为）：删临时流程 + 文件
        if admin_token:
            for fid in flow_ids:
                http(f"/api/flows/{fid}", "DELETE", token=admin_token)
            if file_id:
                http(f"/api/files/{file_id}?force=true", "DELETE", token=admin_token)
        _kill_ports()
        for pth in (db_path, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
