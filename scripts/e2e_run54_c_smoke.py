#!/usr/bin/env python3
"""Run54-C E2E 冒烟：表数据预览列排序——表头 升序→降序→取消 三态循环 + ▲/▼ 指示。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5383/8133，可用环境变量 E2E54C_API_PORT / E2E54C_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run54_c_smoke.py

覆盖（对照验收清单，断言 17）：
1) API 准备：独立「业务库」夹具 sort_tbl 5 行（无主键 → rowid=插入序 3→1→5→2→4 与
   id 值序错开，三态取消可区分；含 NULL 列与无类型 note 列——42 保持 INTEGER 与文本
   同列混存，混合类型排序真实）+ big_srt 120 行（供「加载更多」分档）；
2) UI 三态循环：点 id 表头 升序（▲ + aria「当前升序」）→ 降序（▼）→ 取消
   （回 rowid 插入序 + 无指示）；
3) 类型语义：score/amount 数值按数值序（非字符串序）；city 空值（NULL）恒排最后；
   note 混合类型（INTEGER/文本/NULL）不抛错且按字符串序比；
4) 搜索+排序叠加：搜索「b」过滤 3 行后点 amount 排序仍生效（先过滤后排序）；
   清空搜索 → 排序取消回默认序；
5) 加载更多后排序保持：big_srt id 降序 → 50 行 → 加载更多 120 行全量 → 首行仍最大 + ▲ 在；
6) 切换表重置排序：切回 sort_tbl → 无指示 + 回插入序；
7) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、preview 配置）。

服务自管模式照 scripts/e2e_run53_d_smoke.py（本轮 5383/8133）。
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
API_PORT = int(os.environ.get("E2E54C_API_PORT", "5383"))
WEB_PORT = int(os.environ.get("E2E54C_WEB_PORT", "8133"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run54C预览排序冒烟"
DS_NAME_PREFIX = "Run54C库"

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


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run54c_{stamp}.db")       # 后端应用库（隔离）
    fx_path = Path(f"/tmp/datasail_run54c_fx_{stamp}.db")    # 「业务库」夹具
    preview_cfg = ROOT / "frontend" / "d54c-preview.config.ts"
    ds_id: int | None = None

    try:
        # ---------- 0b. 准备临时业务 sqlite 库：排序夹具表（插入序与 id 序错开，含 NULL/混合类型）+ 120 行大表 ----------
        for p in (db_path, fx_path):
            if p.exists():
                p.unlink()
        conn = sqlite3.connect(fx_path)
        conn.executescript(
            """
            CREATE TABLE sort_tbl (id INTEGER, name TEXT, score INTEGER, amount REAL, city TEXT, note);
            INSERT INTO sort_tbl VALUES (3,'Carol',100,880.25,'Shanghai',NULL);
            INSERT INTO sort_tbl VALUES (1,'Alice',10,1200.5,'Beijing','apple');
            INSERT INTO sort_tbl VALUES (5,'Dave',1,999.99,NULL,42);
            INSERT INTO sort_tbl VALUES (2,'Bob',2,300.0,NULL,'3');
            INSERT INTO sort_tbl VALUES (4,'alice2',20,50.0,'Guangzhou','banana');
            CREATE TABLE big_srt (id INTEGER PRIMARY KEY, label TEXT);
            """
        )
        # big_srt：120 行（label = 'row-0001'…'row-0120'）——供「加载更多」50 → 200 分档 + 排序保持验证
        conn.executemany(
            "INSERT INTO big_srt (id, label) VALUES (?, ?)",
            [(i, f"row-{i:04d}") for i in range(1, 121)],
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
        env["DATASAIL_JWT_SECRET"] = f"run54c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 管理员登录 + 建 sqlite 数据源 ----------
        admin = admin_login()
        check("管理员登录成功（O4 首登改密适配）", True)

        ds_name = f"{DS_NAME_PREFIX}-{stamp}"
        st, ds = api("/api/datasources", "POST", {"name": ds_name, "db_type": "sqlite", "options": {"path": str(fx_path)}}, admin)
        check("API 创建 sqlite 数据源（排序夹具库）", st == 201 and ds.get("id"), f"status={st}")
        ds_id = ds.get("id")

        # ---------- 2. UI：预览区列排序 三态循环 / 类型语义 / 搜索叠加 / 加载更多保持 / 切表重置 ----------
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
            page.goto(BASE + "/#/datasources", timeout=120000)
            page.wait_for_selector(f"text={ds_name}", timeout=60000)
            page.click('button:has-text("浏览")', timeout=30000)
            page.wait_for_selector("[data-testid=browse-tables]", timeout=60000)

            def cells() -> list[list[str]]:
                """读取预览表全部行的单元格文本（每行一个数组，按列序）。"""
                return page.evaluate(
                    "() => Array.from(document.querySelectorAll('[data-testid=preview-table] tbody tr'))"
                    ".map(tr => Array.from(tr.querySelectorAll('td')).map(td => td.textContent || ''))"
                )

            def names() -> list[str]:
                return [r[1] for r in cells()]

            # 打开 sort_tbl 预览（插入序：Carol(3)→Alice(1)→Dave(5)→Bob(2)→alice2(4)）
            page.click('[data-testid="preview-sort_tbl"]', timeout=30000)
            page.wait_for_selector("[data-testid=preview-table]", timeout=30000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('共 5 行')",
                timeout=30000,
            )
            check(
                "UI：打开 sort_tbl 预览 5 行 + 表头排序按钮存在",
                page.locator("[data-testid=preview-sort-id]").count() == 1 and names() == ["Carol", "Alice", "Dave", "Bob", "alice2"],
                f"names={names()}",
            )
            # 三态循环：id 升序（▲ + aria 当前升序）→ 降序（▼）→ 取消（回插入序 + 无指示）
            page.click("[data-testid=preview-sort-id]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按id升序"]', timeout=30000)
            id_btn_label = page.locator("[data-testid=preview-sort-id]").get_attribute("aria-label")
            check(
                "UI：点 id 表头 → 升序（首行 Alice）+ ▲ 指示 + aria 当前升序",
                [r[0] for r in cells()] == ["1", "2", "3", "4", "5"] and id_btn_label == "按id排序，当前升序",
                f"ids={[r[0] for r in cells()]} aria={id_btn_label!r}",
            )

            page.click("[data-testid=preview-sort-id]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按id降序"]', timeout=30000)
            check(
                "UI：再点 id 表头 → 降序（首行 Dave）+ ▼ 指示",
                [r[0] for r in cells()] == ["5", "4", "3", "2", "1"],
                f"ids={[r[0] for r in cells()]}",
            )

            page.click("[data-testid=preview-sort-id]", timeout=30000)
            ind_gone = wait_for_count(page, '[aria-label^="排序指示："]', 0)
            check(
                "UI：三击 id 表头 → 取消排序（回插入序 Carol 首行 + 无 ▲/▼）",
                ind_gone and names() == ["Carol", "Alice", "Dave", "Bob", "alice2"],
                f"names={names()} ind={page.locator('[aria-label^=排序指示]').count()}",
            )

            # 数值序：score 升序 1,2,10,20,100（非字符串序 1,10,100,2,20）
            page.click("[data-testid=preview-sort-score]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按score升序"]', timeout=30000)
            check(
                "UI：score 升序 → 数值序（Dave/Bob/Alice/alice2/Carol）非字符串序",
                names() == ["Dave", "Bob", "Alice", "alice2", "Carol"],
                f"names={names()}",
            )

            # 数值序：amount 升序 50→300→880.25→999.99→1200.5
            page.click("[data-testid=preview-sort-amount]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按amount升序"]', timeout=30000)
            check(
                "UI：amount 升序 → 数值序（alice2/Bob/Carol/Dave/Alice）",
                names() == ["alice2", "Bob", "Carol", "Dave", "Alice"],
                f"names={names()}",
            )

            # 空值恒排最后：city 升序 Beijing<Guangzhou<Shanghai，两行 NULL 恒末（稳定：源序 rowid Dave→Bob）
            page.click("[data-testid=preview-sort-city]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按city升序"]', timeout=30000)
            check(
                "UI：city 升序 → 空值（NULL）恒排最后",
                names() == ["Alice", "alice2", "Carol", "Dave", "Bob"],
                f"names={names()}",
            )

            # 混合类型不抛错：note 升序 '3'(Bob) < 42(Dave, 转 '42') < 'apple'(Alice) < 'banana'(alice2)，NULL(Carol) 末
            page.click("[data-testid=preview-sort-note]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按note升序"]', timeout=30000)
            check(
                "UI：note 混合类型（数字/文本/NULL）升序不抛错且按字符串序比",
                names() == ["Bob", "Dave", "Alice", "alice2", "Carol"],
                f"names={names()}",
            )

            # 搜索+排序叠加：搜索「b」→ 过滤 3 行（Alice 北京 / Bob / alice2 香蕉）→ amount 升序 → alice2(50) 前
            page.fill("[data-testid=preview-search-input]", "b")
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('匹配 3 行')",
                timeout=30000,
            )
            page.click("[data-testid=preview-sort-amount]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按amount升序"]', timeout=30000)
            check(
                "UI：搜索「b」过滤 3 行后 amount 升序仍生效（先过滤后排序）",
                names() == ["alice2", "Bob", "Alice"] and len(cells()) == 3,
                f"names={names()}",
            )

            # 清空搜索 → 排序取消回默认序（搜索词变化重置）
            page.click("[data-testid=preview-search-clear]", timeout=30000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('共 5 行')",
                timeout=30000,
            )
            check(
                "UI：清空搜索 → 排序取消回默认序（插入序 Carol 首行 + 无指示）",
                names() == ["Carol", "Alice", "Dave", "Bob", "alice2"] and page.locator('[aria-label^="排序指示："]').count() == 0,
                f"names={names()}",
            )

            # 加载更多后排序保持：big_srt 50 行 → id 降序 → 加载更多 120 行全量 → 首行仍最大 + ▲ 在
            page.click('[data-testid="preview-big_srt"]', timeout=30000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('前 50 行')",
                timeout=30000,
            )
            page.click("[data-testid=preview-sort-id]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按id升序"]', timeout=30000)
            page.click("[data-testid=preview-sort-id]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按id降序"]', timeout=30000)
            first50 = [r[0] for r in cells()]
            check(
                "UI：big_srt 起步 50 行 + id 降序（首行 50）",
                len(first50) == 50 and first50[0] == "50" and first50[-1] == "1",
                f"first={first50[0]} last={first50[-1]} rows={len(first50)}",
            )
            page.click("[data-testid=preview-load-more]", timeout=30000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('前 120 行')",
                timeout=30000,
            )
            all120 = [r[0] for r in cells()]
            check(
                "UI：加载更多 → 120 行全量 + 排序保持（首行 120 最大 + ▲ 在）",
                len(all120) == 120
                and all120[0] == "120"
                and all120[-1] == "1"
                and page.locator('[aria-label="排序指示：按id降序"]').count() == 1,
                f"first={all120[0]} rows={len(all120)}",
            )

            # 切换表 → 排序重置：切回 sort_tbl（无指示 + 回插入序）
            page.click('[data-testid="preview-sort_tbl"]', timeout=30000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('共 5 行')",
                timeout=30000,
            )
            check(
                "UI：切换表 → 排序重置（无指示 + 回插入序 Carol 首行）",
                names() == ["Carol", "Alice", "Dave", "Bob", "alice2"] and page.locator('[aria-label^="排序指示："]').count() == 0,
                f"names={names()}",
            )

            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            if page_errors or js_errors:
                print(f"  [dbg] UI 期间 js={js_errors[:4]} page={page_errors[:4]}", flush=True)
            browser.close()

        # ---------- 3. 清理冒烟数据 + 结束零残留复核 ----------
        if ds_id:
            api(f"/api/datasources/{ds_id}", "DELETE", token=admin)
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        for p in (db_path, fx_path):
            for suffix in ("", "-wal", "-shm"):
                try:
                    p.with_name(p.name + suffix).unlink()
                except FileNotFoundError:
                    pass
        time.sleep(0.5)
        residue = [port for port in PORTS if subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True).stdout.strip()]
        db_left = any(
            p.with_name(p.name + s).exists()
            for p in (db_path, fx_path)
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
        for p in (db_path, fx_path):
            for suffix in ("", "-wal", "-shm"):
                try:
                    p.with_name(p.name + suffix).unlink()
                except FileNotFoundError:
                    pass


if __name__ == "__main__":
    main()
