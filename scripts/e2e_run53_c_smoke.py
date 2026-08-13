#!/usr/bin/env python3
"""Run53-C E2E 冒烟：SQL 节点数据源下拉搜索（PropertyPanel 数据源 Field 搜索框）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5383/8133，可用环境变量 E2E53C_API_PORT / E2E53C_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \
    scripts/e2e_run53_c_smoke.py

覆盖（对照验收清单，断言 16）：
1) API 准备：4 个数据源（3 个 sqlite 不同名 + 1 个 mysql 空连接，供 db_type
   搜索；tags 覆盖标签匹配）→ 建 sql_source 流程（预设数据源 ds1）；
2) UI：SQL 节点「数据源」Field 搜索框（sql-ds-search）：
   - 全量下拉 4 项 + 标签格式 `#id 名称（类型 · 标签）` 完整渲染；
   - 搜索「订单」→ 仅销售订单库命中（大小写不敏感由 Run51-A 同款逻辑覆盖，
     此处断言命中唯一性）；「批处理」→ 仅日志审计库（tags 命中）；
     「mysql」→ 仅外部数仓连接（db_type 命中）；
   - 选中后联动清空搜索词（选用户画像库 → 输入框复原全量）；
   - 选中项被过滤隐藏不清当前值（API 复核 datasource_id 不变，× 清空后
     触发钮仍显示原选中项）；
   - Esc 清空复原全量；无命中空态「无匹配数据源」+ 清空搜索按钮复原；
3) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含
   wal/shm、preview 配置）。

服务自管模式照 scripts/e2e_run51_a_smoke.py（5381/8131；本轮 5383/8133）。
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
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E53C_API_PORT", "5383"))
WEB_PORT = int(os.environ.get("E2E53C_WEB_PORT", "8133"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run53C数据源下拉搜索冒烟"
DS_NAME_PREFIX = "Run53C库"
FLOW_NAME_PREFIX = "Run53C搜索"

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


def wait_for_count(page, sel: str, n: int, timeout: float = 15.0) -> bool:
    """轮询等待选择器命中数达到 n（React 状态更新后 DOM 重渲染）。timeout 单位：秒。"""
    deadline = time.time() + timeout
    last = -1
    while time.time() < deadline:
        try:
            c = page.locator(sel).count()
            if c == n:
                return True
            if c != last:
                last = c
                print(f"  [dbg] wait {sel} count={c} (want {n})", flush=True)
        except Exception:
            pass
        time.sleep(0.2)
    print(f"  [dbg] wait {sel} TIMEOUT (want {n}, last={last})", flush=True)
    return False


def wait_api_ds(flow_id: int, expected: int, token: str, timeout: float = 20.0) -> int | None:
    """轮询流程 DSL，等 datasource_id 落库为 expected（F3 自动保存 9s 防抖）。返回最新值。"""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        st, dsl = api(f"/api/flows/{flow_id}/dsl", token=token)
        v = dsl.get("nodes", [{}])[0].get("config", {}).get("datasource_id") if st == 200 else None
        if v == expected:
            return v
        if v != last:
            last = v
            print(f"  [dbg] wait datasource_id={v} (want {expected})", flush=True)
        time.sleep(0.5)
    return last


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run53c_{stamp}.db")       # 后端应用库（隔离）
    fx_paths = [Path(f"/tmp/datasail_run53c_fx{i}_{stamp}.db") for i in (1, 2, 3)]  # 业务库夹具（3 个 sqlite 数据源各一）
    preview_cfg = ROOT / "frontend" / "d53c-preview.config.ts"
    ds_ids: list[int] = []
    flow_id: int | None = None

    try:
        # ---------- 0b. 准备临时业务 sqlite 库：每个数据源独立小库（各 1-2 张表） ----------
        for p in [db_path, *fx_paths]:
            if p.exists():
                p.unlink()
        for i, p in enumerate(fx_paths, start=1):
            conn = sqlite3.connect(p)
            conn.executescript(
                f"""
                CREATE TABLE t_{i}_orders (id INTEGER PRIMARY KEY AUTOINCREMENT, amount REAL);
                CREATE TABLE t_{i}_meta (k TEXT PRIMARY KEY, v TEXT);
                """
            )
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
        env["DATASAIL_JWT_SECRET"] = f"run53c-{stamp}-secret-0123456789abcdef"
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
        # 早期诊断：6 秒后先看一眼后端是否存活（避免 _wait_ready 空转 120 次）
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

        # ---------- 1. 管理员登录 + 建 4 个数据源（3 sqlite 不同名 + 1 mysql 空连接）+ 建 sql_source 流程 ----------
        admin = admin_login()
        check("管理员登录成功（O4 首登改密适配）", True)

        ds_specs = [
            # (name, db_type, options, tags) —— 名称/标签/类型三路搜索各覆盖一路
            ("销售订单库", "sqlite", {"path": str(fx_paths[0])}, ["订单域"]),
            ("用户画像库", "sqlite", {"path": str(fx_paths[1])}, ["用户域"]),
            ("日志审计库", "sqlite", {"path": str(fx_paths[2])}, ["批处理"]),
            ("外部数仓连接", "mysql", {}, []),
        ]
        for name, db_type, options, tags in ds_specs:
            st, ds = api("/api/datasources", "POST", {"name": name, "db_type": db_type, "options": options, "tags": tags}, admin)
            assert st == 201 and ds.get("id"), f"建数据源 {name} 失败 status={st} {ds}"
            ds_ids.append(ds["id"])
        check(
            "API 创建 4 数据源（3 sqlite 不同名 + 1 mysql，tags 齐备）",
            len(ds_ids) == 4 and len(set(ds_ids)) == 4,
            f"ids={ds_ids}",
        )

        st, fl = api(
            "/api/flows", "POST",
            {"name": f"{FLOW_NAME_PREFIX}-{stamp}", "description": "", "dsl": {
                "nodes": [{"id": "n1", "type": "sql_source", "label": "查", "position": {"x": 120, "y": 120},
                           "config": {"datasource_id": ds_ids[0], "sql": "SELECT 1 AS x", "params": {}}}],
                "edges": [],
            }},
            admin,
        )
        check("API 建 sql_source 流程（预设数据源 ds1）", st == 201 and fl.get("id"), f"status={st}")
        flow_id = fl.get("id")

        # ---------- 2. UI：SQL 节点数据源下拉搜索过滤（PropertyPanel 数据源 Field） ----------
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
            page.wait_for_selector('[data-node-type="sql_source"].ds-node-card', timeout=60000)
            page.locator('[data-node-type="sql_source"].ds-node-card').first.click()
            page.wait_for_selector("[data-testid=sql-editor]", timeout=60000)
            # 数据源搜索框随面板渲染（4 个数据源 → 搜索框存在）
            page.wait_for_selector("[data-testid=sql-ds-search]", timeout=30000)

            ds_sel = page.locator("[data-testid=ds-select]:not([disabled])")  # 排除工具栏「参数预设」禁用 Select
            ds_container = ds_sel.locator("..")  # Select 的 relative 容器：触发钮 + 下拉面板按钮

            def open_dropdown():
                ds_sel.click()
                page.wait_for_timeout(250)  # ds-pop 入场动画 150-200ms

            # 2.1 全量：4 数据源 + 「未选择」空项 = 5 个选项按钮（容器内 = 1 触发钮 + 5）
            open_dropdown()
            full_txt = ds_container.inner_text()
            ok_full = (
                wait_for_count(page, "[data-testid=ds-select]:not([disabled]) >> .. >> button", 6)
                and f"#1 {ds_specs[0][0]}（sqlite · 订单域）" in full_txt
                and f"#4 {ds_specs[3][0]}（mysql）" in full_txt
            )
            check(
                "UI：全量下拉 5 选项（4 数据源 + 空项），标签含类型与标签",
                ok_full,
                f"txt={full_txt[:120]!r}",
            )
            ds_sel.click()  # 关闭下拉
            page.wait_for_timeout(200)

            # 2.2 搜索「订单」→ 仅销售订单库命中
            page.fill("[data-testid=sql-ds-search]", "订单")
            open_dropdown()
            hit_txt = ds_container.inner_text()
            ok_hit = (
                wait_for_count(page, "[data-testid=ds-select]:not([disabled]) >> .. >> button", 3)  # 触发钮 + 空项 + 命中 1
                and "销售订单库" in hit_txt
                and "用户画像库" not in hit_txt
                and "日志审计库" not in hit_txt
                and "外部数仓连接" not in hit_txt
            )
            check("UI：搜索「订单」→ 仅销售订单库命中，其余 3 源隐藏", ok_hit, f"txt={hit_txt[:120]!r}")
            ds_sel.click()
            page.wait_for_timeout(200)

            # 2.3 搜索「批处理」（tags 命中）→ 仅日志审计库
            page.fill("[data-testid=sql-ds-search]", "批处理")
            open_dropdown()
            tag_txt = ds_container.inner_text()
            ok_tag = (
                wait_for_count(page, "[data-testid=ds-select]:not([disabled]) >> .. >> button", 3)
                and "日志审计库" in tag_txt
                and "销售订单库" not in tag_txt
            )
            check("UI：搜索「批处理」（标签命中）→ 仅日志审计库", ok_tag, f"txt={tag_txt[:100]!r}")
            ds_sel.click()
            page.wait_for_timeout(200)

            # 2.4 搜索「mysql」（db_type 命中）→ 仅外部数仓连接
            page.fill("[data-testid=sql-ds-search]", "mysql")
            open_dropdown()
            type_txt = ds_container.inner_text()
            ok_type = (
                wait_for_count(page, "[data-testid=ds-select]:not([disabled]) >> .. >> button", 3)
                and "外部数仓连接" in type_txt
                and "销售订单库" not in type_txt
                and "用户画像库" not in type_txt
            )
            check("UI：搜索「mysql」（类型命中）→ 仅外部数仓连接", ok_type, f"txt={type_txt[:100]!r}")
            ds_sel.click()
            page.wait_for_timeout(200)

            # 2.5 搜索「用户」→ 选中用户画像库：联动清空搜索词 + 触发钮更新
            page.fill("[data-testid=sql-ds-search]", "用户")
            open_dropdown()
            ds_container.locator("button").filter(has_text="用户画像库").last.click()
            page.wait_for_timeout(300)
            ok_link = (
                page.locator("[data-testid=sql-ds-search]").input_value() == ""
                and "用户画像库" in ds_sel.inner_text()
            )
            check("UI：选中用户画像库 → 搜索词联动清空 + 触发钮显示新选源", ok_link)
            cfg_ds = wait_api_ds(flow_id, ds_ids[1], admin)
            check("UI：切换数据源已持久化（API datasource_id == ds2）", cfg_ds == ds_ids[1], f"cfg={cfg_ds}")

            # 2.6 选中项被过滤隐藏：搜索「订单」隐藏当前选中的用户画像库 → 值不清空
            page.fill("[data-testid=sql-ds-search]", "订单")
            open_dropdown()
            hide_txt = ds_container.inner_text()
            ok_hidden = (
                wait_for_count(page, "[data-testid=ds-select]:not([disabled]) >> .. >> button", 3)
                and "用户画像库" not in hide_txt  # 候选列表被过滤
            )
            cfg_ds3 = wait_api_ds(flow_id, ds_ids[1], admin)
            check(
                "UI：选中项被过滤隐藏 → 候选列表过滤但当前值不清空（API 仍 == ds2）",
                ok_hidden and cfg_ds3 == ds_ids[1],
                f"cfg={cfg_ds3}",
            )
            ds_sel.click()
            page.wait_for_timeout(200)
            # × 清空搜索 → 下拉全量 5 选项 + 触发钮仍显示用户画像库（选中未丢）
            page.click("[data-testid=sql-ds-search-clear]")
            open_dropdown()
            rest_txt = ds_container.inner_text()
            ok_rest = (
                wait_for_count(page, "[data-testid=ds-select]:not([disabled]) >> .. >> button", 6)
                and "用户画像库" in rest_txt
                and "销售订单库" in rest_txt
            )
            check(
                "UI：× 清空搜索 → 全量 5 选项复原且当前选中未丢",
                ok_rest and "用户画像库" in ds_sel.inner_text(),
                f"txt={rest_txt[:100]!r}",
            )
            ds_sel.click()
            page.wait_for_timeout(200)

            # 2.7 Esc 清空复原
            page.fill("[data-testid=sql-ds-search]", "审计")
            page.keyboard.press("Escape")
            ok_esc = page.locator("[data-testid=sql-ds-search]").input_value() == ""
            open_dropdown()
            esc_txt = ds_container.inner_text()
            ok_esc2 = (
                wait_for_count(page, "[data-testid=ds-select]:not([disabled]) >> .. >> button", 6)
                and "日志审计库" in esc_txt
            )
            check("UI：Esc 清空搜索词 → 全量 5 选项复原", ok_esc and ok_esc2)
            ds_sel.click()
            page.wait_for_timeout(200)

            # 2.8 无命中空态：「无匹配数据源」+ 清空搜索按钮复原
            page.fill("[data-testid=sql-ds-search]", "不存在的库xyz")
            ok_empty = wait_for_count(page, "[data-testid=sql-ds-search-empty]", 1)
            empty_txt = page.locator("[data-testid=sql-ds-search-empty]").inner_text()
            ok_empty2 = wait_for_count(page, "[data-testid=ds-select]:not([disabled])", 0)  # 空态替换 Select
            page.click("[data-testid=sql-ds-search-empty] button")  # 清空搜索
            ok_empty3 = (
                wait_for_count(page, "[data-testid=sql-ds-search]", 1)
                and page.locator("[data-testid=sql-ds-search]").input_value() == ""
            )
            open_dropdown()
            ok_empty4 = wait_for_count(page, "[data-testid=ds-select]:not([disabled]) >> .. >> button", 6)
            check(
                "UI：无命中空态「无匹配数据源」+ 清空搜索按钮复原全量",
                ok_empty and "无匹配数据源" in empty_txt and ok_empty2 and ok_empty3 and ok_empty4,
                f"empty={empty_txt[:80]!r}",
            )
            ds_sel.click()
            page.wait_for_timeout(200)

            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            if page_errors or js_errors:
                print(f"  [dbg] UI 期间 js={js_errors[:4]} page={page_errors[:4]}", flush=True)
            browser.close()

        # ---------- 3. 清理冒烟数据（流程 + 数据源） + 结束零残留复核 ----------
        if flow_id:
            api(f"/api/flows/{flow_id}", "DELETE", token=admin)
            api(f"/api/flows/{flow_id}/permanent", "DELETE", token=admin)
        for d_id in ds_ids:
            api(f"/api/datasources/{d_id}", "DELETE", token=admin)
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        for p in [db_path, *fx_paths]:
            for suffix in ("", "-wal", "-shm"):
                try:
                    p.with_name(p.name + suffix).unlink()
                except FileNotFoundError:
                    pass
        time.sleep(0.5)
        residue = [port for port in PORTS if subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True).stdout.strip()]
        db_left = any(
            p.with_name(p.name + s).exists()
            for p in [db_path, *fx_paths]
            for s in ("", "-wal", "-shm")
        )
        cfg_left = preview_cfg.exists()
        check("结束零残留（无监听 / 临时库含 wal/shm / preview 配置）", not residue and not db_left and not cfg_left)

        # ---------- 4. 汇总 ----------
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
        for p in [db_path, *fx_paths]:
            for suffix in ("", "-wal", "-shm"):
                try:
                    p.with_name(p.name + suffix).unlink()
                except FileNotFoundError:
                    pass


if __name__ == "__main__":
    main()
