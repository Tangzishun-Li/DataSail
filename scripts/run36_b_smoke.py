#!/usr/bin/env python3
"""Run36-B E2E 冒烟：Webhook 失败投递手动重试（后端 retry 端点 + 前端「重试」按钮）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口），结束清理进程与临时文件。
用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/run36_b_smoke.py

覆盖（Run36-B 验收）：
1) API：建 sqlite 数据源（表缺失）→ 流程 sql_source→output → 发布 → 生成 webhook →
   触发 → 运行失败（1s/5s/30s 退避 4 次尝试，~40s）→ 4 条 failed 投递（带 run_id）；
2) API：补建表（修复根因）→ POST retry 最新失败投递 → 200：新投递 success
   （attempts 续号 4+1=5）、原记录保留并标 retried_at、运行历史 +1 ok、审计落 retry；
3) API：同投递再 retry → 409（已重试）；另一条 failed 投递 retry → 200（attempts=4）；
4) UI：流程编辑器 → Webhook 弹窗 → 失败未重试行「重试」按钮 → 二次确认 →
   成功 toast → 列表刷新（新 success 行置顶、原行「已重试」徽标、按钮隐藏）；
5) 全程 0 JS 错误；结束清理（进程、隔离库、数据文件、预览配置）。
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
API_PORT = int(os.environ.get("E2E36B_API_PORT", "5300"))
WEB_PORT = int(os.environ.get("E2E36B_WEB_PORT", "8050"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run36B webhook重试冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 120):
    path = urllib.parse.quote(path, safe="/:?&=%")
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


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run36b_{stamp}.db")
    data_file = Path(f"/tmp/datasail_run36b_{stamp}_data.db")
    preview_cfg = ROOT / "frontend" / "d36b-preview.config.ts"
    backend_proc = frontend_proc = None
    admin_token = ""
    flow_id = 0
    webhook_url = ""
    delivery_ids: list[int] = []  # 触发产生的 4 条失败投递 id（新→旧）

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()
        if data_file.exists():
            data_file.unlink()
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
        env["DATASAIL_JWT_SECRET"] = f"run36b-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 登录 ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login, str(login.get("must_change_password")))
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert admin_token, "登录失败"

        # ---------- 2. API 准备：sqlite 数据源（表缺失）+ 流程 + webhook ----------
        st, ds = api("/api/datasources", "POST", {"name": "冒烟库", "db_type": "sqlite", "options": {"path": str(data_file)}}, admin_token)
        assert st == 201, (st, ds)
        ds_id = ds["id"]
        dsl = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "查", "config": {"datasource_id": ds_id, "sql": "SELECT * FROM t1", "params": {}}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, r = api("/api/flows", "POST", {"name": f"Run36B重试冒烟-{stamp}", "dsl": dsl}, admin_token)
        assert st == 201, (st, r)
        flow_id = r["id"]
        st, _ = api(f"/api/flows/{flow_id}/publish", "POST", {}, admin_token)
        assert st == 200, st
        st, r = api(f"/api/flows/{flow_id}/webhook", "POST", {"with_secret": False}, admin_token)
        assert st == 200 and r.get("url"), (st, r)
        webhook_url = r["url"]  # 相对路径 /api/webhook/{token}
        check("API：数据源 + 流程 + 发布 + Webhook 就绪", True, f"ds={ds_id} flow={flow_id}")

        # ---------- 3. 触发 → 运行失败（4 次尝试 ~40s）→ 4 条 failed 投递 ----------
        t0 = time.time()
        st, r = api(webhook_url, "POST", {}, timeout=150)  # 直接打公开触发端点
        dur = time.time() - t0
        check("API：触发失败运行（同步 4 次尝试后返回 400）", st == 400, f"status={st} dur={dur:.0f}s")
        st, rows = api(f"/api/flows/{flow_id}/webhook/deliveries", token=admin_token)
        assert st == 200, st
        items = rows["items"]
        delivery_ids = [d["id"] for d in items]
        check("API：4 条 failed 投递且均带 run_id", len(items) == 4 and all(d["status"] == "failed" and d["run_id"] for d in items), f"n={len(items)}")
        check("API：投递列表透出 run_id/retried_at 字段", all("run_id" in d and "retried_at" in d for d in items))

        # ---------- 4. 修复根因（补建表）→ API 重试最新失败投递 → 成功 ----------
        conn = sqlite3.connect(str(data_file))
        try:
            conn.execute("CREATE TABLE t1 (x INTEGER, y TEXT)")
            conn.execute("INSERT INTO t1 VALUES (1, 'a'), (2, 'b')")
            conn.commit()
        finally:
            conn.close()
        check("API：补建表修复根因", True)

        newest_id, orig_attempts = delivery_ids[0], items[0]["attempts"]  # 最新一条（attempts=4）
        st, r = api(f"/api/flows/{flow_id}/webhook/deliveries/{newest_id}/retry", "POST", {}, admin_token)
        check("API：重试最新失败投递 → 200", st == 200, str(r.get("status")))
        check("API：重试结果 success + 新 delivery_id > 原 id", r.get("status") == "success" and r.get("delivery_id", 0) > newest_id, f"new={r.get('delivery_id')}")
        check("API：重试响应带 run_id", r.get("run_id", 0) > 0)
        new_id = r["delivery_id"]
        new_run_id = r["run_id"]

        st, rows = api(f"/api/flows/{flow_id}/webhook/deliveries", token=admin_token)
        items = rows["items"]
        top = items[0]
        check("API：列表新投递 success + attempts 续号", top["id"] == new_id and top["status"] == "success" and top["attempts"] == orig_attempts + 1, f"attempts={top.get('attempts')}")
        check("API：新投递 run_id 指向重试运行", top["run_id"] == new_run_id)
        orig = next(x for x in items if x["id"] == newest_id)
        check("API：原失败记录保留 + retried_at 已标记", orig["status"] == "failed" and orig["retried_at"] is not None)

        # ---------- 5. 幂等与冲突：同投递再重试 409；另一条 failed 重试成功 ----------
        st, r = api(f"/api/flows/{flow_id}/webhook/deliveries/{newest_id}/retry", "POST", {}, admin_token)
        check("API：已重试投递再重试 → 409", st == 409, str(r.get("detail")))
        second_id = delivery_ids[1]  # 第二条（attempts=3，未重试）
        st, r = api(f"/api/flows/{flow_id}/webhook/deliveries/{second_id}/retry", "POST", {}, admin_token)
        check("API：另一条 failed 投递重试 → 200", st == 200 and r.get("status") == "success", f"status={st}")
        second_new_id = r["delivery_id"]

        # ---------- 6. 运行历史 + 审计 ----------
        st, runs = api("/api/runs?source=webhook&page_size=10", token=admin_token)
        assert st == 200, st
        run_items = runs["items"]
        check("API：webhook 运行历史 3 条（1 error + 2 ok）", runs["total"] == 3 and all(x["status"] in ("ok", "error") for x in run_items), f"total={runs.get('total')}")
        st, audits = api("/api/admin/audit-logs?action=retry", token=admin_token)
        check("API：审计落 2 条 action=retry（含 flow/run 关联）", st == 200 and audits["total"] == 2, f"total={audits.get('total')}")
        a0 = audits["items"][0]["detail"]
        check("API：审计 detail 含 flow_id/delivery_id/run_id，不含入参", a0.get("flow_id") == flow_id and a0.get("run_id", 0) > 0 and "params" not in a0, str(list(a0.keys())))

        # ---------- 7. UI：Webhook 弹窗失败行「重试」→ 确认 → 成功 toast → 刷新 ----------
        # 此时未重试的失败行只剩 delivery_ids[2]（attempts=2）与 delivery_ids[3]（attempts=1）
        ui_target_id = delivery_ids[2]
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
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
            page.wait_for_url("**/#/dashboard", timeout=10000)
            check("UI：admin 登录成功", True)

            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_selector("button:has-text('Webhook')", timeout=15000)
            page.click("button:has-text('Webhook')")
            page.wait_for_selector(".ds-modal-in [data-testid='delivery-retry-" + str(ui_target_id) + "']", timeout=10000)
            modal = page.locator(".ds-modal-in")
            check("UI：失败未重试行显示「重试」按钮", modal.locator(f"[data-testid='delivery-retry-{ui_target_id}']").count() == 1)
            check("UI：已重试行显示「已重试」徽标且无按钮", modal.locator(f"[data-testid='delivery-retried-{newest_id}']").count() == 1 and modal.locator(f"[data-testid='delivery-retry-{newest_id}']").count() == 0)

            modal.locator(f"[data-testid='delivery-retry-{ui_target_id}']").click()
            page.wait_for_selector("[data-testid='delivery-retry-confirm']", timeout=5000)
            check("UI：点击后弹二次确认（说明文案）", page.locator("[data-testid='delivery-retry-confirm']").inner_text().count("原入参与版本") == 1)
            page.click("[data-testid='delivery-retry-confirm-ok']")
            page.wait_for_selector("text=重试成功，投递已重新执行", timeout=15000)
            check("UI：重试成功 toast", True)

            # 列表刷新：新 success 行置顶；原行变「已重试」；其余失败行仍可重试
            page.wait_for_selector(f".ds-modal-in [data-testid='delivery-retried-{ui_target_id}']", timeout=10000)
            check("UI：原行刷新后显示「已重试」徽标", True)
            check("UI：原行「重试」按钮已隐藏", modal.locator(f"[data-testid='delivery-retry-{ui_target_id}']").count() == 0)
            check("UI：最新行 success（无按钮无徽标）", modal.locator(f"[data-testid='delivery-retry-{second_new_id}']").count() == 0 and modal.locator(f"[data-testid='delivery-retried-{second_new_id}']").count() == 0)
            check("UI：最旧失败行仍可重试（按钮保留）", modal.locator(f"[data-testid='delivery-retry-{delivery_ids[3]}']").count() == 1)

            real = [e for e in js_errors + page_errors if "favicon" not in e.lower()]
            check("全程 0 JS error", len(real) == 0, "; ".join(real[:3]))
            browser.close()

    except Exception as e:
        failed.append(f"异常中断: {e}")
        raise
    finally:
        _kill_ports()
        for f in (db_path, data_file, preview_cfg):
            try:
                f.unlink()
            except OSError:
                pass

    print(f"\n{PREFIX}：{len(passed)} PASS / {len(failed)} FAIL")
    for f in failed:
        print("  FAIL " + f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
