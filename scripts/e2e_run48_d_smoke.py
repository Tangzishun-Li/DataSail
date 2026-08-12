#!/usr/bin/env python3
"""Run48-D E2E 冒烟：Webhook 可选自定义校验请求头——URL token 防滥用加固 全链路。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5384/8134，可用环境变量 E2E48D_API_PORT / E2E48D_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），结束后清理进程、预览配置与临时库
（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run48_d_smoke.py

覆盖（对照验收清单，断言 ≥24）：
1) API：生成 webhook 带校验头（name+value 成对）→ 200 回显 require_header_configured/name；
   只填 name 无 value → 422；
2) API：配置后缺头触发 → 401（detail 说明头名），不产生运行记录、不写投递日志；
   值不匹配 → 401；值匹配 → 200 正常运行并落运行记录；
3) API：GET 状态只回名称 + 掩码（绝不明文）；直查库 require_header_value_enc 为
   Fernet 密文（gAAAAA 前缀）且不含明文；
4) API：PATCH 只填 value → 422；只填 name（值留空 = 不修改）→ 改名沿用原值
   （旧名 401 / 新名+原值 200）；name=null 清除 → 恢复无头触发；重新配置生效；
5) UI：Webhook 弹窗回显「已配置 + 掩码」→ 清除（二次确认）→ 未配置；
   填写名称+值保存 → 掩码回显；修改仅改名称（值留空）→ 掩码回显新名称，
   API 验证改名沿用原值；
6) 全程 0 JS console error / 0 页面异常；结束清理（进程、监听、临时库含 wal/shm）。

服务自管模式照 scripts/e2e_run47_d_smoke.py（5375/8125 上一轮；本轮 5384/8134）。
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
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
API_PORT = int(os.environ.get("E2E48D_API_PORT", "5384"))
WEB_PORT = int(os.environ.get("E2E48D_WEB_PORT", "8134"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run48D校验头冒烟"
HDR_NAME = "X-Hook-Token"
HDR_VALUE = "s3cr3t-hook-value-9f2a"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", headers: dict | None = None):
    path = urllib.parse.quote(path, safe="/:?&=%")
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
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


def admin_login() -> str:
    """管理员登录（O4 首登改密适配：改同密码后重登，返回正式 token）。"""
    st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        st, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, f"管理员登录失败 {login}"
    return token


def _make_flow_dsl() -> dict:
    """无外部数据源依赖的常量→输出 DSL（避免建数据源）。"""
    return {
        "nodes": [
            {
                "id": "c1",
                "type": "constant",
                "label": "常量",
                "config": {
                    "fields": ["name", "value"],
                    "rows": [{"name": "alpha", "value": 1}, {"name": "beta", "value": 2}],
                },
            },
            {"id": "o1", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "c1", "target": "o1"}],
    }


def _webhook_runs(flow_id: int, token: str) -> int:
    st, r = api("/api/runs?source=webhook", token=token)
    assert st == 200, f"runs 查询失败 {st} {r}"
    return len([x for x in r["items"] if x["flow_id"] == flow_id])


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run48d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d48d-preview.config.ts"

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 后端 + vite preview ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run48d-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 管理员登录 + 建流程 + 生成带校验头的 Webhook ----------
        admin = admin_login()
        check("管理员登录成功（O4 首登改密适配）", True)
        st, flow = api("/api/flows", "POST", {"name": "校验头冒烟", "dsl": _make_flow_dsl()}, admin)
        assert st == 201, f"建流程失败 {st} {flow}"
        flow_id = flow["id"]
        st, _ = api(f"/api/flows/{flow_id}/publish", "POST", token=admin)
        assert st == 200, f"发布失败 {st}"

        # 只填 name 无 value → 422
        st, body = api(
            f"/api/flows/{flow_id}/webhook", "POST",
            {"require_header_name": HDR_NAME}, admin,
        )
        check("API：只填 name 无 value → 422", st == 422, f"{body}")

        # name + value 成对 → 200
        st, wh = api(
            f"/api/flows/{flow_id}/webhook", "POST",
            {"with_secret": False, "require_header_name": HDR_NAME, "require_header_value": HDR_VALUE}, admin,
        )
        check(
            "API：生成 webhook 带校验头（成对）",
            st == 200 and wh.get("require_header_configured") is True and wh.get("require_header_name") == HDR_NAME,
            f"{wh}",
        )
        url = wh["url"]

        # ---------- 2. 缺头 401：无运行记录、无投递日志 ----------
        st, body = api(url, "POST", {})
        check("API：缺头触发 → 401（detail 说明头名）", st == 401 and HDR_NAME in body.get("detail", ""), f"{body}")
        check("API：401 不产生运行记录", _webhook_runs(flow_id, admin) == 0)
        st, deliv = api(f"/api/flows/{flow_id}/webhook/deliveries", token=admin)
        check("API：401 不写投递日志", st == 200 and deliv.get("total") == 0, f"{deliv}")

        # ---------- 3. 值不匹配 401 / 值匹配 200 ----------
        st, body = api(url, "POST", {}, headers={HDR_NAME: "wrong-value"})
        check("API：值不匹配 → 401", st == 401 and "不匹配" in body.get("detail", ""), f"{body}")
        st, body = api(url, "POST", {"city": "Beijing"}, headers={HDR_NAME: HDR_VALUE})
        check("API：值匹配 → 200 正常运行", st == 200 and body.get("output", {}).get("count") == 2, f"status={st}")
        check("API：匹配触发落运行记录", _webhook_runs(flow_id, admin) == 1)

        # ---------- 4. GET 状态仅掩码 + 库中密文 ----------
        st, info = api(f"/api/flows/{flow_id}/webhook", token=admin)
        check(
            "API：GET 状态回名称 + 掩码（无明文）",
            st == 200 and info.get("require_header_configured") is True
            and info.get("require_header_name") == HDR_NAME
            and info.get("require_header_value_masked") == "••••••"
            and HDR_VALUE not in json.dumps(info, ensure_ascii=False),
            f"{info}",
        )
        conn = sqlite3.connect(db_path)
        row = conn.execute(
            "SELECT require_header_name, require_header_value_enc FROM flow_webhooks WHERE flow_id = ?",
            (flow_id,),
        ).fetchone()
        conn.close()
        enc = row[1] if row else None
        check(
            "API：库中头值为 Fernet 密文（gAAAAA 前缀，不含明文）",
            row is not None and row[0] == HDR_NAME and enc and enc.startswith("gAAAAA") and HDR_VALUE not in enc,
            f"enc_len={len(enc) if enc else 0}",
        )

        # ---------- 5. PATCH：只填 value 422 / 改名沿用原值 / 清除恢复 / 重新配置 ----------
        st, body = api(f"/api/flows/{flow_id}/webhook", "PATCH", {"require_header_value": "x"}, admin)
        check("API：PATCH 只填 value 无 name → 422", st == 422, f"{body}")

        new_name = "X-Custom-Auth"
        st, body = api(f"/api/flows/{flow_id}/webhook", "PATCH", {"require_header_name": new_name}, admin)
        check("API：PATCH 只填 name → 改名沿用原值", st == 200 and body.get("require_header_name") == new_name, f"{body}")
        st, _ = api(url, "POST", {}, headers={HDR_NAME: HDR_VALUE})
        check("API：改名后旧头名失效（401）", st == 401)
        st, _ = api(url, "POST", {}, headers={new_name: HDR_VALUE})
        check("API：新头名 + 原值通过（200）", st == 200)

        st, body = api(f"/api/flows/{flow_id}/webhook", "PATCH", {"require_header_name": None}, admin)
        check("API：PATCH 清除（name=null）→ 未配置", st == 200 and body.get("require_header_configured") is False, f"{body}")
        st, _ = api(url, "POST", {})
        check("API：清除后无头触发恢复 200", st == 200)

        st, _ = api(
            f"/api/flows/{flow_id}/webhook", "PATCH",
            {"require_header_name": HDR_NAME, "require_header_value": HDR_VALUE}, admin,
        )
        check("API：PATCH 重新配置校验头", st == 200)
        st, _ = api(url, "POST", {})
        check("API：重新配置后缺头再次 401", st == 401)

        # ---------- 6. UI：弹窗回显掩码 → 清除 → 填写保存 → 改名沿用原值 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.set_default_timeout(60000)
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.add_init_script(f"localStorage.setItem('datasail_token', {json.dumps(admin)})")
            page.goto(BASE + f"/#/flows/{flow_id}", timeout=120000)
            # 等流程编辑页就绪（名称输入框出现）后打开 Webhook 弹窗
            page.wait_for_selector("input[value*='校验头冒烟']", timeout=60000)
            page.click("text=Webhook", timeout=60000)
            page.wait_for_selector("text=Webhook 触发运行", timeout=60000)
            # 弹窗已由 API 阶段配置（HDR_NAME + 掩码）
            body_txt = page.locator("body").inner_text()
            check(
                "UI：弹窗回显已配置 + 名称 + 掩码",
                "已配置" in body_txt and HDR_NAME in body_txt and "值已加密" in body_txt,
            )
            # 清除 → 二次确认 → 未配置
            page.click('[data-testid="webhook-hdr-clear"]', timeout=30000)
            page.wait_for_selector("text=清除校验请求头", timeout=30000)
            page.click("button:has-text('确认')", timeout=30000)
            page.wait_for_selector("text=已清除校验头，触发恢复为仅凭 URL", timeout=30000)
            check("UI：清除后显示未配置", "未配置（任何持有 URL 者均可触发）" in page.locator("body").inner_text())
            # 填写名称+值 → 保存 → 掩码回显
            ui_name, ui_value = "X-UI-Hook", "ui-hook-value-1"
            page.fill('[data-testid="webhook-hdr-name"]', ui_name)
            page.fill('[data-testid="webhook-hdr-value"]', ui_value)
            page.click('[data-testid="webhook-hdr-save"]', timeout=30000)
            page.wait_for_selector("text=校验头已保存：触发请求需携带该头且值匹配", timeout=30000)
            body_txt = page.locator("body").inner_text()
            check("UI：保存后掩码回显新配置", "已配置" in body_txt and ui_name in body_txt and "值已加密" in body_txt)
            st, _ = api(url, "POST", {}, headers={HDR_NAME: HDR_VALUE})
            check("UI：保存后旧头失效（401）", st == 401)
            st, _ = api(url, "POST", {}, headers={ui_name: ui_value})
            check("UI：保存后新头+值通过（200）", st == 200)
            # 修改仅改名称（值留空 = 不修改）→ 掩码回显新名称
            page.click('[data-testid="webhook-hdr-edit"]', timeout=30000)
            page.fill('[data-testid="webhook-hdr-name"]', "X-UI-Hook2")
            page.click('[data-testid="webhook-hdr-save"]', timeout=30000)
            # 等编辑态收起（edit 按钮重新出现 = 保存完成且已重渲染；toast 文案与上次相同不可作锚点）
            page.wait_for_selector('[data-testid="webhook-hdr-edit"]', timeout=30000)
            check("UI：仅改名称保存 → 掩码回显新名称", "X-UI-Hook2" in page.locator("body").inner_text())
            st, _ = api(url, "POST", {}, headers={"X-UI-Hook2": ui_value})
            check("UI：改名沿用原值（新名 + 原值通过）", st == 200)
            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            browser.close()

        # ---------- 7. 汇总 ----------
        print(f"{PREFIX}：PASS {len(passed)} / FAIL {len(failed)}")
        for name in failed:
            print(f"  FAILED: {name}")
        if failed:
            sys.exit(1)
    finally:
        _kill_ports()
        try:
            preview_cfg.unlink()
        except FileNotFoundError:
            pass
        # 临时库含 wal/shm 一并清理（SQLite WAL 模式下 -wal/-shm 同生命周期）
        for suffix in ("", "-wal", "-shm"):
            try:
                db_path.with_name(db_path.name + suffix).unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    main()
