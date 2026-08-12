#!/usr/bin/env python3
"""Run42-D E2E 冒烟：数据源测试历史（最近 N 次可追溯）全链路。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（默认端口 5348/8098，可用环境变量 E2E42D_API_PORT / E2E42D_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），结束后清理进程与临时文件。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run42_d_smoke.py

覆盖（对照验收清单）：
1) API：测试成功 → 历史 +1 行（ok=True，detail 为空串）；
2) API：改坏路径测试失败（400）→ 历史追加失败行（ok=False，detail 含错误摘要）；
3) API：修复后再测成功 → 历史 3 行倒序 [成功, 失败, 成功]；limit=2 只回最近 2 行；
4) API：历史端点鉴权（无 token 401）、不存在 404、DELETE 405（只增不删）；
5) UI：行内历史图标 → 弹窗列表渲染 3 行：成功行绿色、失败行红色 + 错误文本 + 来源 IP；
6) UI：未测试数据源历史弹窗 → 空态文案；
7) UI：修复后点击「测试连接」成功 → 重新打开历史弹窗 → 追加成功行（最新在前）；
8) 全程 0 JS console error / 0 页面异常；结束清理（进程、预览配置、隔离库）。

服务自管模式照 scripts/e2e_run41_a_smoke.py（端口 5340+/8090+ 本轮新段，
D 用 5348/8098 避开 A/B/C 的 5340-5342）。
"""
from __future__ import annotations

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

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
# 端口可用环境变量覆盖（Run42 新段：5340+/8090+；D=5348/8098 避开并行 A/B/C）
API_PORT = int(os.environ.get("E2E42D_API_PORT", "5348"))
WEB_PORT = int(os.environ.get("E2E42D_WEB_PORT", "8098"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run42D测试历史冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    path = urllib.parse.quote(path, safe="/:?&=%")
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, (json.loads(e.read() or b"null"))
        except Exception:
            return e.code, {}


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


def login_token() -> str:
    """O4 首登改密适配：must_change_password 时先改密再登录。"""
    st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, "登录失败"
    return token


def create_ds(token: str, path, name: str) -> int:
    st, body = api(
        "/api/datasources",
        "POST",
        {"name": name, "db_type": "sqlite", "options": {"path": str(path)}},
        token,
    )
    assert st == 201, f"建数据源失败 {st} {body}"
    return body["id"]


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run42d_{stamp}.db")
    good_db = Path(f"/tmp/datasail_run42d_good_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d42d-preview.config.ts"

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 后端 + vite preview ----------
        import sqlite3

        for p in (db_path, good_db):
            if p.exists():
                p.unlink()
        conn = sqlite3.connect(good_db)
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
        conn.commit()
        conn.close()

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
        env["DATASAIL_JWT_SECRET"] = f"run42d-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = f"http://127.0.0.1:{API_PORT}"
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

        token = login_token()

        # ---------- 1. API：成功/失败/再成功 → 历史 3 行倒序 ----------
        bad_path = Path("/tmp") / "no_such_dir_run42d" / "x.db"
        ds_id = create_ds(token, good_db, "测试历史库")

        st, _ = api(f"/api/datasources/{ds_id}/test", "POST", token=token)
        check("API：正常连接测试成功 200", st == 200, f"status={st}")
        st, hist = api(f"/api/datasources/{ds_id}/test-history", token=token)
        check("API：成功后历史 1 行 ok=True", st == 200 and len(hist) == 1 and hist[0]["ok"] is True and hist[0]["detail"] == "",
              f"rows={len(hist) if isinstance(hist, list) else hist}")

        st, _ = api(f"/api/datasources/{ds_id}", "PATCH", {"options": {"path": str(bad_path)}}, token)
        assert st == 200, f"改坏路径失败 {st}"
        st, _ = api(f"/api/datasources/{ds_id}/test", "POST", token=token)
        check("API：坏路径测试失败 400", st == 400, f"status={st}")
        st, hist = api(f"/api/datasources/{ds_id}/test-history", token=token)
        row0 = hist[0] if isinstance(hist, list) and hist else {}
        check("API：失败后历史 2 行且最新为失败（含错误摘要）",
              st == 200 and len(hist) == 2 and row0.get("ok") is False and bool(row0.get("detail")),
              f"rows={len(hist) if isinstance(hist, list) else hist} detail={str(row0.get('detail'))[:60]}")

        st, _ = api(f"/api/datasources/{ds_id}", "PATCH", {"options": {"path": str(good_db)}}, token)
        assert st == 200, "修复路径失败"
        st, _ = api(f"/api/datasources/{ds_id}/test", "POST", token=token)
        check("API：修复后测试成功 200", st == 200, f"status={st}")
        st, hist = api(f"/api/datasources/{ds_id}/test-history", token=token)
        check("API：历史 3 行倒序 [成功,失败,成功]", st == 200 and len(hist) == 3 and [h["ok"] for h in hist] == [True, False, True],
              f"oks={[h['ok'] for h in hist] if isinstance(hist, list) else hist}")
        st, hist2 = api(f"/api/datasources/{ds_id}/test-history?limit=2", token=token)
        check("API：limit=2 只回最近 2 行", st == 200 and len(hist2) == 2 and [h["ok"] for h in hist2] == [True, False],
              f"rows={len(hist2) if isinstance(hist2, list) else hist2}")

        # 未测试数据源：空历史
        untested_id = create_ds(token, good_db, "未测试库")
        st, hist_empty = api(f"/api/datasources/{untested_id}/test-history", token=token)
        check("API：未测试数据源历史为空列表", st == 200 and hist_empty == [])

        # 鉴权 / 404 / 405
        st, _ = api(f"/api/datasources/{ds_id}/test-history")
        check("API：历史端点无 token 401", st == 401, f"status={st}")
        st, _ = api("/api/datasources/999999/test-history", token=token)
        check("API：不存在数据源历史 404", st == 404, f"status={st}")
        st, _ = api(f"/api/datasources/{ds_id}/test-history", "DELETE", token=token)
        check("API：DELETE 不提供（405，历史只增不删）", st == 405, f"status={st}")

        # ---------- 2. UI：行内历史图标 → 弹窗（失败行红色+错误文本 / 成功行绿色 / 空态） ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=15000)
            check("UI：登录成功进入工作台", True)

            page.goto(BASE + "/#/datasources")
            page.wait_for_selector(f'[data-testid="ds-history-{ds_id}"]', timeout=10000)
            check("UI：行内测试历史图标入口存在", True)

            # 打开历史弹窗：3 行，首行成功、次行失败（红色 + 错误文本 + 来源 IP）
            page.click(f'[data-testid="ds-history-{ds_id}"]')
            page.wait_for_selector('[data-testid="ds-test-history-list"]', timeout=10000)
            rows = page.locator('[data-testid^="ds-testlog-"]')
            check("UI：历史弹窗渲染 3 行", rows.count() == 3, f"count={rows.count()}")
            check("UI：首行成功（绿色态）", rows.nth(0).get_attribute("data-state") == "ok")
            check("UI：次行失败（红色态）", rows.nth(1).get_attribute("data-state") == "fail")
            fail_text = rows.nth(1).inner_text()
            check("UI：失败行显示错误摘要", "OperationalError" in fail_text or "unable to open" in fail_text.lower(),
                  f"text={fail_text[:80]!r}")
            check("UI：失败行带来源 IP", "来源 IP" in fail_text)
            check("UI：时间戳渲染（非占位）", "—" not in rows.nth(0).inner_text())

            # 关闭 → 未测试数据源空态
            page.keyboard.press("Escape")
            page.wait_for_selector('[data-testid="ds-test-history-list"]', state="detached", timeout=10000)
            page.click(f'[data-testid="ds-history-{untested_id}"]')
            page.wait_for_selector('[data-testid="ds-test-history-empty"]', timeout=10000)
            check("UI：未测试数据源弹窗显示空态", True)
            page.keyboard.press("Escape")

            # UI 点「测试连接」（已修复路径）→ 重新打开历史 → 追加成功行（最新在前）
            page.wait_for_selector(f'[data-testid="ds-history-{ds_id}"]', timeout=10000)
            card = page.locator(f'[data-testid="ds-health-{ds_id}"]').locator("xpath=ancestor::div[contains(@class,'card')][1]")
            card.locator("button:has-text('测试连接')").click()
            page.wait_for_selector(f'[data-testid="ds-health-{ds_id}"][data-state="ok"]', timeout=15000)
            check("UI：UI 测试连接成功（徽标转绿）", True)
            page.click(f'[data-testid="ds-history-{ds_id}"]')
            page.wait_for_selector('[data-testid="ds-test-history-list"]', timeout=10000)
            rows = page.locator('[data-testid^="ds-testlog-"]')
            check("UI：UI 测试后历史追加为 4 行", rows.count() == 4, f"count={rows.count()}")
            check("UI：最新一行成功（成功行追加在最前）", rows.nth(0).get_attribute("data-state") == "ok")

            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            browser.close()

        # ---------- 3. 汇总 ----------
        print(f"{PREFIX}：PASS {len(passed)} / FAIL {len(failed)}")
        for name in failed:
            print(f"  FAILED: {name}")
        if failed:
            sys.exit(1)
    finally:
        _kill_ports()
        for p in (preview_cfg, db_path, good_db):
            try:
                p.unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    main()
