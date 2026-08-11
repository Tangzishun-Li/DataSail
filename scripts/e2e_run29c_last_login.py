#!/usr/bin/env python3
"""Run29-C E2E 冒烟：用户列表「最近登录」列（相对时间 + title 绝对时间 + 从未登录 + 排序）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口；被占用时退出码 2，绝不误杀其他进程），
结束后清理进程与临时文件。用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run29c_last_login.py

覆盖（验收标准逐条，断言 ≥12）：
1) 新建用户「从未登录」→ 列表行显示灰色「从未登录」（data-testid run29c-）；
2) 该用户登录一次 → 列表显示相对时间（刚刚 / N 分钟前，与后端时间戳一致）；
   秒级断言：last_login_at 落在登录请求前后 2 秒窗口内（t0/t1 微秒级夹逼）；
   title 悬浮为完整绝对时间（非空且非「从未登录」）；
3) 按最近登录排序生效：降序后新登录者排最前、从未登录者垫底（▲ 指示可断言）；
4) O4 首登改密适配（must_change_password 清标志）；全程 0 JS 错误；
   结束清理（删除进程、预览配置与隔离库）。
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
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
BASE = "http://127.0.0.1:8050"
API = "http://127.0.0.1:5300"
PORTS = (5300, 8050)

PREFIX = "Run29C最近登录冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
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
    """清理本脚本自起的进程组；兜底扫端口（启动前已确认空闲，残留只可能是本脚本孤儿）。

    macOS 下 SIGTERM 后进程组可能已解散（pid 被复用 → killpg 报 EPERM），
    两类错误都忽略，端口级 lsof 兜底才是最终保障。
    """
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


def _parse_ts(iso: str) -> datetime:
    """后端 naive UTC ISO（微秒）→ aware UTC datetime。"""
    s = iso if iso.endswith(("Z", "+00:00")) else iso + "Z"
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _rel_text(ts: datetime, now: datetime) -> str:
    """与前端 lib/time fmtRelative 同一口径：刚刚 / N 分钟前 / N 小时前 / 日期。"""
    diff = (now - ts).total_seconds()
    if diff < 60:
        return "刚刚"
    if diff < 3600:
        return f"{int(diff // 60)} 分钟前"
    if diff < 86400:
        return f"{int(diff // 3600)} 小时前"
    return ts.strftime("%Y-%m-%d %H:%M")


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run29c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d29c-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""
    never_user = login_user = None

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 全新后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()

        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            "    port: 8050,\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "    proxy: {\n"
            "      '/api': { target: 'http://127.0.0.1:5300', changeOrigin: true },\n"
            "      '/share': { target: 'http://127.0.0.1:5300', changeOrigin: true },\n"
            "    },\n"
            "  },\n"
            "})\n",
            encoding="utf-8",
        )
        # dist 缺失时先构建（worktree 前端通常无产物）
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
        env["DATASAIL_JWT_SECRET"] = f"run29c-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = "http://127.0.0.1:5300"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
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
        check("自管服务就绪（后端 5300 + 前端 8050）", _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配（新建库默认 must_change_password=True） ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login, str(login.get("must_change_password")))
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert token, "登录失败"

        # ---------- 2. API：新建用户（一个从未登录 + 一个稍后登录） ----------
        stamp2 = str(int(time.time()))
        never_name = f"run29c_never_{stamp2}"
        login_name = f"run29c_login_{stamp2}"
        st, r = api("/api/users", "POST", {"username": never_name, "password": "pass123456", "is_admin": False}, token)
        assert st == 201, r
        never_user = r["id"]
        check("API：新建用户「从未登录」last_login_at 为 null", r.get("last_login_at") is None)
        st, r = api("/api/users", "POST", {"username": login_name, "password": "pass123456", "is_admin": False}, token)
        assert st == 201, r
        login_user = r["id"]
        check("API：新建用户「将登录」last_login_at 为 null", r.get("last_login_at") is None)
        st, users = api("/api/users", token=token)
        by_id = {u["id"]: u for u in users}
        check(
            "API：list users 序列化透出两者 last_login_at=null",
            st == 200 and by_id[never_user]["last_login_at"] is None and by_id[login_user]["last_login_at"] is None,
            f"never={by_id[never_user]['last_login_at']} login={by_id[login_user]['last_login_at']}",
        )

        # ---------- 3. UI：从未登录灰色「从未登录」 + 列头 ----------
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
            page.goto(BASE + "/#/users")
            page.wait_for_url("**/#/users", timeout=10000)
            page.wait_for_selector('[data-testid="run29c-sort-last-login"]', timeout=15000)
            check("UI：列头「最近登录」渲染（run29c-sort-last-login）", True)
            head_th = page.locator('[data-testid="run29c-sort-last-login"]')
            check("UI：列头文本为「最近登录」", head_th.inner_text().strip() == "最近登录", head_th.inner_text().strip())

            # 从未登录用户 → 灰色「从未登录」
            never_cell = page.locator(f'[data-testid="run29c-last-login-{never_user}"]')
            never_cell.wait_for(state="visible", timeout=10000)
            check("UI：从未登录用户行显示「从未登录」", never_cell.inner_text().strip() == "从未登录", never_cell.inner_text().strip())
            # admin（O4 已登录）→ 相对时间非空 + title 完整绝对时间
            admin_cell = page.locator('[data-testid="run29c-last-login-1"]')
            admin_cell.wait_for(state="visible", timeout=10000)
            admin_text = admin_cell.inner_text().strip()
            admin_title = admin_cell.locator("span").first.get_attribute("title") or ""
            check("UI：admin 行相对时间非空且非「从未登录」", admin_text not in ("", "从未登录"), admin_text)
            check("UI：admin 行 title 悬浮完整绝对时间", len(admin_title) >= 15 and "从未登录" not in admin_title, admin_title)

            # ---------- 4. 该用户登录一次 → 秒级断言 + 相对时间 ----------
            t0 = datetime.now(timezone.utc)
            st, r = api("/api/auth/login", "POST", {"username": login_name, "password": "pass123456"})
            t1 = datetime.now(timezone.utc)
            assert st == 200, r
            st, users = api("/api/users", token=token)
            lu = next(u for u in users if u["id"] == login_user)
            ts = _parse_ts(lu["last_login_at"]) if lu["last_login_at"] else None
            check("API：登录后 last_login_at 非空", ts is not None)
            check(
                "秒级断言：last_login_at 落在登录请求前后 2 秒窗口内",
                ts is not None and (t0 - timedelta(seconds=2)) <= ts <= (t1 + timedelta(seconds=2)),
                str(lu["last_login_at"]),
            )
            assert ts is not None  # 后续相对时间断言依赖非空

            # UI 重载 → 该行相对时间与后端口径一致
            page.reload()
            page.wait_for_selector(f'[data-testid="run29c-last-login-{login_user}"]', timeout=15000)
            cell = page.locator(f'[data-testid="run29c-last-login-{login_user}"]')
            cell_text = cell.inner_text().strip()
            expected = _rel_text(ts, datetime.now(timezone.utc))
            check("UI：登录用户行显示相对时间（与后端口径一致）", cell_text == expected, f"cell={cell_text} expected={expected}")
            login_title = cell.locator("span").first.get_attribute("title") or ""
            check("UI：登录用户行 title 为完整绝对时间", len(login_title) >= 15 and "从未登录" not in login_title, login_title)

            # ---------- 5. 按最近登录排序：降序 → 新登录者排前、从未登录垫底 ----------
            head_th.click()
            page.wait_for_timeout(300)
            check("UI：首次点击为升序（▲）", page.locator('[aria-label="排序指示：按最近登录升序"]').count() == 1)
            head_th.click()
            page.wait_for_timeout(300)
            check("UI：再次点击为降序（▼）", page.locator('[aria-label="排序指示：按最近登录降序"]').count() == 1)
            rows = page.locator("table.tbl tbody tr")
            n = rows.count()
            usernames = [rows.nth(i).locator("td:nth-child(3)").inner_text().strip() for i in range(n)]
            # admin 行用户名旁有「我」徽标，取前缀比对
            norm = [u.replace("我", "") for u in usernames]
            check(
                "UI：降序后新登录者排最前、从未登录者垫底",
                norm[0] == login_name and norm[-1] == never_name and norm[1] == "admin",
                str(norm),
            )
            check(
                "UI：排序后从未登录行仍显示「从未登录」",
                page.locator(f'[data-testid="run29c-last-login-{never_user}"]').inner_text().strip() == "从未登录",
            )

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        for proc in (backend_proc, frontend_proc):
            if proc and proc.poll() is None:
                proc.terminate()
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        if db_path.exists():
            db_path.unlink()
        # 直连隔离库兜底清理测试用户（后端已停，失败忽略）
        if never_user or login_user:
            try:
                conn = sqlite3.connect(db_path)
                conn.execute("DELETE FROM users WHERE id IN (?, ?)", (never_user or 0, login_user or 0))
                conn.commit()
                conn.close()
            except Exception:
                pass

    print(f"\n{PREFIX}：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
