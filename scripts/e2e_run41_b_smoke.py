#!/usr/bin/env python3
"""Run41-B INTEG 冒烟：调度链——流程运行成功后自动触发下游流程。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5333/8083，仅动这两个端口；Run40 各脚本已用 5326-5331/8076-8081，
本卡从 5333/8083 起），结束清理进程、临时库与预览配置。

覆盖（Run41-B 验收）：
1) API 前置：建 A→B 链调度（downstream_flow_id=B）→ 201 回显 + 列表
   downstream_flow_id/downstream_flow_name；自指 400；成环（B→A）400；
   PATCH 清除链（显式 null）→ 200；
2) API 链触发：手动立即执行 A 调度 → B 落一条 source=schedule 运行（参数同名透传）；
3) UI 表单：新建弹窗出现「完成后触发流程」下拉（默认不触发）；选 B 保存 →
   列表行出现「完成后触发 → B」徽标；编辑回显下游选择；
4) UI 环排除：对 B 流程新建调度时，下拉不出现 A（环目标）；
5) UI 手动立即执行 → B 出现新运行（API 复核）；
6) 全程 0 JS 错误；结束清理（删除冒烟调度 + 进程 + 临时库）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run41_b_smoke.py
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
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E41B_API_PORT", "5333"))
WEB_PORT = int(os.environ.get("E2E41B_WEB_PORT", "8083"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run41B 调度链冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 60):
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


def _runs_of(token: str, flow_id: int) -> list:
    st, body = http(f"/api/runs?flow_id={flow_id}&source=schedule&limit=50", token=token)
    return body.get("items", []) if st == 200 else []


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run41b_{stamp}.db")
    ext_db = Path(f"/tmp/datasail_run41b_ext_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d41b-preview.config.ts"
    admin_token = ""
    sched_ids: list[int] = []
    flow_ids: list[int] = []
    ds_id: int | None = None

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
        env["DATASAIL_JWT_SECRET"] = f"run41b-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 准备流程 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        conn = sqlite3.connect(ext_db)
        conn.executescript(
            "CREATE TABLE t (id INTEGER PRIMARY KEY, city TEXT);"
            "INSERT INTO t VALUES (1, 'Beijing'), (2, 'Shanghai');"
        )
        conn.commit()
        conn.close()
        st, ds = http(
            "/api/datasources", "POST",
            {"name": f"Run41B-DS-{stamp}", "db_type": "sqlite", "options": {"path": str(ext_db)}},
            admin_token,
        )
        check("API 建 sqlite 数据源 → 201", st == 201 and ds.get("id"), str(st))
        ds_id = ds.get("id")

        def make_flow(name: str, with_start_param: bool = False) -> int:
            nodes = [
                {"id": "n1", "type": "sql_source", "label": "查城市",
                 "config": {"datasource_id": ds_id, "sql": "SELECT city FROM t", "params": {}}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ]
            if with_start_param:
                nodes.insert(0, {"id": "n0", "type": "start", "label": "开始",
                                 "config": {"params": [{"name": "city", "type": "string", "required": False, "default": "Beijing"}]}})
                edges = [{"id": "e1", "source": "n0", "target": "n1"}, {"id": "e2", "source": "n1", "target": "n2"}]
            else:
                edges = [{"id": "e1", "source": "n1", "target": "n2"}]
            st, fl = http("/api/flows", "POST", {"name": name, "description": "", "dsl": {"nodes": nodes, "edges": edges}}, admin_token)
            assert st == 201 and fl.get("id"), f"建流程失败 {st} {fl}"
            st, _ = http(f"/api/flows/{fl['id']}/publish", "POST", token=admin_token)
            assert st == 200, f"发布失败 {st}"
            flow_ids.append(fl["id"])
            return fl["id"]

        a_id = make_flow(f"Run41B-A-{stamp}", with_start_param=True)
        b_id = make_flow(f"Run41B-B-{stamp}", with_start_param=True)

        # ---------- 2. API 前置断言：链调度创建 / 回显 / 自指 400 / 环 400 / 清除 ----------
        st, s1 = http(
            "/api/schedules", "POST",
            {"name": f"Run41B-Chain-{stamp}", "flow_id": a_id, "version": "v1",
             "cron": "0 9 * * *", "params": {"city": "Shanghai"}, "enabled": True,
             "downstream_flow_id": b_id},
            admin_token,
        )
        check("API 建 A→B 链调度 → 201", st == 201 and s1.get("id"), str(st))
        check("API 回显 downstream_flow_id=B", st == 201 and s1.get("downstream_flow_id") == b_id, str(s1.get("downstream_flow_id")))
        if st == 201:
            sched_ids.append(s1["id"])

        st, lst = http("/api/schedules", token=admin_token)
        hit = next((x for x in lst if x.get("id") == s1.get("id")), None)
        check("列表回显 downstream_flow_name=B 名", bool(hit) and hit.get("downstream_flow_name") == f"Run41B-B-{stamp}", str(hit.get("downstream_flow_name")) if hit else "")

        st_bad, raw_bad = http(
            "/api/schedules", "POST",
            {"name": f"Run41B-Self-{stamp}", "flow_id": a_id, "version": "v1",
             "cron": "0 9 * * *", "params": {}, "enabled": True, "downstream_flow_id": a_id},
            admin_token,
        )
        check("API 自指（downstream=自身）→ 400", st_bad == 400, str(st_bad))

        st_cycle, raw_cycle = http(
            "/api/schedules", "POST",
            {"name": f"Run41B-Cycle-{stamp}", "flow_id": b_id, "version": "v1",
             "cron": "0 9 * * *", "params": {}, "enabled": True, "downstream_flow_id": a_id},
            admin_token,
        )
        check("API 成环（B→A 且 A→B 已存在）→ 400", st_cycle == 400, str(st_cycle))

        # PATCH 清除链（显式 null）→ 200 且回显 null；再设回 B
        st_clear, s_clear = http(f"/api/schedules/{s1['id']}", "PATCH", {"downstream_flow_id": None}, admin_token)
        check("API PATCH 清除链 → 200 + null", st_clear == 200 and s_clear.get("downstream_flow_id") is None, str(s_clear.get("downstream_flow_id")))
        st_restore, _ = http(f"/api/schedules/{s1['id']}", "PATCH", {"downstream_flow_id": b_id}, admin_token)
        check("API PATCH 恢复链 → 200 + B", st_restore == 200, str(st_restore))

        # 手动立即执行 A → B 落一条 source=schedule 运行（参数同名透传 city=Shanghai）
        st_run, body_run = http(f"/api/schedules/{s1['id']}/run", "POST", token=admin_token)
        check("API 立即执行 A → ok", st_run == 200 and body_run.get("ok") is True, str(body_run.get("row_count")))
        runs_b = _runs_of(admin_token, b_id)
        check("B 出现新运行（source=schedule）", len(runs_b) == 1, f"count={len(runs_b)}")
        check("B 运行参数同名透传 city=Shanghai", bool(runs_b) and "city" in (runs_b[0].get("params_keys") or []), str(runs_b[0].get("params_keys") if runs_b else ""))

        # ---------- 3. UI：链调度表单下拉 + 列表徽标 + 编辑回显 + 手动立即执行 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        ui_name = f"Run41B-UI-{stamp}"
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
            page.goto(BASE + "/#/schedules")
            page.wait_for_selector("text=定时任务", timeout=10000)

            # 新建弹窗：出现「完成后触发流程」下拉（占位=不触发下游）
            page.locator("button:has-text('新建定时任务')").first.click()
            page.wait_for_selector("[data-testid=form-downstream]", timeout=5000)
            check("表单出现「完成后触发流程」区块", True)
            ds_placeholder = page.locator("[data-testid=form-downstream]").inner_text()
            check("下游下拉默认不触发（占位文案）", "不触发下游" in ds_placeholder, ds_placeholder[:40])

            # 选流程 A → 版本 v1 → 下游下拉选 B → 保存
            # （弹层选项是 button；表格行里同名流程名是 span/徽标，button:has-text 可精确命中弹层）
            page.locator("button:has-text('选择流程…')").first.click()
            page.wait_for_timeout(500)
            page.locator(f"button:has-text('Run41B-A-{stamp}')").first.click()
            page.wait_for_timeout(500)
            if page.locator("button:has-text('选择版本…')").count() > 0:
                page.locator("button:has-text('选择版本…')").first.click()
                page.wait_for_timeout(400)
                page.locator("button:has-text('v1')").first.click()
                page.wait_for_timeout(400)
            # 下游下拉：点开出现 B，不出现自身 A（form-downstream 容器只含自身触发钮+弹层，
            # 不含流程选择行，直接按文案断言即可）
            page.locator("[data-testid=form-downstream] button").first.click()
            page.wait_for_timeout(500)
            ddown_text = page.locator("[data-testid=form-downstream]").inner_text()
            check("下游下拉出现 B 流程", f"Run41B-B-{stamp}" in ddown_text, "")
            check("下游下拉排除自身 A", f"Run41B-A-{stamp}" not in ddown_text, "")
            page.locator(f"button:has-text('Run41B-B-{stamp}')").first.click()
            page.wait_for_timeout(400)
            page.locator("input[data-testid=schedule-cron-input]").fill("0 9 * * *")
            page.locator("input[placeholder='如：每日订单汇总同步']").fill(ui_name)
            page.locator("button:has-text('创建')").click()
            page.wait_for_selector(f"text=已创建定时任务「{ui_name}」", timeout=6000)
            check("UI 保存成功 toast「已创建定时任务…」", True)

            # 列表行：出现「完成后触发 → B」徽标
            row = page.locator("tr", has_text=ui_name)
            check("列表行出现下游箭头徽标（完成后触发 → B）", "完成后触发" in row.inner_text() and f"Run41B-B-{stamp}" in row.inner_text(), "")

            # API 复核 UI 新建调度的 downstream 落库
            st, lst = http("/api/schedules", token=admin_token)
            hit = next((x for x in lst if x["name"] == ui_name), None)
            check("API 复核 UI 新建调度 downstream=B", bool(hit) and hit.get("downstream_flow_id") == b_id, str(hit.get("downstream_flow_id")) if hit else "")
            if hit:
                sched_ids.append(hit["id"])

            # 编辑回显：下游选择 = B
            page.locator("tr", has_text=ui_name).locator("button:has-text('编辑')").click()
            page.wait_for_selector(f"text=编辑定时任务「{ui_name}」", timeout=5000)
            edit_text = page.locator("[data-testid=form-downstream]").inner_text()
            check("编辑回显下游 B", f"Run41B-B-{stamp}" in edit_text, "")
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)

            # UI 手动立即执行 → B 出现新运行（API 复核）
            runs_b_before = len(_runs_of(admin_token, b_id))
            page.locator("tr", has_text=ui_name).locator("button:has-text('立即运行')").click()
            page.wait_for_selector(f"text=运行成功", timeout=10000)
            check("UI 手动立即执行 toast 运行成功", True)
            runs_b_after = len(_runs_of(admin_token, b_id))
            check("B 出现新运行（UI 触发后 API 复核）", runs_b_after == runs_b_before + 1, f"{runs_b_before}→{runs_b_after}")

            # UI 环排除：对 B 流程新建调度时下拉不出现 A
            page.locator("button:has-text('新建定时任务')").first.click()
            page.wait_for_selector("[data-testid=form-downstream]", timeout=5000)
            page.locator("button:has-text('选择流程…')").first.click()
            page.wait_for_timeout(500)
            page.locator(f"button:has-text('Run41B-B-{stamp}')").first.click()
            page.wait_for_timeout(500)
            page.locator("[data-testid=form-downstream] button").first.click()
            page.wait_for_timeout(500)
            ddown2 = page.locator("[data-testid=form-downstream]").inner_text()
            check("UI 环排除：B 的下游下拉不出现 A", f"Run41B-A-{stamp}" not in ddown2, "")
            # 直接点「取消」关弹窗（Select 与 Modal 都在 document 监听 Escape，单次 Escape 会双关，
            # 点按钮更稳；mousedown 在外会同时收起下拉）
            page.locator("button:has-text('取消')").first.click()
            page.wait_for_timeout(300)
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 4. 清理冒烟数据 ----------
        for sid in sched_ids:
            http(f"/api/schedules/{sid}", "DELETE", token=admin_token)
        check("清理冒烟调度 %d 个" % len(sched_ids), True)
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
        if ds_id:
            http(f"/api/datasources/{ds_id}", "DELETE", token=admin_token)
        try:
            ext_db.unlink()
        except OSError:
            pass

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
