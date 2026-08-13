#!/usr/bin/env python3
"""Run52-C 冒烟：分享链接密码保护——公开链接加锁，敏感流程只给知道密码的人。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5383/8133，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run52-C 验收）：
1) API：建 2 流程（免密 / 将设密码）→ UI 建带密码分享 → 公开 GET 无密码头 403
   {code: password_required}（不计数）→ verify 错误 401 / 正确 200 {ok:true} →
   GET 携带 X-Share-Password 正确头 200、错误头 401 → 一览条目 has_password 布尔且无 password_hash 键；
2) UI ShareDialog：访问密码输入框（留空 = 无需密码）→ 生成分享链接（toast 含「已设密码」）→
   「已设密码」徽标 → 复制链接 toast「已设置密码，请单独告知对方」；
3) UI SharePage：公开页出现密码门（share-password-input）→ 错误密码 toast「密码错误」→
   正确密码 → 正常渲染内容；免密分享公开页直出（无密码门）；
4) 全程 0 JS error；结束清理（进程 + 临时库含 wal/shm + 预览配置，复核端口无残留）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run52_c_smoke.py
"""
from __future__ import annotations

import json
import os
import re
import signal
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
API_PORT = int(os.environ.get("E2E52C_API_PORT", "5383"))
WEB_PORT = int(os.environ.get("E2E52C_WEB_PORT", "8133"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run52C 分享密码保护冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", headers: dict | None = None, timeout: int = 30):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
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


_our_pgids: list[int] = []


def _kill_all():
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
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run52c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d52c-preview.config.ts"
    admin_token = ""
    flow_ids: list[int] = []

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
            f"      '/share': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"  # 公开分享端点不在 /api 前缀下（SharePage 同源 fetch）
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
        env["DATASAIL_JWT_SECRET"] = f"run52c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 登录 + 建 2 流程（先不分享，密码分享走 UI 建） ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(_)[:60])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        names = ["密码保护流程", "免密直出流程"]
        ids: dict[str, int] = {}
        for name in names:
            st, fl = http("/api/flows", "POST", {"name": name, "description": "Run52-C", "dsl": {"nodes": [], "edges": []}}, admin_token)
            assert st == 201, f"建流程失败 {st}: {fl}"
            ids[name] = fl["id"]
            flow_ids.append(fl["id"])
        check("建 2 流程（密码保护 / 免密直出）", len(ids) == 2, str(ids))

        # ---------- 2. UI：建带密码分享 → 徽标 → 复制提示；免密分享直出 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        token_pw = ""
        token_free = ""
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE)
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)

            # 切到列表视图（默认卡片），按流程行打开「分享」弹窗
            page.goto(BASE + "/#/flows")
            page.wait_for_selector("[data-testid=flows-view-list]", timeout=15000)
            page.locator("[data-testid=flows-view-list]").click()
            page.wait_for_selector("[data-testid=flows-list]", timeout=15000)

            def open_share_dialog(flow_name: str):
                row = page.locator("tr", has_text=flow_name).first
                row.wait_for(timeout=10000)
                row.locator('button[title="管理分享链接"]').click()
                page.wait_for_selector("[data-testid=run52c-password-input]", timeout=10000)

            # 2a. 密码保护流程：填访问密码 → 生成分享链接
            open_share_dialog("密码保护流程")
            check("UI：分享弹窗打开，访问密码输入框可见", page.locator("[data-testid=run52c-password-input]").is_visible())
            page.locator("[data-testid=run52c-password-input]").fill("pw123456")
            page.locator("button:has-text('生成分享链接')").click()
            page.locator("[role=status]", has_text="已生成分享链接").first.wait_for(timeout=10000)
            page.locator("[role=status]", has_text="已设密码").first.wait_for(timeout=5000)
            check("UI：生成分享链接 toast 含「已设密码」", True, "pw123456")
            # 从只读链接输入框提取 token
            page.wait_for_selector(".ds-pop input[readonly]", timeout=10000)
            link_val = page.locator(".ds-pop input[readonly]").input_value()
            m = re.search(r"#/share/([A-Za-z0-9_-]+)", link_val)
            token_pw = m.group(1) if m else ""
            check("UI：链接生成成功且可提取 token", bool(token_pw), link_val[:60])
            # 「已设密码」提示文案 + 徽标（重开弹窗后 info 有值）
            page.wait_for_selector("[data-testid=run52c-password-hint]", timeout=10000)
            check("UI：已设密码提示文案可见", page.locator("[data-testid=run52c-password-hint]").is_visible())
            # 复制链接 → toast「已设置密码，请单独告知对方」
            page.locator("button:has-text('复制链接')").click()
            page.locator("[role=status]", has_text="已设置密码，请单独告知对方").first.wait_for(timeout=10000)
            check("UI：复制链接 toast「已设置密码，请单独告知对方」", True)
            page.wait_for_timeout(2500)  # 等 toast 消失，避免干扰后续断言
            page.locator("button:has-text('关闭')").click()
            page.wait_for_timeout(300)
            open_share_dialog("密码保护流程")
            page.wait_for_selector("[data-testid=run52c-has-password-badge]", timeout=10000)
            check("UI：重开弹窗显示「已设密码」徽标", page.locator("[data-testid=run52c-has-password-badge]").is_visible())
            page.locator("button:has-text('关闭')").click()

            # 2b. 免密流程：不填密码直接生成
            open_share_dialog("免密直出流程")
            page.locator("button:has-text('生成分享链接')").click()
            page.locator("[role=status]", has_text="已生成分享链接").first.wait_for(timeout=10000)
            page.wait_for_selector(".ds-pop input[readonly]", timeout=10000)
            link_val2 = page.locator(".ds-pop input[readonly]").input_value()
            m2 = re.search(r"#/share/([A-Za-z0-9_-]+)", link_val2)
            token_free = m2.group(1) if m2 else ""
            check("UI：免密分享生成成功且提取 token", bool(token_free))
            page.wait_for_timeout(2500)
            page.locator("button:has-text('关闭')").click()
            page.wait_for_timeout(300)

            # ---------- 3. UI SharePage：密码门 → 错误密码 toast → 正确密码看到内容；免密直出 ----------
            page.goto(f"{BASE}/#/share/{token_pw}")
            page.wait_for_selector("[data-testid=share-password-input]", timeout=15000)
            check("UI：公开页出现密码输入门", True)
            # 错误密码 → toast「密码错误」+ 行内错误
            page.locator("[data-testid=share-password-input]").fill("wrong-pw")
            page.locator("[data-testid=share-password-submit]").click()
            page.locator("[role=status]", has_text="密码错误").first.wait_for(timeout=10000)
            check("UI：错误密码 toast「密码错误」", page.locator("[data-testid=share-password-error]").is_visible())
            page.wait_for_timeout(2500)
            # 正确密码 → 内容渲染
            page.locator("[data-testid=share-password-input]").fill("pw123456")
            page.locator("[data-testid=share-password-submit]").click()
            page.locator("h1", has_text="密码保护流程").first.wait_for(timeout=15000)
            check("UI：正确密码后正常渲染流程内容", page.locator("[data-testid=share-run-btn]").is_visible())
            # 免密分享直出（无密码门）
            page.goto(f"{BASE}/#/share/{token_free}")
            page.locator("h1", has_text="免密直出流程").first.wait_for(timeout=15000)
            check("UI：免密分享公开页直出（无密码门）", page.locator("[data-testid=share-password-input]").count() == 0)

        # ---------- 4. API 复核：403/401/verify/header/一览无 hash ----------
        st, r = http(f"/share/{token_pw}")
        check("API：公开 GET 无密码头 → 403 password_required", st == 403 and r.get("detail", {}).get("code") == "password_required", str(r)[:80])
        st, r = http(f"/share/{token_pw}", headers={"X-Share-Password": "wrong-pw"})
        check("API：错误密码头 → 401", st == 401, str(r)[:60])
        st, r = http(f"/share/{token_pw}", headers={"X-Share-Password": "pw123456"})
        check("API：正确密码头 → 200 直出", st == 200 and r.get("name") == "密码保护流程", str(r.get("name")))
        st, r = http(f"/share/{token_pw}/verify", "POST", {"password": "wrong-pw"})
        check("API：verify 错误密码 → 401", st == 401, str(r)[:60])
        st, r = http(f"/share/{token_pw}/verify", "POST", {"password": "pw123456"})
        check("API：verify 正确密码 → 200 {ok:true}", st == 200 and r == {"ok": True}, str(r)[:60])
        st, r = http("/share/nonexistent-token-xyz/verify", "POST", {"password": "x"})
        check("API：无效 token verify → 404", st == 404, str(r)[:60])
        st, items = http("/api/shares", token=admin_token)
        by_name = {it["flow_name"]: it for it in items}
        no_hash = all("password_hash" not in it for it in items)
        check(
            "API：一览 has_password 布尔且无 password_hash",
            st == 200 and no_hash and by_name["密码保护流程"]["has_password"] is True and by_name["免密直出流程"]["has_password"] is False,
            f"{len(items)} 条",
        )
        # 密码分享的计数：仅成功查看 +1——UI 解锁页 GET（+1）+ API 正确头 GET（+1）= 2；
        # 403（未带）/ 401（错误）均不计数
        st, items = http("/api/shares", token=admin_token)
        pw_item = next(it for it in items if it["flow_name"] == "密码保护流程")
        check("API：密码分享 view_count=2（仅成功查看计数）", pw_item["view_count"] == 2, f"view_count={pw_item['view_count']}")

        check("全程 0 JS error", not js_errors and not page_errors, f"console={js_errors[:2]} page={page_errors[:2]}")

    finally:
        # ---------- 5. 结束清理：进程 + 临时库（含 wal/shm）+ 预览配置，复核端口 ----------
        _kill_all()
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(db_path) + suffix)
            if p.exists():
                p.unlink()
        if preview_cfg.exists():
            preview_cfg.unlink()
        time.sleep(1)
        check("清理：端口 5383/8133 无残留监听", _ports_free(), f"db={db_path.name} 已删")

    print(f"\n{PREFIX}：{len(passed)} PASS / {len(failed)} FAIL")
    if failed:
        for name in failed:
            print(f"  FAILED: {name}")
        sys.exit(1)
    print("全部通过 ✅")


if __name__ == "__main__":
    main()
