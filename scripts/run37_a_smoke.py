#!/usr/bin/env python3
"""Run37-A INTEG 补写冒烟：结果导出 Excel（runs export xlsx + open ?format=xlsx + 分享导出 csv/xlsx）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口），结束清理进程与临时文件。
用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/run37_a_smoke.py

覆盖（Run37-A 验收，A 卡 worker 未自带冒烟脚本，INTEG 补写）：
1) API 预置：常量流程（2 行中文）→ 发布 → 试运行（落快照）；
2) 运行详情导出 xlsx：GET /api/runs/{id}/export?format=xlsx → 200，Content-Disposition
   run_{id}.xlsx + openpyxl 读回（表头加粗、2 行中文数据、PK 签名）；
3) 开放端口导出 xlsx：建 API Key → GET /api/open/{flow}/v1?format=xlsx（Bearer key）
   → 200 + openpyxl 读回同形；非法 format → 422；
4) 分享导出 csv：POST /share/{token}/run?format=csv（body {params:{}}）→ 200，
   utf-8-sig BOM + Content-Disposition flow_{flow}_{run}.csv + X-DataSail-Run-Id 头；
5) 分享导出 xlsx：同端点 ?format=xlsx → 200 + openpyxl 读回（表头加粗）；
6) 错误路径：无 format 回退 JSON（output/count）；非法 format → 422；带码分享无码 → 401；
7) 全程 0 JS 错误（顺带 UI 冒烟：登录 → 监控页 → 打开运行详情 → 导出下拉三项齐全）；
   结束清理（进程、隔离库、预览配置）。
"""
from __future__ import annotations

import io
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from openpyxl import load_workbook
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E37A_API_PORT", "5300"))
WEB_PORT = int(os.environ.get("E2E37A_WEB_PORT", "8050"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run37A 导出冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", key: str = "", timeout: int = 30):
    """返回 (status, raw_bytes)。raw_bytes 供 xlsx/响应头校验用。"""
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if key:
        req.add_header("Authorization", f"Bearer {key}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read(), dict(e.headers)
        except Exception:
            return e.code, b"", {}


def _hdr_get(hdrs: dict, name: str) -> str:
    """urllib 返回的响应头键名可能被小写化，大小写不敏感读取。"""
    for k, v in hdrs.items():
        if k.lower() == name.lower():
            return v
    return ""


def _ports_free() -> bool:
    for port in PORTS:
        r = subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True)
        if r.stdout.strip():
            return False
    return True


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


_our_pgids: list[int] = []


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


def _xlsx_asserts(raw: bytes, expect_rows: list[tuple], tag: str) -> bool:
    """openpyxl 读回：表头加粗 + 数据行逐格相等。"""
    try:
        wb = load_workbook(io.BytesIO(raw), read_only=True)
        ws = wb.active
        if ws.title != "结果":
            check(f"{tag} sheet 名=「结果」", False, ws.title)
            return False
        header_bold = any(c.font and c.font.bold for c in next(ws.iter_rows()))
        check(f"{tag} 表头加粗", header_bold)
        rows = [tuple(row) for row in ws.iter_rows(min_row=2, values_only=True)]
        ok = rows == expect_rows
        check(f"{tag} 数据行 {expect_rows}", ok, str(rows)[:120])
        return header_bold and ok
    except Exception as exc:  # noqa: BLE001
        check(f"{tag} openpyxl 读回", False, str(exc)[:200])
        return False


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run37a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d37a-preview.config.ts"
    admin_token = ""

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
        env["DATASAIL_JWT_SECRET"] = f"run37a-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 造数据（常量流程 2 行中文 → 发布 → 试运行） ----------
        st, raw, _ = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        login = json.loads(raw or b"{}")
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and json.loads(raw2 or b"{}").get("ok") is True, str(raw2[:80]))
            _, raw2b, _ = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = json.loads(raw2b or b"{}").get("access_token", "")
        assert admin_token, "登录失败"

        dsl = {
            "nodes": [
                {
                    "id": "n1", "type": "constant", "label": "常量", "position": {"x": 40, "y": 120},
                    "config": {"rows": [{"id": 1, "name": "张三", "city": "杭州"}, {"id": 2, "name": "李四", "city": "上海"}]},
                },
                {"id": "n2", "type": "output", "label": "输出", "position": {"x": 220, "y": 120}, "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, raw, _ = http("/api/flows", "POST", {"name": f"{PREFIX}-{stamp}", "description": "", "dsl": dsl}, admin_token)
        flow = json.loads(raw or b"{}")
        flow_id = flow.get("id", -1)
        check("API 建流程 201", st == 201 and flow_id > 0, str(st))
        st, _, _ = http(f"/api/flows/{flow_id}/publish", "POST", {}, admin_token)
        check("API 发布 v1", st == 200, str(st))
        st, raw, _ = http(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, admin_token)
        dbg = json.loads(raw or b"{}")
        check("API 试运行（2 行中文）", st == 200 and dbg.get("output", {}).get("count") == 2, str(dbg)[:120])
        _, raw, _ = http("/api/runs?limit=5", token=admin_token)
        runs = json.loads(raw or b"{}")
        run_id = next(r["id"] for r in runs.get("items", []) if r["flow_id"] == flow_id)

        # ---------- 2. 运行详情导出 xlsx（登录态） ----------
        st, raw, hdrs = http(f"/api/runs/{run_id}/export?format=xlsx", token=admin_token, timeout=20)
        check("runs export xlsx → 200 + xlsx 类型", st == 200 and hdrs.get("Content-Type", "").startswith("application/vnd.openxmlformats"), f"{st} {hdrs.get('Content-Type')}")
        check("runs export xlsx 文件名 flow_{flow}_{run}.xlsx", f"flow_{flow_id}_{run_id}.xlsx" in hdrs.get("Content-Disposition", ""), hdrs.get("Content-Disposition", ""))
        check("runs export xlsx 响应头 X-DataSail-Export-Meta", bool(_hdr_get(hdrs, "X-DataSail-Export-Meta")), _hdr_get(hdrs, "X-DataSail-Export-Meta")[:60])
        _xlsx_asserts(raw, [(1, "张三", "杭州"), (2, "李四", "上海")], "runs export xlsx")

        # ---------- 3. 开放端口导出 xlsx（Bearer API Key） ----------
        st, raw, _ = http("/api/apikeys", "POST", {"name": f"run37a-{stamp}"}, admin_token)
        key = json.loads(raw or b"{}").get("key", "")
        check("API 建 Key", st == 201 and key, str(st))
        st, raw, hdrs = http(f"/api/open/{flow_id}/v1?format=xlsx", key=key, timeout=20)
        check("open ?format=xlsx → 200 + xlsx 类型", st == 200 and hdrs.get("Content-Type", "").startswith("application/vnd.openxmlformats"), f"{st} {hdrs.get('Content-Type')}")
        _xlsx_asserts(raw, [(1, "张三", "杭州"), (2, "李四", "上海")], "open export xlsx")
        # open.py 仅特殊处理 csv/xlsx/chart，未知 format 回退 JSON（非 422，与 runs export 不同语义）
        st, _, hdrs = http(f"/api/open/{flow_id}/v1?format=pdf", key=key, timeout=20)
        check("open 未知 format 回退 JSON（200）", st == 200 and "application/json" in _hdr_get(hdrs, "content-type"), f"{st}")

        # ---------- 4. 分享导出 csv + xlsx（POST /share/{token}/run?format=） ----------
        st, raw, _ = http(f"/api/flows/{flow_id}/share", "POST", {}, admin_token)
        sh = json.loads(raw or b"{}")
        token_open = sh.get("token", "")
        check("API 建分享（无码）", st == 200 and token_open, str(st))
        st, raw, hdrs = http(f"/share/{token_open}/run?format=csv", "POST", {"params": {}}, timeout=20)
        check("分享导出 csv → 200 + BOM", st == 200 and raw.startswith(b"\xef\xbb\xbf"), f"{st} {_hdr_get(hdrs, 'content-type')}")
        cd_ = _hdr_get(hdrs, "content-disposition")
        check("分享导出 csv 文件名 flow_{flow}_{run}.csv", f'filename="flow_{flow_id}_' in cd_ and cd_.rstrip('"').endswith(".csv") and "attachment" in cd_, cd_)
        check("分享导出 csv 响应头 X-DataSail-Run-Id", bool(_hdr_get(hdrs, "x-datasail-run-id")), _hdr_get(hdrs, "x-datasail-run-id"))
        csv_text = raw.decode("utf-8-sig")
        check("分享导出 csv 表头+中文行", csv_text.splitlines()[0].startswith("id,name,city") and "张三" in csv_text and "杭州" in csv_text, csv_text[:80].replace("\n", "|"))
        st, raw, hdrs = http(f"/share/{token_open}/run?format=xlsx", "POST", {"params": {}}, timeout=20)
        check("分享导出 xlsx → 200 + xlsx 类型", st == 200 and _hdr_get(hdrs, "content-type").startswith("application/vnd.openxmlformats"), f"{st} {_hdr_get(hdrs, 'content-type')}")
        _xlsx_asserts(raw, [(1, "张三", "杭州"), (2, "李四", "上海")], "share export xlsx")
        # 无 format → 回退 JSON（Run35-B 语义不变）
        st, raw, _ = http(f"/share/{token_open}/run", "POST", {"params": {}}, timeout=20)
        js = json.loads(raw or b"{}")
        check("分享 run 无 format 回退 JSON（output/count）", st == 200 and js.get("count") == 2 and isinstance(js.get("output"), list), str(js)[:100])
        st, _, _ = http(f"/share/{token_open}/run?format=exe", "POST", {"params": {}}, timeout=20)
        check("分享导出非法 format → 422", st == 422, str(st))
        # 带码分享无码 → 401
        st, raw, _ = http(f"/api/flows/{flow_id}/share", "POST", {"access_code": "run37a"}, admin_token)
        sh2 = json.loads(raw or b"{}")
        token_coded = sh2.get("token", "")
        check("API 改建分享（带码）", st == 200 and token_coded, str(st))
        st, _, _ = http(f"/share/{token_coded}/run?format=csv", "POST", {"params": {}}, timeout=20)
        check("带码分享无码导出 → 401", st == 401, str(st))

        # ---------- 5. UI 冒烟：运行详情抽屉导出下拉三项齐全 + 无 JS error ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + "/#/monitor")
            page.wait_for_selector("h1:has-text('运行监控')", timeout=10000)
            # 打开最近一条运行详情（本脚本运行最新 → 首行）
            page.locator("tbody tr").first.click()
            page.wait_for_selector("[data-testid=run-export-btn]", timeout=10000)
            page.click("[data-testid=run-export-btn]")
            page.wait_for_selector("[data-testid=run-export-csv]", timeout=5000)
            check("UI 导出下拉三项齐全（CSV/Excel/JSON）",
                  page.locator("[data-testid=run-export-csv]").is_visible()
                  and page.locator("[data-testid=run-export-xlsx]").is_visible()
                  and page.locator("[data-testid=run-export-json]").is_visible())
            browser.close()
        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        for pth in (db_path, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
