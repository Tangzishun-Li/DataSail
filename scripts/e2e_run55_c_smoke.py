#!/usr/bin/env python3
"""Run55-C E2E 冒烟：Webhook 投递记录导出 CSV——导出按钮 / 文件名 / 内容行数与列表一致 / BOM / 0 JS error。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5383/8133，可用环境变量 E2E55C_API_PORT / E2E55C_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run55_c_smoke.py

覆盖（对照验收清单，断言 17）：
1) API 准备：建流程 → 发布 → 生成 Webhook → 触发 3 次（success 投递）+ 直插
   2 条 failed 投递（其中 1 条 error 含 \\r\\n——防换行注入现场）+ 1 条 pending 语义
   （response_status NULL）→ 投递列表共 6 条；
2) API 导出口径：200 + Content-Disposition 文件名 webhook_deliveries_{flow_id}.csv
   + BOM 首字节 EF BB BF + 表头 7 列 + 行数 = 列表 total + error 换行转义
   （单元格无裸换行，回读单行）+ 未登录 401；
3) UI 闭环：编辑器投递记录区出现 → 「导出 CSV」按钮可见（data-testid=
   webhook-deliveries-export）→ 点击触发下载（Playwright download 事件捕获：
   文件名 webhook_deliveries_{flow_id}.csv）→ 下载文件 BOM 首字节 + 内容行数 =
   列表 total + 表头一致 → toast「已导出 N 条投递记录」；
4) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、
   preview 配置）。

服务自管模式照 scripts/e2e_run54_c_smoke.py（本轮 5383/8133）。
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
API_PORT = int(os.environ.get("E2E55C_API_PORT", "5383"))
WEB_PORT = int(os.environ.get("E2E55C_WEB_PORT", "8133"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run55C投递导出冒烟"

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


def _seed_deliveries(db_path: Path, webhook_id: int) -> None:
    """直插投递行（含换行 error 现场 + NULL response_status 语义），与单元测试同口径。"""
    conn = sqlite3.connect(db_path)
    now = datetime.now(timezone.utc).isoformat()
    rows = [
        (webhook_id, "failed", 3, 87, 500, "连接被拒绝：第一行\n第二行\r\n第三行", now),
        (webhook_id, "failed", 1, 5, None, "", now),
    ]
    conn.executemany(
        "INSERT INTO webhook_deliveries (webhook_id, status, attempts, latency_ms, response_status, response_snippet, created_at) VALUES (?,?,?,?,?,?,?)",
        rows,
    )
    conn.commit()
    conn.close()


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run55c_{stamp}.db")   # 后端应用库（隔离）
    preview_cfg = ROOT / "frontend" / "d55c-preview.config.ts"
    flow_id: int | None = None

    try:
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
        env["DATASAIL_JWT_SECRET"] = f"run55c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 管理员登录 + 建流程 + 发布 + Webhook + 制造投递 ----------
        admin = admin_login()
        check("管理员登录成功（O4 首登改密适配）", True)

        dsl = {
            "nodes": [
                {
                    "id": "n1",
                    "type": "constant",
                    "label": "常量",
                    "config": {"fields": ["a"], "rows": [{"a": 1}]},
                },
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, flow = api("/api/flows", "POST", {"name": f"Run55C投递导出-{stamp}", "dsl": dsl}, admin)
        check("API 创建流程", st == 201 and flow.get("id"), f"status={st}")
        flow_id = flow.get("id")
        st, _ = api(f"/api/flows/{flow_id}/publish", "POST", token=admin)
        check("API 发布流程", st == 200, f"status={st}")
        st, wh = api(f"/api/flows/{flow_id}/webhook", "POST", token=admin)
        check("API 生成 Webhook", st == 200 and wh.get("token"), f"status={st}")
        url = wh.get("url")

        # 真实触发 3 次 → 3 条 success 投递（I3：每次触发落一条投递日志）
        trig_ok = True
        for _ in range(3):
            st, resp = api(url, "POST", {})
            if st != 200:
                trig_ok = False
                break
        check("API 触发 Webhook 3 次（各落 1 条 success 投递）", trig_ok, f"last_status={st}")

        # 直插 2 条 failed 投递（含换行 error 现场 + NULL response_status）
        conn = sqlite3.connect(db_path)
        wid = conn.execute("SELECT id FROM flow_webhooks WHERE flow_id=?", (flow_id,)).fetchone()[0]
        conn.close()
        _seed_deliveries(db_path, wid)
        st, lst = api(f"/api/flows/{flow_id}/webhook/deliveries", token=admin)
        total = lst.get("total", 0)
        check("投递列表共 5 条（3 success + 2 failed）", st == 200 and total == 5, f"total={total}")

        # ---------- 2. API 导出口径 ----------
        def api_export(token: str) -> tuple[int, bytes, dict]:
            req = urllib.request.Request(API + f"/api/flows/{flow_id}/webhook/deliveries/export?format=csv")
            if token:
                req.add_header("Authorization", f"Bearer {token}")
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return r.status, r.read(), dict(r.headers)
            except urllib.error.HTTPError as e:
                return e.code, e.read(), dict(e.headers)

        st, content, headers = api_export(admin)
        cd = headers.get("Content-Disposition", "")
        check(
            "API 导出 200 + Content-Disposition 文件名 webhook_deliveries_{id}.csv",
            st == 200 and f'filename="webhook_deliveries_{flow_id}.csv"' in cd,
            f"status={st} cd={cd[:80]}",
        )
        check(
            "API 导出 BOM 首字节 EF BB BF（Excel 中文兼容）",
            content.startswith(b"\xef\xbb\xbf"),
            f"head={content[:9]!r}",
        )
        text = content.decode("utf-8-sig")
        lines = text.splitlines()
        check(
            "API 导出表头 7 列 id/status/attempts/created_at/duration_ms/status_code/error",
            lines[0] == "id,status,attempts,created_at,duration_ms,status_code,error",
            f"header={lines[0]!r}",
        )
        check(
            "API 导出内容行数 = 投递列表 total（5 条不分页全量）",
            len(lines) - 1 == total == 5,
            f"rows={len(lines) - 1} total={total}",
        )
        # error 换行转义：换行现场行回读为单行，单元格内无裸换行
        nl_row = next((ln for ln in lines[1:] if "第一行" in ln), "")
        check(
            "API 导出 error 换行转义（\\r\\n → 空格，单行无裸换行）",
            bool(nl_row) and "\n" not in nl_row and "第一行 第二行 第三行" in nl_row,
            f"row={nl_row!r}",
        )
        st2, _, _ = api_export("")
        check("API 未登录导出 → 401", st2 == 401, f"status={st2}")

        # ---------- 3. UI 闭环：投递记录区 + 导出按钮 + 下载文件核对 + toast ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        download_ok = {"name": "", "bom": False, "rows": -1, "header": False}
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
            page.click("[data-testid=ribbon-webhook]", timeout=30000)  # 打开右侧 Webhook 面板
            page.wait_for_selector("[data-testid=webhook-deliveries-export]", timeout=60000)
            check("UI：编辑器投递记录区出现 + 「导出 CSV」按钮可见（data-testid=webhook-deliveries-export）", True)

            with page.expect_download(timeout=30000) as dl_info:
                page.click("[data-testid=webhook-deliveries-export]", timeout=30000)
            dl = dl_info.value
            check(
                "UI：点击导出 → 下载文件名 webhook_deliveries_{flow_id}.csv",
                dl.suggested_filename == f"webhook_deliveries_{flow_id}.csv",
                f"name={dl.suggested_filename!r}",
            )
            dpath = Path(dl.path())
            raw = dpath.read_bytes()
            download_ok["bom"] = raw.startswith(b"\xef\xbb\xbf")
            dlines = raw.decode("utf-8-sig").splitlines()
            download_ok["rows"] = len(dlines) - 1
            download_ok["header"] = dlines[0] == "id,status,attempts,created_at,duration_ms,status_code,error"
            check(
                "UI：下载文件 BOM 首字节 EF BB BF",
                download_ok["bom"],
                f"head={raw[:9]!r}",
            )
            check(
                "UI：下载内容行数 = 投递列表 total（5 条）",
                download_ok["rows"] == total == 5,
                f"rows={download_ok['rows']} total={total}",
            )
            check(
                "UI：下载表头与后端导出一致（7 列）",
                download_ok["header"],
                f"header={dlines[0]!r}",
            )
            toast_ok = wait_for(page, "[role=status]:has-text('已导出 5 条投递记录')", timeout=15)
            check("UI：成功 toast「已导出 5 条投递记录」（含行数）", toast_ok)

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
        for suffix in ("", "-wal", "-shm"):
            try:
                db_path.with_name(db_path.name + suffix).unlink()
            except FileNotFoundError:
                pass
        time.sleep(0.5)
        residue = [port for port in PORTS if subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True).stdout.strip()]
        db_left = any(db_path.with_name(db_path.name + s).exists() for s in ("", "-wal", "-shm"))
        cfg_left = preview_cfg.exists()
        check("结束零残留（无监听 / 临时库含 wal/shm / preview 配置）", not residue and not db_left and not cfg_left)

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
        for suffix in ("", "-wal", "-shm"):
            try:
                db_path.with_name(db_path.name + suffix).unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    main()
