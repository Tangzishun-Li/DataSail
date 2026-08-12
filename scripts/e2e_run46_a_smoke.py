#!/usr/bin/env python3
"""Run46-A E2E 冒烟：内置文档同步——Run42-45 新功能章节补写（DocsPage）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5370/8120，可用环境变量 E2E46A_API_PORT / E2E46A_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），结束后清理进程、预览配置与临时库
（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \
    scripts/e2e_run46_a_smoke.py

覆盖（对照验收清单，断言 ≥20）：
1) UI：登录（O4 首登改密适配）→ 文档页渲染 16 个章节标题 + 侧边目录 16 项；
2) UI：新增章节关键卡 id 全部存在——安全域（强制 2FA / 恢复码 / 管理员清 2FA /
   批量导入）、分享域（二维码 / 移动端）、资产域（测试用例集导出导入 / 我的模板）、
   开发者域（调试台多语言）、调度域（跳过下次 / 日历视图）、数据源域（SSL / 测试历史）、
   体验域（声音开关 / 测试通知 / 首列冻结 / 流程统计 / 标签管理）、部署域（桌面自动更新）；
3) UI：侧边目录点击「账号与安全 / 调度与日历 / 通知中心 / 流程管理与统计」
   可达对应章节（滚动进入视口，目录高亮跟随）；
4) UI：深链 #sec-account 直达（页面加载即滚动到该章节）；
5) UI：全文搜索「恢复码」命中新卡片（ds-search-hit）+ 未命中章节隐藏 + 清空恢复；
6) 全程 0 JS console error / 0 页面异常；结束清理（进程、预览配置、隔离库含 wal/shm）。

服务自管模式照 scripts/e2e_run45_d_smoke.py（5370/8120 本轮新段）。
"""
from __future__ import annotations

import json
import os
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
API_PORT = int(os.environ.get("E2E46A_API_PORT", "5370"))
WEB_PORT = int(os.environ.get("E2E46A_WEB_PORT", "8120"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run46A文档冒烟"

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


# 新章节卡片断言清单（功能域 → 章节 id → 关键卡 id 列表）
NEW_CARDS: list[tuple[str, str, list[str]]] = [
    ("安全域", "sec-account", ["card-acct-force2fa", "card-acct-recovery", "card-acct-admin-reset", "card-acct-batch-import"]),
    ("分享域", "sec-share", ["card-share-qr", "card-share-mobile"]),
    ("资产域", "sec-share", ["card-share-testcases"]),
    ("资产域", "sec-templates", ["card-tpl-my-export"]),
    ("开发者域", "sec-api", ["card-api-langs"]),
    ("调度域", "sec-schedule", ["card-sched-skip", "card-sched-calendar"]),
    ("数据源域", "sec-datasource", ["card-ds-ssl", "card-ds-test-history"]),
    ("体验域", "sec-notify", ["card-notify-sound", "card-notify-test"]),
    ("体验域", "sec-interact", ["card-ix-freeze"]),
    ("体验域", "sec-flowmgmt", ["card-flow-stats", "card-flow-tags"]),
    ("体验域", "sec-deploy", ["card-deploy-update"]),
]

# 新章节（导航点击可达性断言对象）
NEW_SECTIONS = [
    ("sec-account", "账号与安全"),
    ("sec-schedule", "调度与日历"),
    ("sec-notify", "通知中心"),
    ("sec-flowmgmt", "流程管理与统计"),
]


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run46a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d46a-preview.config.ts"

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 后端 + vite preview ----------
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(db_path) + suffix)
            if p.exists():
                p.unlink()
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
        env["DATASAIL_JWT_SECRET"] = f"run46a-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = f"http://127.0.0.1:{API_PORT}"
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

        # ---------- 1. 管理员登录（O4 改密适配）准备 UI 会话 ----------
        admin = admin_login()
        check("API：管理员登录成功（O4 首登改密适配）", bool(admin))

        # ---------- 2. UI：文档页渲染 + 新章节卡片 + 导航可达 + 深链 + 搜索 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 2a. 登录（页面级，走 O4 适配后的真实登录）→ 工作台
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=15000)
            check("UI：管理员登录进入工作台", True)

            # 2b. 进入文档页：16 章节 + 侧边目录 16 项
            page.goto(BASE + "/#/docs")
            page.wait_for_selector("h1:has-text('官方文档')", timeout=10000)
            sec_count = page.locator("h2[data-sec]").count()
            check("UI：文档页渲染 16 个章节标题", sec_count == 16, f"count={sec_count}")
            nav_count = page.locator("aside nav button:has(span.font-mono)").count()
            check("UI：侧边目录 16 个章节入口", nav_count == 16, f"count={nav_count}")

            # 2c. 新章节关键卡片 id 全部存在（按功能域断言）
            for domain, sec, cards in NEW_CARDS:
                missing = [c for c in cards if page.locator(f"#{c}").count() == 0]
                check(f"UI：{domain}章节卡片渲染（{len(cards)} 张）", not missing, f"missing={missing or '无'}")
            check("UI：新章节标题渲染（账号与安全/调度与日历/通知中心/流程管理与统计）", all(page.locator(f"#{s}").count() == 1 for s, _ in NEW_SECTIONS))

            # 2d. 侧边目录点击可达（滚动进入视口 + 目录高亮跟随）
            def wait_in_viewport(selector: str, timeout_ms: int = 6000) -> bool:
                """轮询等待元素滚到停靠位置（smooth 滚动长距离可能超 1s，不能固定 sleep）。

                实测：长距离 smooth 滚动约 1.2s 到位，真实停靠 top≈164px
                （scroll-mt-28 与页面结构共同决定）；判据 r.top <= 200
                保证动画已到位（中途采样 top 可达 1000+）。
                """
                try:
                    page.wait_for_function(
                        """(sel) => {
                            const el = document.querySelector(sel);
                            if (!el) return false;
                            return el.getBoundingClientRect().top <= 200;
                        }""",
                        arg=selector,
                        timeout=timeout_ms,
                    )
                    return True
                except Exception:
                    return False

            def wait_active(label: str, timeout_ms: int = 3000) -> bool:
                """轮询等待侧边目录高亮跟随到目标章节（observer + React 渲染有延迟）。"""
                try:
                    page.wait_for_function(
                        """(label) => {
                            const btn = document.querySelector("aside nav button[aria-current='true']");
                            return btn ? btn.textContent.includes(label) : false;
                        }""",
                        arg=label,
                        timeout=timeout_ms,
                    )
                    return True
                except Exception:
                    return False

            for sec, label in NEW_SECTIONS:
                page.locator(f"aside nav button:has-text('{label}')").first.click()
                vis = wait_in_viewport(f"#{sec}")
                active_ok = wait_active(label)
                active = page.locator("aside nav button[aria-current='true']").first.inner_text()
                check(f"UI：目录点击「{label}」可达（滚动入视口 + 高亮跟随）", vis and active_ok, f"active={active.strip()[:14]!r}")

            # 2e. 深链直达：#sec-account 页面加载即滚动到该章节
            page.goto(BASE + "/#/docs#sec-account")
            check("UI：深链 #sec-account 直达（加载即滚动到该章节）", wait_in_viewport("#sec-account"))

            # 2f. 全文搜索：新内容可被搜到（命中高亮 + 未命中隐藏 + 清空恢复）
            page.goto(BASE + "/#/docs")
            page.wait_for_selector("h1:has-text('官方文档')", timeout=10000)
            page.fill('input[aria-label="搜索文档"]', "恢复码")
            page.wait_for_selector("text=共", timeout=10000)
            hit = page.locator("#card-acct-recovery.ds-search-hit").count() == 1
            hidden_deploy = page.locator("#sec-deploy.hidden").count() == 1
            check("UI：搜索「恢复码」命中新卡片（ds-search-hit）", hit)
            check("UI：搜索时未命中章节隐藏（sec-deploy hidden）", hidden_deploy)
            page.fill('input[aria-label="搜索文档"]', "")
            page.wait_for_timeout(500)
            check("UI：清空搜索恢复全文（sec-deploy 可见）", page.locator("#sec-deploy").is_visible())

            # 2g. 全程 0 JS console error / 0 页面异常
            real_js_errors = [m for m in js_errors if "Failed to load resource" not in m]
            check("JS console 无 error", len(real_js_errors) == 0, f"errors={real_js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            browser.close()

        # ---------- 3. 汇总 ----------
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
        # 清理临时库（含 WAL 模式的 -wal/-shm）
        for suffix in ("", "-wal", "-shm"):
            try:
                Path(str(db_path) + suffix).unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    main()
