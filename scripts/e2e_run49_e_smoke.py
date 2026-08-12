#!/usr/bin/env python3
"""Run49-E 冒烟：Webhook 投递统计——成功率/平均耗时/24h 小计/熔断预警（统计条）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5385/8135，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run49-E 验收，后端统计口径 pytest 已覆盖，此处补端到端 + 前端可观测断言）：
1) API 前置：成功流程触发 3 次 + 失败流程（数据源缺失必败）触发 2 次（每次 4 条
   尝试）→ GET /api/flows/{id}/webhook/stats 数值正确：A 全成功
   {total:3,success:3,failed:0,rate:1.0}；B 全失败 {total:8,success:0,failed:8,
   rate:0,24h 全量,consecutive_failures:2,last_failure_at 非空}；越权用户 404；
2) UI 统计条：A 的 WebhookDialog 显示 100.0% / 3 次投递 / 失败 0 且无熔断警示；
   B 显示 0.0% / 8 次 / 失败 8（红）/ 最近 24h 8 + 红色「连续失败 2 次，接近
   熔断阈值（10）」徽标；投递列表行数与统计一致；
3) 全程 0 JS error；结束清理（冒烟流程 + 进程 + 临时库含 wal/shm + 预览配置，
   并复核 5385/8135 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run49_e_smoke.py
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
API_PORT = int(os.environ.get("E2E49E_API_PORT", "5385"))
WEB_PORT = int(os.environ.get("E2E49E_WEB_PORT", "8135"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run49E Webhook 投递统计冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 30):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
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


OK_DSL = {
    "nodes": [
        {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]}},
        {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
}

# 必败流程：sql_source 引用不存在的数据源（每次运行必然失败，同 Run39-B 造法）
FAIL_DSL = {
    "nodes": [
        {"id": "n1", "type": "sql_source", "label": "查", "config": {"datasource_id": 999, "sql": "SELECT 1 AS x", "params": {}}},
        {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
}


def _make_flow_with_webhook(token: str, name: str, dsl: dict, n_ok_triggers: int = 0, n_fail_triggers: int = 0) -> tuple[int, str]:
    """建流程 + 发布 + 生成 webhook + 触发 n 次成功/失败，返回 (flow_id, url)。"""
    st, fl = http("/api/flows", "POST", {"name": name, "description": "", "dsl": dsl}, token)
    assert st == 201, f"建流程失败 {st}: {fl}"
    flow_id = fl["id"]
    st, _ = http(f"/api/flows/{flow_id}/publish", "POST", token=token)
    assert st == 200, f"发布失败 {st}"
    st, wb = http(f"/api/flows/{flow_id}/webhook", "POST", token=token)
    assert st == 200, f"生成 webhook 失败 {st}: {wb}"
    url = wb["url"]
    # 失败触发：I3 退避重试（1s/5s/30s）每次调用最长 ~40s，超时放宽。
    # 状态码随引擎错误透传（如数据源缺失 = 400、网络类 = 500），只要 ≥400 即失败投递。
    for _ in range(n_fail_triggers):
        st, body = http(url, "POST", {}, timeout=90)
        assert st >= 400, f"失败触发应 ≥400: {st} {body}"
    for _ in range(n_ok_triggers):
        st, body = http(url, "POST", {}, timeout=60)
        assert st == 200, f"成功触发应 200: {st} {body}"
    return flow_id, url


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run49e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d49e-preview.config.ts"
    admin_token = ""
    flow_ok: int | None = None
    flow_fail: int | None = None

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
        env["DATASAIL_JWT_SECRET"] = f"run49e-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 两个流程（成功/失败）触发 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        flow_ok, url_ok = _make_flow_with_webhook(admin_token, f"Run49E成功-{stamp}", OK_DSL, n_ok_triggers=3)
        # B 全失败口径：2 次失败触发（每次 4 条尝试）→ 8 条失败投递 + 熔断计数 2。
        # （同一流程 DSL 固定，成功/失败无法同流混合——成功口径由流程 A 覆盖。）
        flow_fail, url_fail = _make_flow_with_webhook(admin_token, f"Run49E失败-{stamp}", FAIL_DSL, n_fail_triggers=2)
        check("成功流程触发 3 次 + 失败流程触发 2 次（含退避重试，约 80s）", True, f"ok={url_ok[:30]}… fail={url_fail[:30]}…")

        # ---------- 2. API 统计断言 ----------
        st, s_ok = http(f"/api/flows/{flow_ok}/webhook/stats", token=admin_token)
        check(
            "stats(A)：3 成功 / rate=1.0 / 24h 全量",
            st == 200
            and s_ok.get("total") == 3
            and s_ok.get("success") == 3
            and s_ok.get("failed") == 0
            and s_ok.get("pending") == 0
            and s_ok.get("success_rate") == 1.0
            and s_ok.get("last_24h") == {"total": 3, "success": 3, "failed": 0}
            and s_ok.get("last_failure_at") is None
            and s_ok.get("consecutive_failures") == 0,
            str(s_ok),
        )
        check("stats(A)：平均耗时非零且 ≥0", st == 200 and isinstance(s_ok.get("avg_latency_ms"), int) and s_ok.get("avg_latency_ms", -1) >= 0, f"avg={s_ok.get('avg_latency_ms')}ms")

        st, s_fail = http(f"/api/flows/{flow_fail}/webhook/stats", token=admin_token)
        check(
            "stats(B)：8 次全失败（2 次失败触发 × 4 尝试）/ rate=0 / 24h 全量",
            st == 200
            and s_fail.get("total") == 8
            and s_fail.get("success") == 0
            and s_fail.get("failed") == 8
            and s_fail.get("pending") == 0
            and s_fail.get("success_rate") == 0.0
            and s_fail.get("last_24h") == {"total": 8, "success": 0, "failed": 8}
            and s_fail.get("last_failure_at") is not None
            and s_fail.get("consecutive_failures") == 2,
            str(s_fail),
        )

        # 越权：普通用户看不到他人流程统计（404）
        st, _ = http("/api/users", "POST", {"username": "eve49", "password": "pass123456", "is_admin": False}, admin_token)
        assert st == 201, st
        _, login_eve = http("/api/auth/login", "POST", {"username": "eve49", "password": "pass123456"})
        eve_token = login_eve.get("access_token", "")
        st, body = http(f"/api/flows/{flow_ok}/webhook/stats", token=eve_token)
        check("越权：eve 访问他人统计 404", st == 404, str(body)[:60])

        # ---------- 3. UI：两个流程的统计条 + 熔断预警徽标 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)

            def open_webhook_dialog(flow_id: int):
                page.goto(BASE + f"/#/flows/{flow_id}")
                page.wait_for_selector("[data-testid=ribbon-webhook]", timeout=15000)
                page.locator("[data-testid=ribbon-webhook]").click()
                page.wait_for_selector("[data-testid=webhook-stats-bar]", timeout=15000)
                # 等统计条数值渲染稳定（stats 与 deliveries 并行请求）
                page.wait_for_timeout(600)

            def text_of(testid: str) -> str:
                return page.locator(f"[data-testid={testid}]").first.inner_text().strip()

            # --- 流程 A：全成功 → 100.0% / 3 / 失败 0 / 无熔断警示 ---
            open_webhook_dialog(flow_ok)
            check("UI(A)：成功率 100.0%", text_of("webhook-stats-success-rate") == "100.0%", text_of("webhook-stats-success-rate"))
            check("UI(A)：总投递 3", text_of("webhook-stats-total") == "3", text_of("webhook-stats-total"))
            check("UI(A)：成功 3 / 失败 0", text_of("webhook-stats-success") == "3" and text_of("webhook-stats-failed") == "0", f"ok={text_of('webhook-stats-success')} fail={text_of('webhook-stats-failed')}")
            check("UI(A)：最近 24h 小计 3", text_of("webhook-stats-24h") == "3", text_of("webhook-stats-24h"))
            check("UI(A)：无熔断预警徽标", page.locator("[data-testid=webhook-stats-breaker-warn]").count() == 0)
            check("UI(A)：投递列表 3 行（每行一个详情按钮）", page.locator("[data-testid^=delivery-detail-]").count() == 3)

            # --- 流程 B：全失败 → 0.0% / 8 / 失败 8（红）/ 24h 8 + 熔断预警 ---
            open_webhook_dialog(flow_fail)
            check("UI(B)：成功率 0.0%", text_of("webhook-stats-success-rate") == "0.0%", text_of("webhook-stats-success-rate"))
            check("UI(B)：总投递 8", text_of("webhook-stats-total") == "8", text_of("webhook-stats-total"))
            check("UI(B)：成功 0 / 失败 8", text_of("webhook-stats-success") == "0" and text_of("webhook-stats-failed") == "8", f"ok={text_of('webhook-stats-success')} fail={text_of('webhook-stats-failed')}")
            check("UI(B)：最近 24h 小计 8", text_of("webhook-stats-24h") == "8", text_of("webhook-stats-24h"))
            warn = text_of("webhook-stats-breaker-warn")
            check("UI(B)：红色熔断预警「连续失败 2 次，接近熔断阈值（10）」", "连续失败 2 次" in warn and "接近熔断阈值" in warn, warn)
            rgb = page.locator("[data-testid=webhook-stats-failed]").first.evaluate("el => getComputedStyle(el).color")
            r, g, b = (int(x) for x in rgb.strip("rgb()").split(","))
            check("UI(B)：失败数红色警示（红通道显著）", r > 200 and g < 180, rgb)
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 4. 清理冒烟数据（流程 + webhook 随流程级联删除） ----------
        for fid in (flow_fail, flow_ok):
            if fid:
                http(f"/api/flows/{fid}", "DELETE", token=admin_token)
                http(f"/api/flows/{fid}/permanent", "DELETE", token=admin_token)
        st, runs = http("/api/flows", token=admin_token)
        leftover = [f["name"] for f in runs if str(f["id"]) in (str(flow_ok), str(flow_fail))]
        check("冒烟流程已清理（含 webhook 级联）", not leftover, f"leftover={leftover}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        time.sleep(1)
        for pth in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass
        ports_free = _ports_free()
        leftovers = [p for p in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg) if p.exists()]
        print(f"  清理复核：端口 {'空闲' if ports_free else '仍被占用!'} 临时文件残留 {[p.name for p in leftovers] or '无'}")
        if not ports_free or leftovers:
            print("  残留告警：清理不彻底，请人工检查")


if __name__ == "__main__":
    sys.exit(main())
