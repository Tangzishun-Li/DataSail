#!/usr/bin/env python3
"""Run42-C INTEG 冒烟：流程发布版本备注（publish note）——版本历史可读的发布说明。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5340/8090，避开 Run41 已用 5332-5337/8082-8087 与用户 :8000/:8777；
按本轮约定用 5340+/8090+ 顺延），结束清理进程、临时库与预览配置。

覆盖（Run42-C 验收）：
1) API 前置：发布带 note → /versions 返回 note；发布不带 note → note 为 null；
2) UI 发布确认弹窗出现「版本说明（可选）」输入框，填说明发布 → 版本历史可见该说明；
3) UI 回滚确认弹窗有可选说明输入框，不填回滚 → 新版本自动 note「回滚至 vX」，
   版本历史可见自动文案；
4) 再发布一版不填说明 → 版本历史该行显示占位「—」；
5) 全程 0 JS error / 0 pageerror；结束清理（进程 + 临时库 + 预览配置 + 冒烟流程）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run42_c_smoke.py
（端口可用环境变量 E2E42C_API_PORT / E2E42C_WEB_PORT 覆盖）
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
API_PORT = int(os.environ.get("E2E42C_API_PORT", "5340"))
WEB_PORT = int(os.environ.get("E2E42C_WEB_PORT", "8090"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run42C 版本备注冒烟"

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
            return r.status, (json.loads(raw) if raw else {}), dict(r.headers)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null"), dict(e.headers)
        except Exception:
            return e.code, {}, dict(e.headers)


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


def _flow_dsl_v1() -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "transform", "label": "过滤", "config": {"operation": "filter", "rules": [{"expr": "amount >= 500"}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }


def _flow_dsl_v2() -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "transform", "label": "过滤", "config": {"operation": "filter", "rules": [{"expr": "amount >= 1000"}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run42c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d42c-preview.config.ts"
    flow_id: int | None = None
    admin_token = ""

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
        env["DATASAIL_JWT_SECRET"] = f"run42c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + API 预置流程 ----------
        st, login, _ = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2, _ = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        flow_name = f"Run42C版本备注冒烟-{stamp}"
        st, fbody, _ = http("/api/flows", "POST", {"name": flow_name, "description": "Run42-C 冒烟", "dsl": _flow_dsl_v1()}, admin_token)
        assert st == 201, f"建流程失败 {st}"
        flow_id = fbody["id"]

        # 发布带 note → /versions 返回 note（API 前置）
        st, pub1, _ = http(f"/api/flows/{flow_id}/publish", "POST", {"note": "新增 amount>=500 过滤规则"}, admin_token)
        check("API 发布带 note → v1", st == 200 and pub1.get("version") == "v1", str(pub1)[:80])
        st, versions, _ = http(f"/api/flows/{flow_id}/versions", token=admin_token)
        check("API /versions 返回 note", st == 200 and versions[0].get("note") == "新增 amount>=500 过滤规则", str(versions[0])[:100])

        # 改 DSL → 发布 v2（不带 note → null）
        http(f"/api/flows/{flow_id}", "PUT", {"name": flow_name, "dsl": _flow_dsl_v2()}, admin_token)
        st, pub2, _ = http(f"/api/flows/{flow_id}/publish", "POST", {}, admin_token)
        check("API 发布不带 note → v2 且 note=null", st == 200 and pub2.get("version") == "v2", str(pub2)[:80])
        st, versions, _ = http(f"/api/flows/{flow_id}/versions", token=admin_token)
        check("API v2 note 为 null", versions[1].get("note") is None, str(versions[1])[:80])

        # ---------- 2. UI：发布确认弹窗 + 版本说明输入框 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 登录 → 工作台 → 打开编辑器
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_selector('[data-testid="publish"]', timeout=15000)
            check("编辑器打开（发布按钮可见）", True)

            # 发布确认弹窗：出现「版本说明（可选）」输入框 → 填说明 → 发布 v3
            page.click('[data-testid="publish"]')
            pub_dlg = page.get_by_role("dialog", name="发布新版本？")
            check("发布确认弹窗出现", pub_dlg.count() == 1)
            note_inp = pub_dlg.locator('[data-testid="run42c-publish-note"]')
            check("发布弹窗含版本说明输入框", note_inp.count() == 1)
            note_inp.fill("UI 发布：v3 说明")
            pub_dlg.get_by_role("button", name="发布", exact=True).click()
            try:
                page.wait_for_selector("text=已发布 v3", timeout=10000)
                check("发布成功提示 v3", True)
            except Exception:
                check("发布成功提示 v3", False, "未出现「已发布 v3」提示")

            # 版本历史弹窗：v3 行可见说明
            page.goto(BASE + "/#/flows")
            page.wait_for_selector(f"text={flow_name}", timeout=10000)
            card = page.locator("div.card", has_text=flow_name).first
            card.hover()
            card.locator('button[aria-label="更多操作"]').click()
            page.locator("button:has-text('版本历史…')").click()
            dialog = page.get_by_role("dialog", name="版本历史")
            check("版本历史弹窗打开", dialog.count() == 1)
            page.wait_for_selector('[data-version="v3"]', timeout=10000)
            v1_text = dialog.locator('[data-version="v1"]').inner_text()
            v3_text = dialog.locator('[data-version="v3"]').inner_text()
            check("v1 行显示发布说明", "新增 amount>=500 过滤规则" in v1_text, v1_text.replace("\n", " ")[:80])
            check("v3 行显示 UI 发布说明", "UI 发布：v3 说明" in v3_text, v3_text.replace("\n", " ")[:80])
            check("v2 行显示占位「—」", "—" in dialog.locator('[data-version="v2"]').inner_text())

            # 回滚确认弹窗：可选说明输入框 → 不填 → 自动「回滚至 v1」→ 新版本 v4
            dialog.locator('[data-version="v1"]').get_by_role("button", name="回滚").click()
            rb_dlg = page.get_by_role("dialog", name="回滚到此版本？")
            check("回滚确认弹窗出现", rb_dlg.count() == 1)
            rb_inp = rb_dlg.locator('[data-testid="run42c-rollback-note"]')
            check("回滚弹窗含可选说明输入框", rb_inp.count() == 1)
            rb_dlg.get_by_role("button", name="回滚并发布").click()
            try:
                page.wait_for_selector("text=已回滚到 v1 并发布为新版本 v4", timeout=10000)
                check("回滚成功 toast", True)
            except Exception:
                check("回滚成功 toast", False, "未出现回滚成功 toast")

            st, versions, _ = http(f"/api/flows/{flow_id}/versions", token=admin_token)
            vs = [v["version"] for v in versions]
            check("API 版本列表 v1..v4", vs == ["v1", "v2", "v3", "v4"], f"got={vs}")
            check("API v4 自动 note「回滚至 v1」", versions[3].get("note") == "回滚至 v1", str(versions[3])[:80])

            # 版本历史弹窗保持打开且列表已刷新：v4 行显示自动文案
            page.wait_for_selector('[data-version="v4"]', timeout=10000)
            v4_text = dialog.locator('[data-version="v4"]').inner_text()
            check("v4 行显示自动 note「回滚至 v1」", "回滚至 v1" in v4_text, v4_text.replace("\n", " ")[:80])

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        if flow_id is not None and admin_token:
            try:
                http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
            except Exception:
                pass
        _kill_ports()
        for pth in (db_path, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
