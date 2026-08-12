#!/usr/bin/env python3
"""Run41-F INTEG 冒烟：通知按流程订阅（只收关心的流程通知）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5337/8087，仅动这两个端口；Run40 段 5326-5331/8076-8081 已用，
本轮 Run41 用 5337+/8087+，避开用户 :8000/:8777），结束清理进程、临时库与预览配置。

覆盖（Run41-F 验收）：
1) API：GET /api/me/notify-subscriptions 初始 []（全收语义）；PUT [A] 回显；
   订阅不存在的流程 404；触发 A/B 开放端口运行失败 → 仅 A 有站内通知；
2) UI：流程页工具栏「通知订阅」弹窗 → 勾选 A → 保存 → toast；按钮角标 = 1；
   设置页「通知」tab 显示订阅数「1 个」；
3) 取消订阅（UI 清空保存）→ 恢复全收：B 失败重新有通知；
4) 全程 0 JS error / 0 pageerror；结束清理（进程 + 临时库 + 预览配置）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run41_f_smoke.py
（端口可用环境变量 RUN41F_API_PORT / RUN41F_WEB_PORT 覆盖）
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("RUN41F_API_PORT", "5337"))
WEB_PORT = int(os.environ.get("RUN41F_WEB_PORT", "8087"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run41F 通知订阅冒烟"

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


FAILING_DSL = {
    "nodes": [
        {
            "id": "n1",
            "type": "sql_source",
            "label": "查询",
            "config": {"datasource_id": 999, "sql": "SELECT 1", "params": {}},
        },
        {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
}


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run41f_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d41f-preview.config.ts"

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
        env["DATASAIL_JWT_SECRET"] = f"run41f-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 准备流程 A/B（必然失败） ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        flow_ids: dict[str, int] = {}
        for name in ("A", "B"):
            st, f = http("/api/flows", "POST", {"name": f"Run41F流程{name}", "dsl": FAILING_DSL}, admin_token)
            assert st == 201, f"建流程{name}失败 {st} {f}"
            flow_ids[name] = f["id"]
            st, _ = http(f"/api/flows/{f['id']}/publish", "POST", {}, admin_token)
            assert st == 200, f"发布流程{name}失败"
        fid_a, fid_b = flow_ids["A"], flow_ids["B"]
        check("准备流程 A/B（已发布，运行必失败）", fid_a > 0 and fid_b > 0, f"A={fid_a} B={fid_b}")

        # ---------- 2. API 前置：初始 []（全收）→ PUT [A] → 404 校验 ----------
        st, subs = http("/api/me/notify-subscriptions", token=admin_token)
        check("GET 订阅初始 []（= 全收兼容语义）", st == 200 and subs.get("flow_ids") == [], str(subs))
        st, bad = http("/api/me/notify-subscriptions", "PUT", {"flow_ids": [99999]}, admin_token)
        check("订阅不存在的流程 → 404", st == 404, str(bad)[:80])
        st, ok = http("/api/me/notify-subscriptions", "PUT", {"flow_ids": [fid_a]}, admin_token)
        check("PUT 订阅 [A] 回显", st == 200 and ok.get("flow_ids") == [fid_a], str(ok))

        # ---------- 3. 过滤生效：B 失败无通知、A 失败有通知 ----------
        st, _ = http(f"/api/open/{fid_b}/v1", "POST", {}, admin_token)
        check("触发 B 失败（400 预期）", st == 400, f"st={st}")
        st, notifs = http("/api/notifications?kind=run_failed", token=admin_token)
        b_items = [n for n in notifs.get("items", []) if n.get("flow_id") == fid_b]
        check("订阅 [A] 后 B 失败无通知", st == 200 and b_items == [], str(notifs.get("items"))[:120])

        st, _ = http(f"/api/open/{fid_a}/v1", "POST", {}, admin_token)
        st, notifs = http("/api/notifications?kind=run_failed", token=admin_token)
        a_items = [n for n in notifs.get("items", []) if n.get("flow_id") == fid_a]
        check("A 失败有通知", st == 200 and len(a_items) == 1, str(a_items)[:120])

        # 审计留痕
        st, logs = http("/api/admin/audit-logs?page_size=50", token=admin_token)
        rows = [i for i in logs.get("items", []) if i.get("action") == "update_notify_subscriptions"]
        check("PUT 订阅审计留痕", st == 200 and any(i.get("detail", {}).get("flow_ids") == [fid_a] for i in rows), f"{len(rows)} 行")

        # ---------- 4. UI：流程页弹窗订阅 A → toast + 角标；设置页显示订阅数 ----------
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

            # 流程页：打开「通知订阅」弹窗 → 勾选 A → 保存
            page.goto(BASE + "/#/flows")
            page.wait_for_selector('[data-testid="notify-sub-btn"]', timeout=10000)
            page.click('[data-testid="notify-sub-btn"]')
            page.wait_for_selector('[data-testid="notify-sub-modal"]', timeout=10000)
            # 列表为异步加载（Promise.all 拉流程+订阅），等待渲染完成再断言，避免竞态
            page.wait_for_selector(f'[data-testid="notify-sub-flow-{fid_a}"]', timeout=10000)
            check("弹窗出现且 A/B 均在列表", page.locator(f'[data-testid="notify-sub-flow-{fid_a}"]').count() == 1
                  and page.locator(f'[data-testid="notify-sub-flow-{fid_b}"]').count() == 1)
            page.check(f'[data-testid="notify-sub-flow-{fid_a}"]')
            page.click('[data-testid="notify-sub-save"]')
            try:
                page.wait_for_selector("text=已订阅 1 个流程的通知", timeout=8000)
                check("保存成功 toast「已订阅 1 个流程的通知」", True)
            except Exception:
                check("保存成功 toast「已订阅 1 个流程的通知」", False, "未出现 toast")
            # 按钮角标 = 1
            btn = page.locator('[data-testid="notify-sub-btn"]')
            check("按钮角标显示订阅数 1", btn.inner_text().replace("\n", "").strip() == "通知订阅1", btn.inner_text().strip())

            # 设置页「通知」tab：订阅数展示「1 个」
            page.goto(BASE + "/#/settings")
            page.wait_for_selector('[data-testid="settings-tab-notify"]', timeout=10000)
            page.click('[data-testid="settings-tab-notify"]')
            page.wait_for_selector('[data-testid="notify-sub-count"]', timeout=10000)
            check("设置页通知区显示订阅数「1 个」", page.locator('[data-testid="notify-sub-count"]').inner_text().strip() == "1 个",
                  page.locator('[data-testid="notify-sub-count"]').inner_text().strip())

            # 流程页：取消订阅（清空保存）→ toast → 恢复全收
            page.goto(BASE + "/#/flows")
            page.wait_for_selector('[data-testid="notify-sub-btn"]', timeout=10000)
            page.click('[data-testid="notify-sub-btn"]')
            page.wait_for_selector('[data-testid="notify-sub-modal"]', timeout=10000)
            # 同上：等异步列表渲染完成再断言回显
            page.wait_for_selector(f'[data-testid="notify-sub-flow-{fid_a}"]', timeout=10000)
            # 回显勾选 A
            check("弹窗回显已订阅 A", page.locator(f'[data-testid="notify-sub-flow-{fid_a}"]').is_checked())
            page.uncheck(f'[data-testid="notify-sub-flow-{fid_a}"]')
            page.click('[data-testid="notify-sub-save"]')
            try:
                page.wait_for_selector("text=已取消订阅：恢复接收全部流程通知", timeout=8000)
                check("取消订阅 toast（恢复全收）", True)
            except Exception:
                check("取消订阅 toast（恢复全收）", False, "未出现 toast")
            browser.close()

        st, subs = http("/api/me/notify-subscriptions", token=admin_token)
        check("API 复核取消订阅后 []", st == 200 and subs.get("flow_ids") == [], str(subs))

        # ---------- 5. 恢复全收：B 失败重新有通知 ----------
        st, _ = http(f"/api/open/{fid_b}/v1", "POST", {}, admin_token)
        st, notifs = http("/api/notifications?kind=run_failed", token=admin_token)
        b_items = [n for n in notifs.get("items", []) if n.get("flow_id") == fid_b]
        check("取消订阅后 B 失败恢复通知（全收）", st == 200 and len(b_items) == 1, str(b_items)[:120])

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        for pth in (db_path, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
