#!/usr/bin/env python3
"""Run58-A E2E 冒烟：数据源定义导出/导入 JSON——迁移完整性（密码密文不随包）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5389/8139，可用环境变量 E2E58A_API_PORT / E2E58A_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777——5387/8137
为同轮并行冒烟保留）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run58_a_smoke.py

覆盖（对照验收清单，断言 24）：
1) API 鉴权/容错：401 无 token（export/import）、422 缺 datasources / 非数组；
2) API 导出：admin 3 条（mysql 带密码+ssl 选项+标签+脱敏字段 / sqlite 带 options.path /
   bob 1 条）→ 包带 format/exported_at/exported_by、连接参数全量、
   password_configured=true 且 raw 无 password 键（断言 `"password"` 字面量）；
   权限隔离：bob 导出仅自己的 1 条；
3) API 导入重建：删光 admin 数据源 → 导入恢复 3 条同配置、owner 归导入者、
   库内 password_encrypted 为空 + 「密码未随包迁移」警告；同名再导入 →
   「（导入）」后缀；非法条目 skipped+reason 不整体 500；
4) API 审计：export detail.count=3、import detail.imported=3，detail 无 password；
5) UI 闭环：数据源页「导出」→ 下载 datasources.json（读盘断言含 format 与
   datasources、无 password 键、7 条）→ toast；「导入」选该文件 → 确认弹窗
   「将新建 7 条」→ 确认 → toast「已导入 7 条数据源（跳过 0 条非法条目）」→
   列表出现「订单库（导入2）」；
6) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、
   preview 配置）。

服务自管模式照 scripts/e2e_run57_a_smoke.py。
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
API_PORT = int(os.environ.get("E2E58A_API_PORT", "5389"))
WEB_PORT = int(os.environ.get("E2E58A_WEB_PORT", "8139"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run58A数据源导出导入冒烟"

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
    db_path = Path(f"/tmp/datasail_run58a_{stamp}.db")   # 后端应用库（隔离）
    data_file = Path(f"/tmp/datasail_run58a_{stamp}_data.sqlite")  # 数据源文件（sqlite）——导出包只带路径字符串，不测试连接
    preview_cfg = ROOT / "frontend" / "d58a-preview.config.ts"
    dl_tmp: Path | None = None

    try:
        for f in (db_path, data_file):
            if f.exists():
                f.unlink()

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
        env["DATASAIL_JWT_SECRET"] = f"run58a-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 鉴权/容错：401 + 422 ----------
        st, _ = api("/api/datasources/export")
        check("API：导出无 token → 401", st == 401, f"status={st}")
        st, _ = api("/api/datasources/import", "POST", {"datasources": []})
        check("API：导入无 token → 401", st == 401, f"status={st}")
        admin = admin_login()
        st, body = api("/api/datasources/import", "POST", {"foo": 1}, admin)
        check("API：导入缺 datasources 数组 → 422", st == 422 and "datasources" in str(body.get("detail", "")), f"status={st}")
        st, _ = api("/api/datasources/import", "POST", {"datasources": "not-list"}, admin)
        check("API：datasources 非数组 → 422", st == 422, f"status={st}")

        # ---------- 2. 准备：admin 2 条（mysql 全参数 / sqlite）+ bob 1 条 ----------
        st, ds1 = api("/api/datasources", "POST", {
            "name": "订单库", "db_type": "mysql", "host": "db.internal", "port": 3306,
            "database": "sales", "username": "reader", "password": "secret-123",
            "options": {"connect_timeout": 30, "ssl_mode": "require"},
            "tags": ["prod", "订单域"], "mask_fields": ["phone*", "id_card"],
        }, admin)
        assert st == 201, (st, ds1)
        st, ds2 = api("/api/datasources", "POST", {
            "name": "报表库", "db_type": "sqlite", "options": {"path": str(data_file)}, "tags": ["bi"],
        }, admin)
        assert st == 201, (st, ds2)
        st, _ = api("/api/users", "POST", {"username": "bob58", "password": "pass123456"}, admin)
        assert st == 201, st
        st, login = api("/api/auth/login", "POST", {"username": "bob58", "password": "pass123456"})
        assert st == 200 and login.get("access_token"), login
        bob = login["access_token"]
        st, ds3 = api("/api/datasources", "POST", {
            "name": "我的库", "db_type": "mysql", "host": "bobhost", "password": "bob-pw",
        }, bob)
        assert st == 201, (st, ds3)
        check("API：准备 3 条数据源（admin 2 + bob 1）", True, f"ids={ds1['id']}/{ds2['id']}/{ds3['id']}")

        # ---------- 3. 导出：形状 / 连接参数全量 / 密码不随包 ----------
        st, pkg = api("/api/datasources/export", token=admin)
        assert st == 200, (st, pkg)
        raw_pkg = json.dumps(pkg, ensure_ascii=False)
        check(
            "API：导出包格式标记（format/format_version/exported_at/exported_by）",
            pkg.get("format") == "datasail-datasources" and pkg.get("format_version") == 1
            and pkg.get("exported_by") == "admin" and "exported_at" in pkg,
        )
        dss = pkg.get("datasources", [])
        by_name = {d["name"]: d for d in dss}
        order = by_name.get("订单库", {})
        check(
            "API：订单库连接参数全量（host/port/database/username/options/tags/mask_fields）",
            order.get("db_type") == "mysql" and order.get("host") == "db.internal"
            and order.get("port") == 3306 and order.get("database") == "sales"
            and order.get("username") == "reader"
            and order.get("options") == {"connect_timeout": 30, "ssl_mode": "require"}
            and order.get("tags") == ["prod", "订单域"] and order.get("mask_fields") == ["phone*", "id_card"],
            f"keys={sorted(order.keys())}",
        )
        check(
            "API：password_configured 标记 + 导出包无 password 键（密文不随包）",
            order.get("password_configured") is True and '"password"' not in raw_pkg and "secret-123" not in raw_pkg,
        )

        # ---------- 4. 权限隔离：bob 导出仅自己的 ----------
        st, bob_pkg = api("/api/datasources/export", token=bob)
        check(
            "API：权限隔离 bob 导出仅自己的 1 条",
            st == 200 and [d["name"] for d in bob_pkg.get("datasources", [])] == ["我的库"],
        )

        # ---------- 5. 删库 → 导入恢复（同配置 / owner 归导入者 / 密码空 + 警告） ----------
        st, all_ds = api("/api/datasources", token=admin)
        assert st == 200, st
        for ds in all_ds:
            st, _ = api(f"/api/datasources/{ds['id']}", "DELETE", token=admin)
            assert st == 204, (st, ds)
        st, empty = api("/api/datasources", token=admin)
        assert st == 200 and empty == [], (st, empty)

        st, imp = api("/api/datasources/import", "POST", pkg, admin)
        assert st == 200, (st, imp)
        check(
            "API：删库后导入恢复 3 条 + 密码未随包警告（仅带密码的 2 条：订单库/我的库）",
            imp.get("imported") == 3 and len(imp.get("warnings", [])) == 2
            and {w["name"] for w in imp["warnings"]} == {"订单库", "我的库"}
            and all("密码未随包迁移" in w["reason"] for w in imp["warnings"]),
            f"resp={imp}",
        )
        st, restored = api("/api/datasources", token=admin)
        restored_by_name = {d["name"]: d for d in restored}
        rd = restored_by_name.get("订单库", {})
        conn = sqlite3.connect(str(db_path))
        try:
            rows = conn.execute("SELECT name, password_encrypted, owner_id FROM datasources").fetchall()
            pw_empty = all(r[1] == "" for r in rows)
            owner_admin = all(r[2] == 1 for r in rows)
        finally:
            conn.close()
        check(
            "API：恢复同配置 + 库内密码全空 + owner 归导入者",
            len(restored) == 3 and rd.get("host") == "db.internal" and rd.get("options", {}).get("ssl_mode") == "require"
            and pw_empty and owner_admin,
            f"n={len(restored)}",
        )

        # ---------- 6. 名称冲突后缀（与流程导入同语义） ----------
        st, imp2 = api("/api/datasources/import", "POST", pkg, admin)
        assert st == 200, (st, imp2)
        assert imp2.get("imported") == 3, imp2
        st, after = api("/api/datasources", token=admin)
        names_after = {d["name"] for d in after}
        check(
            "API：同名再导入 → 「（导入）」后缀",
            {"订单库（导入）", "报表库（导入）", "我的库（导入）"} <= names_after,
            f"names={sorted(names_after)}",
        )

        # ---------- 7. 容错：非法条目 skipped+reason 不整体 500 ----------
        st, imp3 = api("/api/datasources/import", "POST", {
            "datasources": [
                {"name": "合法新增", "db_type": "mysql", "host": "h9"},
                {"name": "坏类型", "db_type": "oracle"},
                {"name": "", "db_type": "mysql"},
            ]
        }, admin)
        check(
            "API：非法条目 skipped+reason、合法条目照常导入",
            st == 200 and imp3.get("imported") == 1 and len(imp3.get("skipped", [])) == 2
            and all(s.get("reason") for s in imp3["skipped"]),
            f"resp={imp3}",
        )

        # ---------- 8. 审计：export/import detail 计数且无 password ----------
        st, audits = api("/api/admin/audit-logs?page_size=100", token=admin)
        assert st == 200, st
        items = audits.get("items", [])
        # 「删库前」的那次导出：count=3；删库后首批导入：imported=3（步骤 3/5）
        exp3 = next((i for i in items
                     if i.get("action") == "export" and i.get("resource_type") == "datasource"
                     and i.get("detail", {}).get("count") == 3), None)
        imp3r = next((i for i in items
                      if i.get("action") == "import" and i.get("resource_type") == "datasource"
                      and i.get("detail", {}).get("imported") == 3), None)
        exp3_d = json.dumps(exp3.get("detail", {}), ensure_ascii=False) if exp3 else ""
        imp3_d = json.dumps(imp3r.get("detail", {}), ensure_ascii=False) if imp3r else ""
        check(
            "API：审计计数精确核对（export count=3 → import imported=3，detail 无 password）",
            exp3 is not None and imp3r is not None
            and exp3["detail"]["count"] == 3 and imp3r["detail"]["imported"] == 3
            and "password" not in exp3_d and "password" not in imp3_d,
        )

        # ---------- 9. UI 闭环：导出下载 + 导入确认弹窗 + toast 汇总 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950}, accept_downloads=True)
            page = ctx.new_page()
            page.set_default_timeout(60000)
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.add_init_script(f"localStorage.setItem('datasail_token', {json.dumps(admin)})")
            page.goto(BASE + "/#/datasources", timeout=120000)
            ok_btn = wait_for(page, "[data-testid=ds-export]", timeout=20)
            check("UI：数据源页工具栏出现「导出」按钮", ok_btn)
            with page.expect_download(timeout=30000) as dl_info:
                page.click("[data-testid=ds-export]", timeout=30000)
            dl = dl_info.value
            dl_tmp = Path(dl.path())
            pkg_bytes = dl_tmp.read_bytes()
            dl_json = json.loads(pkg_bytes)
            dl_raw = pkg_bytes.decode("utf-8")
            check(
                "UI：导出下载 datasources.json（读盘断言：format + 7 条 + 无 password 键）",
                dl.suggested_filename == "datasources.json"
                and dl_json.get("format") == "datasail-datasources"
                and len(dl_json.get("datasources", [])) == 7
                and '"password"' not in dl_raw,
                f"name={dl.suggested_filename} n={len(dl_json.get('datasources', []))}",
            )
            check("UI：导出 toast「已导出 datasources.json」", wait_for(page, "[role=status]:has-text('已导出 datasources.json')", timeout=10))
            # 导入：选同一份文件（7 条）→ 确认弹窗「将新建 7 条」→ 确认 → toast 汇总 + 列表出现「导入2」
            page.set_input_files("[data-testid=ds-import-input]", str(dl_tmp))
            dlg_ok = wait_for(page, "[role=dialog][aria-label^=导入数据源定义]", timeout=15)
            dlg_txt = page.locator("[role=dialog][aria-label^=导入数据源定义]").inner_text()
            check(
                "UI：导入确认弹窗「将新建 7 条」+ 密码说明",
                dlg_ok and "将新建 7 条" in dlg_txt and "密码不随包迁移" in dlg_txt,
            )
            page.click("[role=dialog][aria-label^=导入数据源定义] button:has-text('导入')", timeout=30000)
            toast_ok = wait_for(page, "[role=status]:has-text('已导入 7 条数据源（跳过 0 条非法条目）')", timeout=20)
            check("UI：导入 toast「已导入 7 条数据源（跳过 0 条非法条目）」", toast_ok)
            list_ok = wait_for(page, "text=订单库（导入2）", timeout=15)
            check("UI：列表刷新出现「订单库（导入2）」", list_ok)

            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            if page_errors or js_errors:
                print(f"  [dbg] UI 期间 js={js_errors[:4]} page={page_errors[:4]}", flush=True)
            browser.close()

        # ---------- 10. 清理 + 结束零残留复核 ----------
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

        # ---------- 11. 汇总 ----------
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