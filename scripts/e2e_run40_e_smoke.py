#!/usr/bin/env python3
"""Run40-E INTEG 冒烟：结果列数据脱敏（数据源 mask_fields → 输出层打码）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5326/8076，仅动这两个端口；Run39-E 5309/8059 → Run40-E 5326/8076），
结束清理进程、临时库与预览配置。

覆盖（Run40-E 验收）：
1) API 前置：创建数据源带 mask_fields=["phone*","id_card","email"] → 201 且回显；
   非法配置（空串元素 / 非字符串 / 非数组）→ 422；
2) API 引擎链路：SQLite 外部库（手机号/身份证/邮箱列）→ 流程 → 发布 → 开放端口调用
   → 响应 records 已打码（138****1234 / 110***********123X / a***@example.com）
   + _masked_columns 透传；导出 CSV 同样含打码值、不含原始值；
3) UI 表单：数据源表单「脱敏字段」标签输入渲染（placeholder phone*/id_card/email）；
   UI 新建数据源带脱敏字段保存 → 列表 API 复核落库；浏览表结构命中列显示 🔒；
4) UI 试运行：打开流程编辑器 → 试运行 → 结果列值打码 + 列头 🔒 提示；
5) 全程 0 JS 错误；结束清理（删除冒烟数据源/流程 + 进程 + 临时库）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run40_e_smoke.py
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
API_PORT = int(os.environ.get("E2E40E_API_PORT", "5326"))
WEB_PORT = int(os.environ.get("E2E40E_WEB_PORT", "8076"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run40E 脱敏冒烟"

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


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run40_e_{stamp}.db")
    ext_path = Path(f"/tmp/datasail_run40_e_{stamp}_ext.db")
    preview_cfg = ROOT / "frontend" / "d40e-preview.config.ts"
    admin_token = ""
    ds_ids: list[int] = []
    flow_ids: list[int] = []
    ui_ds_name = f"{PREFIX}-{stamp}"

    try:
        # ---------- 0b. 外部库：手机号 / 身份证 / 邮箱 / 普通列 ----------
        conn = sqlite3.connect(ext_path)
        conn.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                phone1 TEXT, phone2 TEXT, id_card TEXT, email TEXT, name TEXT
            );
            INSERT INTO users (phone1, phone2, id_card, email, name) VALUES
                ('13812341234', '13900001111', '11010119900307123X', 'alice@example.com', '张三'),
                ('13755556666', '13644443333', '310101198505051234', 'bob@corp.cn', '李四');
            """
        )
        conn.commit()
        conn.close()

        # ---------- 0c. 自管服务：全新隔离库后端 + vite preview ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run40e-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + API 前置断言 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # API：合法 mask_fields 201 回显；非法 422
        st, ds = http(
            "/api/datasources", "POST",
            {"name": f"Run40E-API-{stamp}", "db_type": "sqlite",
             "options": {"path": str(ext_path)}, "mask_fields": ["phone*", "id_card", "email"]},
            admin_token,
        )
        check("API 建数据源 mask_fields → 201", st == 201 and ds.get("id"), str(st))
        check("API mask_fields 原样回显", st == 201 and ds.get("mask_fields") == ["phone*", "id_card", "email"], str(ds.get("mask_fields"))[:60])
        if st == 201:
            ds_ids.append(ds["id"])
        for bad in (["phone", ""], ["phone", 2], "phone"):
            st_bad, _raw_bad = http(
                "/api/datasources", "POST",
                {"name": f"Run40E-Bad-{stamp}", "db_type": "sqlite", "mask_fields": bad},
                admin_token,
            )
            check(f"API 非法 mask_fields={bad!r} → 422", st_bad == 422, str(st_bad))

        # 表结构浏览返回 mask_fields
        st, tables = http(f"/api/datasources/{ds['id']}/tables", token=admin_token)
        check("表结构浏览返回 mask_fields", st == 200 and tables.get("mask_fields") == ["phone*", "id_card", "email"], str(tables.get("mask_fields"))[:60])

        # API 引擎链路：流程 → 发布 → 开放端口 → 打码值 + _masked_columns
        dsl = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "查用户", "config": {
                    "datasource_id": ds["id"],
                    "sql": "SELECT phone1, phone2, id_card, email, name FROM users ORDER BY id",
                }},
                {"id": "n2", "type": "output", "label": "输出", "config": {}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, flow = http("/api/flows", "POST", {"name": f"Run40E-Flow-{stamp}", "dsl": dsl}, admin_token)
        flow_id = flow.get("id")
        check("API 建流程 → 201", st == 201 and flow_id, str(st))
        if flow_id:
            flow_ids.append(flow_id)
        st, _v = http(f"/api/flows/{flow_id}/publish", "POST", {}, admin_token)
        check("发布 v1", st == 200, str(st))
        st, key = http("/api/apikeys", "POST", {"name": f"Run40E-Key-{stamp}", "flow_id": flow_id, "rate_limit_per_minute": 60}, admin_token)
        raw_key = key.get("key", "")
        check("创建 API Key", st == 201 and raw_key, str(st))

        st, open_resp = http(f"/api/open/{flow_id}/v1", token=raw_key)
        body = open_resp if isinstance(open_resp, dict) else {}
        result = body.get("result") or {}
        records = result.get("records") or []
        check("开放端口调用 → 200 且 2 行", st == 200 and len(records) == 2, f"st={st} rows={len(records)}")
        if records:
            r0 = records[0]
            check("手机号打码 138****1234", r0.get("phone1") == "138****1234", str(r0.get("phone1")))
            check("身份证打码 110***********123X", r0.get("id_card") == "110***********123X", str(r0.get("id_card")))
            check("邮箱打码 a***@example.com", r0.get("email") == "a***@example.com", str(r0.get("email")))
            check("glob 命中 phone2 也打码", r0.get("phone2") == "139****1111", str(r0.get("phone2")))
            check("非脱敏列原样", r0.get("name") == "张三", str(r0.get("name")))
        check("_masked_columns 透传", sorted(result.get("_masked_columns") or []) == ["email", "id_card", "phone1", "phone2"], str(result.get("_masked_columns"))[:60])
        run_id = (body.get("meta") or {}).get("run_id")

        # 导出 CSV 脱敏透传
        if run_id:
            try:
                req = urllib.request.Request(f"{API}/api/runs/{run_id}/export?format=csv", method="GET")
                req.add_header("Authorization", f"Bearer {admin_token}")
                with urllib.request.urlopen(req, timeout=30) as r:
                    csv_body = r.read().decode("utf-8-sig")
                check("导出 CSV 含打码值", "138****1234" in csv_body and "a***@example.com" in csv_body, f"run={run_id}")
                check("导出 CSV 不含原始值", "13812341234" not in csv_body and "alice@example.com" not in csv_body, f"run={run_id}")
            except Exception as exc:  # noqa: BLE001
                check(f"导出 CSV（异常 {type(exc).__name__}）", False, str(exc)[:80])

        # ---------- 2. UI：表单脱敏字段 + 新建保存 + 浏览🔒 ----------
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
            page.goto(BASE + "/#/datasources")
            page.wait_for_selector("text=新增数据源", timeout=10000)

            # 打开新增弹窗 → 表单含「脱敏字段」区（placeholder 示例）
            page.locator("button:has-text('新增数据源')").first.click()
            page.wait_for_selector("text=脱敏字段", timeout=5000)
            check("表单「脱敏字段」配置区渲染", page.locator("text=脱敏字段").count() > 0)
            ph = page.locator("input[placeholder*='phone*/id_card/email']")
            check("脱敏字段 placeholder 示例 phone*/id_card/email", ph.count() == 1, ph.first.get_attribute("placeholder") if ph.count() else "")

            # 填名称 + 脱敏字段 → 保存（输入框用 testid 容器定位：chip 添加后 placeholder 变化不影响）
            page.locator("input[placeholder='名称（必填）']").fill(ui_ds_name)
            # 类型切到 SQLite（表单默认 mysql）：点击下拉 → 选 SQLite
            page.click("[data-testid=ds-select]")
            page.wait_for_selector("text=SQLite", timeout=3000)
            page.locator("button:has-text('SQLite')").last.click()
            page.wait_for_timeout(200)
            # sqlite 数据源：填外部库路径（否则浏览表结构无表可列）
            path_input = page.locator("input[placeholder*='SQLite 文件路径']")
            if path_input.count():
                path_input.fill(str(ext_path))
            mf_input = page.locator("[data-testid=ds-mask-fields] input")
            mf_input.fill("phone*")
            mf_input.press("Enter")
            mf_input.fill("email")
            mf_input.press("Enter")
            page.locator("form button[type=submit]").click()
            page.wait_for_selector(f"text=已创建数据源「{ui_ds_name}」", timeout=5000)
            check("UI 保存成功 toast「已创建数据源…」", True)

            # 列表 API 复核：mask_fields 落库
            st, lst = http("/api/datasources", token=admin_token)
            hit = next((d for d in lst if d["name"] == ui_ds_name), None)
            check("API 复核 UI 新建数据源已落库", st == 200 and hit is not None, str(st))
            check("保存后 mask_fields 落库", bool(hit) and hit.get("mask_fields") == ["phone*", "email"], str(hit.get("mask_fields"))[:60] if hit else "")
            if hit:
                ds_ids.append(hit["id"])
                ui_ds_id = hit["id"]

                # 浏览表结构：命中列显示 🔒
                page.locator(".card", has_text=ui_ds_name).locator("button:has-text('浏览')").click()
                try:
                    page.wait_for_selector(f"[data-testid=browse-table-users]", timeout=5000)
                except Exception:
                    # 调试：输出弹窗内容与错误态
                    err = page.locator("[data-testid=browse-error]").all_inner_texts()
                    tables_now = page.locator("[data-testid=browse-tables]").all_inner_texts()
                    check("浏览弹窗表结构（调试信息）", False, f"err={err[:1]} tables={[t[:120] for t in tables_now]}")
                    raise
                # 首表自动展开（openBrowse 默认展开第一张表），列结构已可见，无需再点
                page.wait_for_timeout(400)
                lock_marks = page.locator(f"[data-testid=browse-table-users] span[title*='已脱敏']").count()
                check("浏览表结构命中列显示 🔒（phone1/phone2/email 3 处）", lock_marks >= 3, f"marks={lock_marks}")
                page.keyboard.press("Escape")
                page.wait_for_timeout(300)

            # 试运行：打开流程编辑器 → 试运行 → 结果列打码 + 列头 🔒
            if flow_id:
                page.goto(BASE + f"/#/flows/{flow_id}")
                page.wait_for_selector("text=试运行", timeout=10000)
                page.locator("button:has-text('试运行')").first.click()
                page.wait_for_selector("[data-testid=debug-panel]", timeout=15000)
                page.wait_for_timeout(600)
                panel = page.locator("[data-testid=debug-panel]")
                panel_text = panel.inner_text()
                check("试运行面板出现", "试运行结果" in panel_text)
                check("结果值打码 138****1234", "138****1234" in panel_text)
                check("结果值打码 a***@example.com", "a***@example.com" in panel_text)
                check("原始值不出现", "13812341234" not in panel_text and "alice@example.com" not in panel_text)
                lock_th = panel.locator("th span[title*='已脱敏']").count()
                check("结果列头 🔒 提示（≥2 列）", lock_th >= 2, f"locks={lock_th}")
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 3. 清理冒烟数据源 / 流程 ----------
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
        for ds_id in ds_ids:
            http(f"/api/datasources/{ds_id}", "DELETE", token=admin_token)
        check("清理冒烟数据源/流程 %d 个" % (len(ds_ids) + len(flow_ids)), True)

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        for pth in (db_path, ext_path, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
