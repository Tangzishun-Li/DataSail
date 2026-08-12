#!/usr/bin/env python3
"""Run35-D E2E 冒烟：API Key 多流程白名单（flow_ids）——创建/列表展示/编辑。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口；被占用时退出码 2，绝不误杀其他进程），
结束后清理进程与临时文件。用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run35d.py

覆盖（验收标准逐条）：
1) API：flow_ids 创建 201 响应回显 + flow_id/flow_ids 互斥 422 + 列表响应带 flow_ids；
2) UI：创建多流程 Key——切「多选（白名单）」态 → MultiSelect 勾选 2 流程 → 提交
   → 成功横幅 + toast + 列表「白名单 流程名、流程名」chip；
3) UI：编辑——点行内「编辑」→ 弹回多选态且 2 流程已勾选 → 移除 1 个 → 保存
   → 列表 chip 更新为单流程名；
4) UI：旧单选态回归——切「单选（旧）」→ Select 选 1 流程 → 创建 → 列表显示「流程 #id」；
5) O4 首登改密适配（must_change_password 清标志）；全程 0 JS 错误；
   结束清理（删除进程、预览配置与隔离库）。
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
# 端口可用环境变量覆盖（并行冒烟时避开其他 worker 占用的 5300/8050）
API_PORT = int(os.environ.get("E2E35D_API_PORT", "5300"))
WEB_PORT = int(os.environ.get("E2E35D_WEB_PORT", "8050"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run35D多流程白名单冒烟"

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


BLANK_DSL = {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []}


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run35d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d35d-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""
    flow_ids: dict[str, int] = {}
    key_id = 0

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 全新后端 + vite preview ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run35d-{stamp}-secret-0123456789abcdef"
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

        # ---------- 2. API：建 3 个流程（供白名单选择） ----------
        def mk(name: str) -> int:
            nonlocal token
            st, r = api("/api/flows", "POST", {"name": name, "dsl": BLANK_DSL}, token)
            assert st == 201, (st, r)
            return r["id"]

        flow_ids["A"] = mk("Run35D日报流程")
        flow_ids["B"] = mk("Run35D周报流程")
        flow_ids["C"] = mk("Run35D不动流程")
        st, r = api("/api/flows", token=token)
        check("API：列表 3 个流程", st == 200 and len(r) == 3, str(len(r)))

        # ---------- 3. API：flow_ids 创建/互斥/列表响应 ----------
        st, r = api("/api/apikeys", "POST", {"name": "Run35D_API白名单", "flow_ids": [flow_ids["A"], flow_ids["B"]]}, token)
        check("API：flow_ids 创建 201 且响应回显白名单", st == 201 and r.get("flow_ids") == [flow_ids["A"], flow_ids["B"]] and r.get("flow_id") is None, str(r.get("flow_ids")))
        st, r = api("/api/apikeys", "POST", {"name": "Run35D_互斥", "flow_id": flow_ids["A"], "flow_ids": [flow_ids["B"]]}, token)
        check("API：flow_id 与 flow_ids 同传 → 422", st == 422 and "二选一" in str(r), str(r)[:80])
        st, r = api("/api/apikeys", token=token)
        check("API：列表响应带 flow_ids 字段", st == 200 and all("flow_ids" in x for x in r), str(len(r)))

        # ---------- 4. UI：创建多流程 Key → 列表展示 ----------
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

            page.goto(BASE + "/#/apikeys")
            page.wait_for_url("**/#/apikeys", timeout=10000)
            page.locator('[data-testid="run35d-scope-cell"]').wait_for(state="visible", timeout=10000)

            # 切「多选（白名单）」态 → MultiSelect 出现
            page.click('[data-testid="run35d-scope-mode"] button:has-text("多选")')
            page.wait_for_timeout(200)
            check("UI：多选态出现 MultiSelect 控件", page.locator('[data-testid="ds-multiselect"]').count() == 1)
            check("UI：多选态隐藏旧单选 Select", page.locator('[data-testid="ds-select"]').count() == 0)

            # 勾选 2 个流程（选项按钮含 #id 名称）
            page.click('[data-testid="ds-multiselect"]')
            for label in (f"#{flow_ids['A']} Run35D日报流程", f"#{flow_ids['B']} Run35D周报流程"):
                page.locator(f'[data-testid="ds-multiselect"] ~ div button:has-text("{label}")').first.click()
            # 关闭下拉（点页面其他处）
            page.locator('input[placeholder="Key 名称（必填）"]').click()
            page.wait_for_timeout(200)
            scope_text = page.locator('[data-testid="run35d-scope-cell"]').inner_text()
            check("UI：已选 2 流程 chip 出现", "Run35D日报流程" in scope_text and "Run35D周报流程" in scope_text, scope_text.replace("\n", " ")[:60])

            # 填名称提交
            page.locator('input[placeholder="Key 名称（必填）"]').fill("Run35D_UI多流程")
            page.click('button[type=submit]')
            page.wait_for_selector("text=Key 创建成功", timeout=10000)
            check("UI：创建成功横幅 + 明文 Key 出现", page.locator("text=Key 创建成功").count() >= 1)
            page.wait_for_timeout(800)

            # 列表展示：白名单 chip（含流程名）
            st, keys = api("/api/apikeys", token=token)
            assert st == 200, keys
            row = next((x for x in keys if x["name"] == "Run35D_UI多流程"), None)
            assert row, "UI 创建的 Key 未出现在列表"
            key_id = row["id"]
            check("API：UI 创建的 key flow_ids=[A,B]", row["flow_ids"] == [flow_ids["A"], flow_ids["B"]], str(row["flow_ids"]))
            chip = page.locator(f'[data-testid="apikey-scope-{key_id}"]')
            chip.wait_for(state="visible", timeout=5000)
            chip_text = chip.inner_text()
            check("UI：列表白名单 chip 显示流程名", "白名单" in chip_text and "Run35D日报流程" in chip_text and "Run35D周报流程" in chip_text, chip_text.replace("\n", " ")[:60])

            # ---------- 5. UI：编辑多流程 Key → 回填多选态 → 移除 1 个 → 保存 ----------
            row_el = page.locator("tr", has_text="Run35D_UI多流程").first
            row_el.locator("button:has-text('编辑')").click()
            page.wait_for_timeout(300)
            edit_scope = page.locator('[data-testid="run35d-scope-cell"]').inner_text()
            check("UI：编辑回填多选态且 2 流程已选", "Run35D日报流程" in edit_scope and "Run35D周报流程" in edit_scope, edit_scope.replace("\n", " ")[:60])
            # 移除周报流程（定位到对应 chip 内的 ×，避免误删第一个 chip）
            page.locator(f'[data-testid="ds-multiselect"] span:has-text("Run35D周报流程") button[title="移除"]').click()
            page.click('button[type=submit]')
            page.wait_for_selector("text=已更新 Key", timeout=10000)
            check("UI：编辑保存 toast", True)
            page.wait_for_timeout(800)
            st, keys = api("/api/apikeys", token=token)
            row = next((x for x in keys if x["id"] == key_id), None)
            check("API：编辑后白名单仅剩 A", row["flow_ids"] == [flow_ids["A"]], str(row.get("flow_ids")))
            chip_text = page.locator(f'[data-testid="apikey-scope-{key_id}"]').inner_text()
            check("UI：列表 chip 更新为单流程名", "Run35D日报流程" in chip_text and "Run35D周报流程" not in chip_text, chip_text.replace("\n", " ")[:60])

            # ---------- 6. UI：旧单选态回归 ----------
            page.click('[data-testid="run35d-scope-mode"] button:has-text("单选")')
            page.wait_for_timeout(200)
            check("UI：单选态恢复旧 Select", page.locator('[data-testid="ds-select"]').count() == 1)
            page.click('[data-testid="ds-select"]')
            page.locator(f'[data-testid="ds-select"] ~ div button:has-text("#{flow_ids["C"]} Run35D不动流程")').first.click()
            page.locator('input[placeholder="Key 名称（必填）"]').fill("Run35D_UI单选")
            page.click('button[type=submit]')
            page.wait_for_selector("text=Key 创建成功", timeout=10000)
            page.wait_for_timeout(800)
            st, keys = api("/api/apikeys", token=token)
            row = next((x for x in keys if x["name"] == "Run35D_UI单选"), None)
            assert row, "单选 Key 未出现在列表"
            check("API：单选 key flow_id=C 且 flow_ids 空", row["flow_id"] == flow_ids["C"] and row["flow_ids"] == [], f"{row.get('flow_id')}/{row.get('flow_ids')}")
            chip_text = page.locator(f'[data-testid="apikey-scope-{row["id"]}"]').inner_text()
            check("UI：单选 key 列表显示 流程 #id", f"流程 #{flow_ids['C']}" in chip_text, chip_text.replace("\n", " ")[:40])

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 未捕获异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()

    except AssertionError as e:
        print(f"  FAIL 断言中断：{e}")
        failed.append(f"assert:{e}")
    except Exception as e:  # noqa: BLE001
        print(f"  FAIL 异常：{type(e).__name__}: {e}")
        failed.append(f"exception:{type(e).__name__}")
    finally:
        # ---------- 清理：进程 + 预览配置 + 隔离库 ----------
        _kill_ports()
        for f in (preview_cfg, db_path):
            try:
                f.unlink()
            except FileNotFoundError:
                pass

    print(f"\n{PREFIX}：{len(passed)} 通过 / {len(failed)} 失败")
    if failed:
        for f in failed:
            print(f"  - {f}")
        sys.exit(1)
    print("ALL GREEN")


if __name__ == "__main__":
    main()
