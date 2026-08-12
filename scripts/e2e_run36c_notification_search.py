#!/usr/bin/env python3
"""Run36-C E2E 冒烟：通知中心关键词搜索（防抖 300ms 走后端 keyword + 空态 + tab 叠加 + 清空）。

自管模式（端口 5306/8056 自起自清，绝不动用户 :8000）：全新隔离库 + 全新后端 + vite preview
前端 + O4 首登改密适配。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run36c_notification_search.py

覆盖（验收逐条）：
1) 搜索框输入 ≥1 字符（如「失败」）→ 防抖后走后端 keyword 参数，列表只剩服务端匹配项；
2) 命中正文的关键词（如「connection」）同样可搜；通配符字面量（「100%」）不误伤全表；
3) 搜索范围 = 当前 tab：未读 tab 下搜索同样按未读过滤（已读命中不出现）；
4) 无命中 → 空态「没有匹配的通知」；点清空按钮 → 回完整列表；
5) 全程 0 JS error；结束清理（进程/隔离库/预览配置）。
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
BASE = "http://127.0.0.1:8056"
API = "http://127.0.0.1:5306"
PORTS = (5306, 8056)

PREFIX = "Run36C通知搜索冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=60) as r:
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


_our_pgids: list[int] = []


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
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run36c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d36c-preview.config.ts"
    backend_proc = frontend_proc = None

    try:
        if db_path.exists():
            db_path.unlink()
        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            "    port: 8056,\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "    proxy: {\n"
            "      '/api': { target: 'http://127.0.0.1:5306', changeOrigin: true },\n"
            "      '/share': { target: 'http://127.0.0.1:5306', changeOrigin: true },\n"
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
        env["DATASAIL_JWT_SECRET"] = f"run36c-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = "http://127.0.0.1:5306"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5306", "--log-level", "warning"],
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
        check("自管服务就绪（后端 5306 + 前端 8056）", _wait_ready(), f"db={db_path.name}")

        # ---------- O4 首登改密适配（admin123→admin123 清标志） ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert token, "登录失败"

        # ---------- 造数：7 条通知（6 未读 1 已读），含正文命中/通配符字面量样本 ----------
        conn = sqlite3.connect(db_path)
        conn.execute("DELETE FROM notifications")
        conn.executemany(
            "INSERT INTO notifications (user_id, kind, title, body, flow_id, schedule_id, read_at, created_at)"
            " VALUES (1, ?, ?, ?, NULL, NULL, NULL, datetime('now'))",
            [
                ("run_failed", "流程「数据同步」开放端口运行失败", "错误信息：connection refused"),
                ("key_expiring", "API Key「prod-key」即将过期", "还有 3 天过期"),
                ("schedule_failed", "定时任务「清洗」执行失败", "SQL 执行超时"),
                ("schedule_failed", "定时任务「夜间同步」执行成功", "运行完成"),
                ("run_failed", "完成率 100%", ""),
                ("key_expiring", "API Key「staging-key」用量接近上限", "调用量 85%"),
            ],
        )
        conn.execute(
            "INSERT INTO notifications (user_id, kind, title, body, flow_id, schedule_id, read_at, created_at)"
            " VALUES (1, 'schedule_failed', '定时任务「旧任务」执行失败', '', NULL, NULL, datetime('now'), datetime('now'))"
        )
        conn.commit()
        conn.close()

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page.on("pageerror", lambda e: js_errors.append(str(e)))
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)

            # 登录
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_selector('[data-testid="notification-bell"]', timeout=10000)
            check("登录后顶栏可见铃铛", True)

            # 打开抽屉：7 条全部可见
            page.click('[data-testid="notification-bell"]')
            page.wait_for_selector('[data-testid="notification-drawer"]', timeout=5000)
            page.wait_for_function(
                "document.querySelectorAll('[data-testid=notification-item]').length === 7", timeout=5000
            )
            check("抽屉列出 7 条通知（含 1 条已读）", True)

            # ---------- Run36-C 搜索步骤 ----------
            # 每个搜索动作都等「携带 keyword 的 /api/notifications 响应」落地再数条目，
            # 避免 1→1 / 2→2 这类条目数不变时的等待竞态（防抖 300ms 已含在窗口内）。

            def search(term: str, pred, count: int, label: str):
                with page.expect_response(
                    lambda r: r.url.startswith(BASE + "/api/notifications") and pred(r.url),
                    timeout=8000,
                ):
                    page.fill('[data-testid="notification-search"]', term)
                page.wait_for_function(
                    f"document.querySelectorAll('[data-testid=notification-item]').length === {count}",
                    timeout=5000,
                )
                check(label, True)

            # ① 关键词搜索「失败」：防抖后走后端 → 3 条命中（标题子串，含已读那条）
            search("失败", lambda u: "keyword=%E5%A4%B1%E8%B4%A5" in u, 3, "搜「失败」→ 3 条命中（标题子串）")
            titles = [t.splitlines()[0] for t in page.locator('[data-testid="notification-item"]').all_inner_texts()]
            assert all("失败" in t for t in titles), titles

            # ② 正文命中：搜「connection」→ 1 条（标题不含该词）
            search("connection", lambda u: "keyword=connection" in u, 1, "搜「connection」→ 命中正文 1 条")
            check("命中条为「数据同步」", "数据同步" in page.locator('[data-testid="notification-item"]').first.inner_text())

            # ③ 通配符字面量：搜「100%」→ 只 1 条（未转义会命中全部）
            search("100%", lambda u: "keyword=100%25" in u, 1, "搜「100%」→ 只命中字面量 1 条")
            check("命中条为「完成率 100%」", "完成率 100%" in page.locator('[data-testid="notification-item"]').first.inner_text())

            # ④ 无命中 → 空态「没有匹配的通知」
            with page.expect_response(
                lambda r: r.url.startswith(BASE + "/api/notifications") and "keyword=" in r.url,
                timeout=8000,
            ):
                page.fill('[data-testid="notification-search"]', "不存在的关键词xyz")
            page.wait_for_selector("text=没有匹配的通知", timeout=5000)
            check("无命中 → 空态「没有匹配的通知」", True)

            # ⑤ 搜索范围 = 当前 tab：未读 tab 下搜「失败」→ 2 条（已读命中被未读过滤）
            page.click('[data-testid="notification-tab-unread"]')
            page.wait_for_selector('[data-testid="notification-drawer"]', timeout=5000)
            search("失败", lambda u: "unread_only=1" in u and "keyword=%E5%A4%B1%E8%B4%A5" in u, 2, "未读 tab + 搜「失败」→ 2 条（已读命中排除）")

            # ⑥ 类型 tab + 搜索叠加：定时任务失败 tab（含已读）搜「失败」→ 2 条
            page.click('[data-testid="notification-tab-schedule_failed"]')
            page.wait_for_selector('[data-testid="notification-drawer"]', timeout=5000)
            search(
                "失败",
                lambda u: "kind=schedule_failed" in u and "keyword=%E5%A4%B1%E8%B4%A5" in u,
                2,
                "类型 tab（定时任务失败）+ 搜「失败」→ 2 条（含已读命中）",
            )

            # ⑦ 清空搜索（× 按钮）→ 回当前 tab 完整列表（类型 tab 共 3 条）
            with page.expect_response(
                lambda r: r.url.startswith(BASE + "/api/notifications")
                and "kind=schedule_failed" in r.url
                and "keyword" not in r.url,
                timeout=8000,
            ):
                page.click('[data-testid="notification-search-clear"]')
            page.wait_for_function(
                "document.querySelectorAll('[data-testid=notification-item]').length === 3", timeout=5000
            )
            check("清空搜索 → 回类型 tab 完整列表 3 条", True)

            # ⑧ 切回全部 tab（搜索已清空）→ 7 条；搜「prod-key」1 条；Esc 清空回 7 条
            # （Esc 焦点在搜索框只清词不关抽屉 —— Run36-C 修复的 UX 行为）
            page.click('[data-testid="notification-tab-all"]')
            page.wait_for_function(
                "document.querySelectorAll('[data-testid=notification-item]').length === 7", timeout=5000
            )
            search("prod-key", lambda u: "keyword=prod-key" in u, 1, "搜「prod-key」→ 1 条")
            with page.expect_response(
                lambda r: r.url.startswith(BASE + "/api/notifications")
                and "keyword" not in r.url
                and "before_id" not in r.url,
                timeout=8000,
            ):
                page.press('[data-testid="notification-search"]', "Escape")
            page.wait_for_function(
                "document.querySelectorAll('[data-testid=notification-item]').length === 7", timeout=5000
            )
            check("Esc 清空搜索回 7 条且抽屉未关", page.locator('[data-testid="notification-drawer"]').count() == 1)

            browser.close()

        check("全程 0 JS 错误", len(js_errors) == 0, "; ".join(js_errors[:3]))
    finally:
        _kill_ports()
        for f in (db_path, preview_cfg):
            try:
                f.unlink()
            except OSError:
                pass

    print(f"\n结果: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("失败项:", failed)
        sys.exit(1)


if __name__ == "__main__":
    main()
