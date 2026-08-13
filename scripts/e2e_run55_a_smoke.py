#!/usr/bin/env python3
"""Run55-A E2E 冒烟：表数据预览——单元格/整行右键复制 + 导出当前预览 CSV（查数体验闭环）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5381/8131，可用环境变量 E2E55A_API_PORT / E2E55A_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）、下载文件。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run55_a_smoke.py

覆盖（对照验收清单，断言 16）：
1) API 准备：独立「业务库」夹具 csv_tbl 5 行（中文名/城市 + 含逗号单元格 'a,b' +
   含引号单元格 'x"y' + NULL 城市 + 数值列——CSV 转义与空值导出全验证）+
   empty_tbl 空表（导出按钮禁用）；
2) UI 单元格右键菜单：td 上右键弹出自绘菜单（复制单元格/复制整行两项）；复制单元格
   → 剪贴板=单元格值 + toast；复制整行 → 剪贴板=TSV（列序与表格一致，末尾 \\n）；
   空白区（预览标题/工具条）右键不弹；
3) 导出 CSV：文件名 preview_csv_tbl.csv + UTF-8 BOM + 表头=当前列 + 内容与预览一致
   （中文不乱码、逗号/引号正确转义、NULL 导出空串）；
4) 所见即所导：搜索「州」过滤 2 行后导出行数=2；amount 升序后导出顺序与表格一致；
   搜索+排序叠加导出（先过滤后排序）；空表按钮禁用；
5) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、
   preview 配置、下载目录）。

服务自管模式照 scripts/e2e_run54_c_smoke.py（端口 5381/8131）。
"""
from __future__ import annotations

import csv
import io
import json
import os
import select
import shutil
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
API_PORT = int(os.environ.get("E2E55A_API_PORT", "5381"))
WEB_PORT = int(os.environ.get("E2E55A_WEB_PORT", "8131"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run55A预览复制导出冒烟"
DS_NAME_PREFIX = "Run55A库"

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


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run55a_{stamp}.db")        # 后端应用库（隔离）
    fx_path = Path(f"/tmp/datasail_run55a_fx_{stamp}.db")     # 「业务库」夹具
    dl_dir = Path(f"/tmp/datasail_run55a_dl_{stamp}")         # 导出下载目录
    preview_cfg = ROOT / "frontend" / "d55a-preview.config.ts"
    ds_id: int | None = None

    try:
        # ---------- 0b. 准备临时业务 sqlite 库：预览复制/导出夹具 ----------
        for p in (db_path, fx_path):
            if p.exists():
                p.unlink()
        conn = sqlite3.connect(fx_path)
        conn.executescript(
            """
            CREATE TABLE csv_tbl (id INTEGER, name TEXT, city TEXT, amount REAL, note TEXT);
            INSERT INTO csv_tbl VALUES (1,'张三','北京',1200.5,'你好');
            INSERT INTO csv_tbl VALUES (2,'李四','上海',300.0,'a,b');
            INSERT INTO csv_tbl VALUES (3,'王五','广州',880.25,42);
            INSERT INTO csv_tbl VALUES (4,'赵六',NULL,50.0,'备注');
            INSERT INTO csv_tbl VALUES (5,'钱七','杭州',999.99,'x"y');
            CREATE TABLE empty_tbl (id INTEGER, label TEXT);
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
        env["DATASAIL_JWT_SECRET"] = f"run55a-{stamp}-secret-0123456789abcdef"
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
        check("API 创建 sqlite 数据源（预览复制/导出夹具库）", st == 201 and ds.get("id"), f"status={st}")
        ds_id = ds.get("id")

        # ---------- 2. UI：右键复制单元格/整行、空白区不弹、导出 CSV（含搜索/排序联动） ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        dl_dir.mkdir(exist_ok=True)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(
                viewport={"width": 1600, "height": 950},
                permissions=["clipboard-read", "clipboard-write"],
                accept_downloads=True,
            )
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

            def clip() -> str:
                return page.evaluate("navigator.clipboard.readText()")

            def export_csv() -> tuple[str, bytes, str]:
                """点击导出按钮，返回（建议文件名, 原始字节, 去除 BOM 后的文本内容）。"""
                with page.expect_download(timeout=15000) as dl_info:
                    page.locator("[data-testid=preview-export-csv]").click()
                dl = dl_info.value
                dl_path = dl_dir / dl.suggested_filename
                dl.save_as(str(dl_path))
                raw = dl_path.read_bytes()
                return dl.suggested_filename, raw, raw.decode("utf-8-sig")

            # 打开 csv_tbl 预览（插入序：张三→李四→王五→赵六→钱七）
            page.click('[data-testid="preview-csv_tbl"]', timeout=30000)
            page.wait_for_selector("[data-testid=preview-table]", timeout=30000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('共 5 行')",
                timeout=30000,
            )
            export_btn = page.locator("[data-testid=preview-export-csv]")
            check(
                "UI：打开 csv_tbl 预览 5 行 + 导出按钮存在且可用",
                len(cells()) == 5 and export_btn.count() == 1 and not export_btn.is_disabled(),
                f"rows={len(cells())}",
            )

            # 2a. 右键单元格（第 2 行 name=李四）→ 菜单弹出两项
            page.click("[data-testid=preview-table] tbody tr:nth-child(2) td:nth-child(2)", button="right")
            page.wait_for_selector("[data-testid=preview-ctx-menu]", timeout=10000)
            check(
                "UI：td 右键 → 预览菜单弹出（复制单元格/复制整行两项）",
                page.locator("[data-testid=preview-menu-copy-cell]").count() == 1
                and page.locator("[data-testid=preview-menu-copy-row]").count() == 1,
            )
            # 复制单元格 → 剪贴板 = '李四' + toast
            page.click("[data-testid=preview-menu-copy-cell]", timeout=10000)
            page.wait_for_selector("[role=status]", timeout=8000)
            page.wait_for_timeout(250)
            check(
                "UI：复制单元格 → 剪贴板=单元格值 + toast",
                clip() == "李四" and "已复制单元格" in page.locator("[role=status]").first.inner_text(),
                f"clip={clip()!r}",
            )
            page.wait_for_timeout(1500)  # 等 toast 消失，避免干扰后续断言

            # 2b. 右键第 2 行 id 单元格 → 复制整行 → TSV（2\t李四\t300\t上海\ta,b\n）
            page.click("[data-testid=preview-table] tbody tr:nth-child(2) td:nth-child(1)", button="right")
            page.wait_for_selector("[data-testid=preview-ctx-menu]", timeout=10000)
            page.click("[data-testid=preview-menu-copy-row]", timeout=10000)
            page.wait_for_selector("[role=status]", timeout=8000)
            page.wait_for_timeout(250)
            check(
                "UI：复制整行 → 剪贴板 TSV（列序一致、末尾换行、含逗号原样）",
                clip() == "2\t李四\t上海\t300\ta,b\n",
                f"clip={clip()!r}",
            )
            page.wait_for_timeout(1500)

            # 2c. 空白区（工具条 preview-total 上）右键 → 不弹自定义菜单
            page.locator("[data-testid=preview-total]").click(button="right")
            page.wait_for_timeout(400)
            check("UI：空白区右键不弹自定义菜单（菜单 count=0）", page.locator("[data-testid=preview-ctx-menu]").count() == 0)

            # 2d. 导出 CSV（无搜索无排序，全量 5 行）：文件名 + BOM + 表头 + 内容
            fname, raw, text = export_csv()
            rows = list(csv.reader(io.StringIO(text)))
            expect_rows = [
                ["id", "name", "city", "amount", "note"],
                ["1", "张三", "北京", "1200.5", "你好"],
                ["2", "李四", "上海", "300", "a,b"],
                ["3", "王五", "广州", "880.25", "42"],
                ["4", "赵六", "", "50", "备注"],
                ["5", "钱七", "杭州", "999.99", 'x"y'],
            ]
            check(
                "UI：导出 CSV → 文件名 preview_csv_tbl.csv + BOM + 表头=当前列",
                fname == "preview_csv_tbl.csv" and raw[:3] == b"\xef\xbb\xbf" and rows[0] == expect_rows[0],
                f"name={fname} bom={raw[:3]!r}",
            )
            check(
                "UI：导出内容与预览一致（中文/逗号引号转义/NULL 空串）",
                rows == expect_rows,
                f"rows={rows}",
            )
            toast_txt = " ".join(t.inner_text() for t in page.locator("[role=status]").all())
            check("UI：导出 toast「已导出 5 行（preview_csv_tbl.csv）」", "已导出 5 行" in toast_txt and "preview_csv_tbl.csv" in toast_txt, toast_txt[:80])
            page.wait_for_timeout(1500)

            # 2e. 所见即所导：搜索「州」过滤 2 行（王五 广州 / 钱七 杭州）→ 导出行数=匹配行数
            page.fill("[data-testid=preview-search-input]", "州")
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('匹配 2 行')",
                timeout=30000,
            )
            fname2, raw2, text2 = export_csv()
            rows2 = list(csv.reader(io.StringIO(text2)))
            check(
                "UI：搜索「州」后导出 → 行数=匹配行数（2）+ 表头不变",
                fname2 == "preview_csv_tbl.csv" and rows2[0] == expect_rows[0] and len(rows2) == 3 and rows2[1][1] == "王五" and rows2[2][1] == "钱七",
                f"rows2={rows2}",
            )
            page.wait_for_timeout(1500)

            # 2f. 清空搜索 → 排序 amount 升序 → 导出顺序与表格一致（50→300→880.25→999.99→1200.5）
            page.click("[data-testid=preview-search-clear]", timeout=30000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('共 5 行')",
                timeout=30000,
            )
            page.click("[data-testid=preview-sort-amount]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按amount升序"]', timeout=30000)
            seen = [r[1] for r in cells()]
            fname3, raw3, text3 = export_csv()
            rows3 = list(csv.reader(io.StringIO(text3)))
            check(
                "UI：amount 升序后导出 → 顺序与表格一致（赵六/李四/王五/钱七/张三）",
                seen == ["赵六", "李四", "王五", "钱七", "张三"]
                and [r[1] for r in rows3[1:]] == seen
                and [r[3] for r in rows3[1:]] == ["50", "300", "880.25", "999.99", "1200.5"],
                f"seen={seen}",
            )
            page.wait_for_timeout(1500)

            # 2g. 搜索+排序叠加：搜索「州」（重置排序）→ 再 amount 升序 → 导出 = 王五/钱七
            page.fill("[data-testid=preview-search-input]", "州")
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('匹配 2 行')",
                timeout=30000,
            )
            page.click("[data-testid=preview-sort-amount]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按amount升序"]', timeout=30000)
            seen4 = [r[1] for r in cells()]
            fname4, raw4, text4 = export_csv()
            rows4 = list(csv.reader(io.StringIO(text4)))
            check(
                "UI：搜索「州」+ amount 升序 → 导出=筛选后排序行（王五 880.25 → 钱七 999.99）",
                seen4 == ["王五", "钱七"] and [r[1] for r in rows4[1:]] == ["王五", "钱七"],
                f"seen4={seen4}",
            )
            page.wait_for_timeout(1500)

            # 2h. 空表：empty_tbl → 导出按钮禁用
            page.click('[data-testid="preview-empty_tbl"]', timeout=30000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('共 0 行')",
                timeout=30000,
            )
            check(
                "UI：空表 empty_tbl → 导出按钮禁用",
                page.locator("[data-testid=preview-export-csv]").is_disabled(),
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
        shutil.rmtree(dl_dir, ignore_errors=True)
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
        dl_left = dl_dir.exists()
        check("结束零残留（无监听 / 临时库含 wal/shm / preview 配置 / 下载目录）", not residue and not db_left and not cfg_left and not dl_left)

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
        shutil.rmtree(dl_dir, ignore_errors=True)
        for p in (db_path, fx_path):
            for suffix in ("", "-wal", "-shm"):
                try:
                    p.with_name(p.name + suffix).unlink()
                except FileNotFoundError:
                    pass


if __name__ == "__main__":
    main()
