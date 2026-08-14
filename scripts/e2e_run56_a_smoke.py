#!/usr/bin/env python3
"""Run56-A E2E 冒烟：Webhook 失败投递批量重试——多选 / 重试选中按钮 / 二次确认 /
toast retried/skipped / 刷新清空选中 / 后端 skipped·404·校验口径 / 0 JS error。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5384/8134，可用环境变量 E2E56A_API_PORT / E2E56A_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run56_a_smoke.py

覆盖（对照验收清单，断言 19）：
1) API 准备：建「缺表」失败流程 → 发布 → 生成 Webhook → 触发失败（~40s 退避
   4 次尝试）→ 4 条 failed 投递（带 run_id）；
2) API 批量口径：补表修复根因后 batch-retry [id0,id1,id0]（含重复 id）→ 200
   {retried:2, skipped:0}（去重）+ 新 success 记录 + 原记录 retried_at；
   batch-retry [已重试, 不存在] → 404 全跳过；空 ids / 101 条 → 422；未登录 401；
3) UI 闭环：failed tab 失败未重试行出现勾选框（success/已重试行不可选）→ 勾选
   2 条 → 工具栏「重试选中（2）」→ 点击弹二次确认 → 确认 → toast「已重试 2 条
   投递，跳过 0 条」→ 列表刷新后原行变「已重试」徽标 + 勾选清空（重试选中按钮
   回到禁用）；
4) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、
   preview 配置）。

服务自管模式照 scripts/e2e_run55_c_smoke.py（本轮 5384/8134）。
"""
from __future__ import annotations

import json
import os
import select
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E56A_API_PORT", "5384"))
WEB_PORT = int(os.environ.get("E2E56A_WEB_PORT", "8134"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run56A批量重试冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 30):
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


def wait_for(page, sel: str, timeout: float = 15.0) -> bool:
    """轮询等待选择器命中（React 状态更新后 DOM 重渲染）。timeout 单位：秒。"""
    deadline = time.time() + timeout
    last = 0
    while time.time() < deadline:
        try:
            c = page.locator(sel).count()
            if c > 0:
                return True
            last = c
        except Exception:
            pass
        time.sleep(0.2)
    print(f"  [dbg] wait {sel} TIMEOUT (last={last})", flush=True)
    return False


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run56a_{stamp}.db")   # 后端应用库（隔离）
    data_file = Path(f"/tmp/datasail_run56a_{stamp}_data.sqlite")  # 数据源文件（sqlite）
    preview_cfg = ROOT / "frontend" / "d56a-preview.config.ts"
    flow_id: int | None = None

    try:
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
        env["DATASAIL_JWT_SECRET"] = f"run56a-{stamp}-secret-0123456789abcdef"
        backend_log: list[str] = []
        frontend_log: list[str] = []

        def _spawn(cmd, cwd):
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            _our_pgids.append(proc.pid)
            return proc

        backend_proc = _spawn(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
            ROOT / "backend",
        )
        frontend_proc = _spawn(
            ["npx", "vite", "preview", "--config", preview_cfg.name],
            ROOT / "frontend",
        )
        time.sleep(6)
        if backend_proc.poll() is not None:
            print(f"[dbg] backend exited rc={backend_proc.returncode} early", flush=True)
            r, _, _ = select.select([backend_proc.stdout], [], [], 2) if backend_proc.stdout else (None, None, None)
            if r:
                print("[dbg] backend stderr:", os.read(backend_proc.stdout.fileno(), 65536).decode("utf-8", "replace")[:3000], flush=True)
        ready = _wait_ready()
        for log, proc in ((backend_log, backend_proc), (frontend_log, frontend_proc)):
            if proc.stdout is None:
                continue
            try:
                r, _, _ = select.select([proc.stdout], [], [], 2)
                if r:
                    log.append(os.read(proc.stdout.fileno(), 65536).decode("utf-8", "replace"))
            except Exception:
                pass
        check("自管服务就绪（后端 %d + 前端 %d）" % (API_PORT, WEB_PORT), ready, f"db={db_path.name}")
        if not ready:
            print("  [backend log]", " | ".join(backend_log)[-1500:])
            print("  [frontend log]", " | ".join(frontend_log)[-1500:])

        # ---------- 1. 登录 + 建「缺表」失败流程 + Webhook + 制造失败投递 ----------
        admin = admin_login()
        check("管理员登录成功（O4 首登改密适配）", True)

        # sqlite 数据源（指向 data_file，建库但不建 t1 表 → 运行必失败）
        st, ds = api("/api/datasources", "POST", {
            "name": f"Run56A数据源-{stamp}",
            "db_type": "sqlite",
            "options": {"path": str(data_file)},
        }, admin)
        assert st == 201, (st, ds)
        ds_id = ds["id"]
        dsl = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "查", "config": {"datasource_id": ds_id, "sql": "SELECT * FROM t1", "params": {}}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, flow = api("/api/flows", "POST", {"name": f"Run56A批量重试-{stamp}", "dsl": dsl}, admin)
        assert st == 201, (st, flow)
        flow_id = flow["id"]
        st, _ = api(f"/api/flows/{flow_id}/publish", "POST", {}, admin)
        assert st == 200, st
        st, wh = api(f"/api/flows/{flow_id}/webhook", "POST", {}, admin)
        assert st == 200 and wh.get("url"), (st, wh)
        webhook_url = wh["url"]
        check("API：数据源 + 流程 + 发布 + Webhook 就绪", True, f"flow={flow_id}")

        t0 = time.time()
        st, r = api(webhook_url, "POST", {}, timeout=150)
        dur = time.time() - t0
        check("API：触发失败运行（4 次尝试 ~40s 后返回 400）", st == 400, f"status={st} dur={dur:.0f}s")
        st, rows = api(f"/api/flows/{flow_id}/webhook/deliveries", token=admin)
        items = rows["items"]
        delivery_ids = [d["id"] for d in items]
        check(
            "API：4 条 failed 投递且均带 run_id（可重试前提）",
            len(items) == 4 and all(d["status"] == "failed" and d["run_id"] for d in items),
            f"n={len(items)}",
        )

        # ---------- 2. 修复根因（补建 t1 表）→ API 批量口径 ----------
        conn = sqlite3.connect(str(data_file))
        try:
            conn.execute("CREATE TABLE t1 (x INTEGER, y TEXT)")
            conn.execute("INSERT INTO t1 VALUES (1, 'a'), (2, 'b')")
            conn.commit()
        finally:
            conn.close()
        check("API：补建表修复根因（重试将成功）", True)

        # 批量重试 [id0, id1, id0]：重复 id 去重 → retried=2
        st, r = api(
            f"/api/flows/{flow_id}/webhook/deliveries/batch-retry", "POST",
            {"ids": [delivery_ids[0], delivery_ids[1], delivery_ids[0]]}, admin, timeout=120,
        )
        check("API：batch-retry 3 个 id（含 1 重复）→ 200", st == 200, f"status={st}")
        check(
            "API：{retried:2, skipped:0}（同请求重复 id 只处理一次）",
            r.get("retried") == 2 and r.get("skipped") == [],
            f"resp={r}",
        )
        st, rows = api(f"/api/flows/{flow_id}/webhook/deliveries", token=admin)
        items = rows["items"]
        top_ids = [d["id"] for d in items]
        new_rows = [d for d in items if d["id"] not in delivery_ids]
        check("API：新增 2 条 success 投递（attempts 续号）", len(new_rows) == 2 and all(d["status"] == "success" for d in new_rows), f"new={len(new_rows)}")
        orig0 = next(d for d in items if d["id"] == delivery_ids[0])
        orig1 = next(d for d in items if d["id"] == delivery_ids[1])
        check(
            "API：原失败记录保留 + retried_at 已标记（可追溯）",
            orig0["retried_at"] is not None and orig1["retried_at"] is not None and orig0["status"] == "failed",
        )

        # 全跳过：已重试 + 不存在 → 404
        st, r = api(
            f"/api/flows/{flow_id}/webhook/deliveries/batch-retry", "POST",
            {"ids": [delivery_ids[0], 999999]}, admin, timeout=60,
        )
        check("API：全跳过（已重试+不存在）→ 404 带 detail", st == 404 and "没有可重试" in str(r.get("detail")), f"status={st} detail={r.get('detail')}")

        # 校验：空 ids / 超 100 → 422；未登录 → 401
        st, r = api(f"/api/flows/{flow_id}/webhook/deliveries/batch-retry", "POST", {"ids": []}, admin)
        check("API：空 ids → 422", st == 422, f"status={st}")
        st, r = api(f"/api/flows/{flow_id}/webhook/deliveries/batch-retry", "POST", {"ids": list(range(1, 102))}, admin)
        check("API：101 条 ids → 422", st == 422, f"status={st}")
        st, r = api(f"/api/flows/{flow_id}/webhook/deliveries/batch-retry", "POST", {"ids": [delivery_ids[2]]})
        check("API：未登录 batch-retry → 401", st == 401, f"status={st}")

        # 审计一行（可查）
        st, audits = api("/api/admin/audit-logs?action=webhook_delivery_batch_retry", token=admin)
        check("API：审计可查（action=webhook_delivery_batch_retry ≥1 行）", st == 200 and audits.get("total", 0) >= 1, f"total={audits.get('total')}")

        # ---------- 3. UI 闭环：failed tab 多选 → 批量重试 → toast → 刷新清空 ----------
        ui_ids = [delivery_ids[2], delivery_ids[3]]  # 剩余两条未重试失败投递
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.set_default_timeout(60000)
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.add_init_script(f"localStorage.setItem('datasail_token', {json.dumps(admin)})")
            page.goto(BASE + f"/#/flows/{flow_id}", timeout=120000)
            page.wait_for_selector("[data-testid=ribbon-webhook]", timeout=60000)
            page.click("[data-testid=ribbon-webhook]", timeout=30000)
            page.wait_for_selector("[data-testid=delivery-tab-failed]", timeout=60000)
            page.click("[data-testid=delivery-tab-failed]", timeout=30000)
            # 失败 tab：未重试行有勾选框；已重试行无；success 行（在 all tab 下）无
            ok_check = wait_for(page, f"[data-testid=delivery-check-{ui_ids[0]}]", timeout=15) and wait_for(page, f"[data-testid=delivery-check-{ui_ids[1]}]", timeout=5)
            check("UI：failed tab 失败未重试行出现勾选框（可多选）", ok_check)
            check(
                "UI：已重试行不可选（无勾选框）",
                page.locator(f"[data-testid=delivery-check-{delivery_ids[0]}]").count() == 0,
            )
            page.click("[data-testid=delivery-tab-all]", timeout=30000)
            page.wait_for_selector(f"[data-testid=delivery-detail-{top_ids[0]}]", timeout=15000)
            success_sel = page.locator(f"[data-testid=delivery-check-{new_rows[0]['id']}]").count() == 0
            page.click("[data-testid=delivery-tab-failed]", timeout=30000)
            wait_for(page, f"[data-testid=delivery-check-{ui_ids[0]}]", timeout=15)
            check("UI：success 投递不可选（all tab 下无勾选框）", success_sel)

            # 勾选 2 条 → 按钮计数 → 二次确认 → 确认 → toast
            page.click(f"[data-testid=delivery-check-{ui_ids[0]}]")
            page.click(f"[data-testid=delivery-check-{ui_ids[1]}]")
            btn_ok = wait_for(page, "[data-testid=delivery-batch-retry-btn]:not([disabled])", timeout=10)
            btn_text = page.locator("[data-testid=delivery-batch-retry-btn]").inner_text()
            check("UI：勾选 2 条 → 「重试选中（2）」可点", btn_ok and btn_text.strip() == "重试选中（2）", f"text={btn_text.strip()!r}")

            page.click("[data-testid=delivery-batch-retry-btn]")
            modal_ok = wait_for(page, "[data-testid=delivery-batch-retry-confirm]", timeout=10)
            check("UI：点击后弹二次确认", modal_ok)
            page.click("[data-testid=delivery-batch-retry-confirm-ok]")
            toast_ok = wait_for(page, "[role=status]:has-text('已重试 2 条投递，跳过 0 条')", timeout=30)
            check("UI：toast「已重试 2 条投递，跳过 0 条」", toast_ok)

            # 刷新后：原行变「已重试」徽标 + 勾选清空（按钮回禁用）
            mark_ok = wait_for(page, f"[data-testid=delivery-retried-{ui_ids[0]}]", timeout=20) and wait_for(page, f"[data-testid=delivery-retried-{ui_ids[1]}]", timeout=5)
            check("UI：刷新后原行变「已重试」徽标", mark_ok)
            check(
                "UI：完成后勾选清空（重试选中按钮回禁用 0）",
                page.locator("[data-testid=delivery-batch-retry-btn]").is_disabled()
                and "（0）" in page.locator("[data-testid=delivery-batch-retry-btn]").inner_text(),
            )

            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            if page_errors or js_errors:
                print(f"  [dbg] UI 期间 js={js_errors[:4]} page={page_errors[:4]}", flush=True)
            browser.close()

        # ---------- 4. 清理冒烟数据 + 结束零残留复核 ----------
        if flow_id:
            api(f"/api/flows/{flow_id}", "DELETE", token=admin)
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        for f in (db_path, data_file):
            for suffix in ("", "-wal", "-shm"):
                try:
                    f.with_name(f.name + suffix).unlink()
                except FileNotFoundError:
                    pass
        time.sleep(0.5)
        residue = [port for port in PORTS if subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True).stdout.strip()]
        db_left = any(db_path.with_name(db_path.name + s).exists() for s in ("", "-wal", "-shm"))
        data_left = any(data_file.with_name(data_file.name + s).exists() for s in ("", "-wal", "-shm"))
        cfg_left = preview_cfg.exists()
        check("结束零残留（无监听 / 临时库含 wal/shm / 数据文件 / preview 配置）", not residue and not db_left and not data_left and not cfg_left)

        # ---------- 5. 汇总 ----------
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
        for f in (db_path, data_file):
            for suffix in ("", "-wal", "-shm"):
                try:
                    f.with_name(f.name + suffix).unlink()
                except FileNotFoundError:
                    pass


if __name__ == "__main__":
    main()
