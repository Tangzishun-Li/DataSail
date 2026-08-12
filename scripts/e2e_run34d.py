#!/usr/bin/env python3
"""Run34-D E2E 冒烟：流程批量打标签/移除标签（FlowsPage 批量工具栏扩展）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口；被占用时退出码 2，绝不误杀其他进程），
结束后清理进程与临时文件。用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run34d.py

覆盖（验收标准逐条）：
1) API：POST /api/flows/batch-tags 三种 mode（add 合并去重 / remove 移除 / set 覆盖）
   + 越权/不存在跳过（skipped 带 reason）+ 审计落库（batch: true）；
2) UI：列表勾选 2 个流程 → 批量工具栏出现（未勾选时工具栏不出现 = 按钮不可用）；
   点「打标签」→ 弹窗输入「重要」→ 模式「添加」→ 确认 → toast 成功；
   两个流程卡片标签 chip「重要」出现，顶部标签筛选条含「重要」且点击可命中两流程；
3) UI：再次批量勾选 → 模式「移除」移除「重要」→ 断言两个流程标签消失；
4) O4 首登改密适配（must_change_password 清标志）；全程 0 JS 错误；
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
API_PORT = int(os.environ.get("E2E34D_API_PORT", "5300"))
WEB_PORT = int(os.environ.get("E2E34D_WEB_PORT", "8050"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run34D批量标签冒烟"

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
    db_path = Path(f"/tmp/datasail_run34d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d34d-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""
    flow_ids: dict[str, int] = {}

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
        env["DATASAIL_JWT_SECRET"] = f"run34d-{stamp}-secret-0123456789abcdef"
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

        # ---------- 2. API：创建 2 个无标签流程 ----------
        def mk(name: str) -> int:
            nonlocal token
            st, r = api("/api/flows", "POST", {"name": name, "dsl": BLANK_DSL}, token)
            assert st == 201, (st, r)
            return r["id"]

        flow_ids["A"] = mk("Run34D日报流程")
        flow_ids["B"] = mk("Run34D周报流程")
        flow_ids["C"] = mk("Run34D不动流程")
        st, r = api("/api/flows", token=token)
        check("API：列表 3 个流程且 tags 均空", st == 200 and len(r) == 3 and all(x["tags"] == [] for x in r), str(len(r)))

        # ---------- 3. API：batch-tags 三模式 + 跳过 + 审计（在 C 上操作，A/B 留给 UI 验证） ----------
        st, r = api("/api/flows/batch-tags", "POST", {"ids": [flow_ids["C"]], "tags": ["报表"], "mode": "add"}, token)
        check("API：add 模式 → updated=1", st == 200 and r == {"updated": 1, "skipped": []}, str(r))
        st, r = api(f"/api/flows/{flow_ids['C']}", token=token)
        check("API：C 标签为 报表", st == 200 and r["tags"] == ["报表"], str(r.get("tags")))
        # 重复 add 已存在 → updated=0；add 新标签合并去重
        st, r = api("/api/flows/batch-tags", "POST", {"ids": [flow_ids["C"]], "tags": ["报表"], "mode": "add"}, token)
        check("API：重复 add 已存在标签 → updated=0", st == 200 and r["updated"] == 0, str(r))
        st, r = api("/api/flows/batch-tags", "POST", {"ids": [flow_ids["C"]], "tags": ["重要", "重要"], "mode": "add"}, token)
        check("API：add 新标签合并去重（报表+重要）", st == 200 and r["updated"] == 1, str(r))
        # remove 移除指定标签
        st, r = api("/api/flows/batch-tags", "POST", {"ids": [flow_ids["C"]], "tags": ["报表"], "mode": "remove"}, token)
        st, r2 = api(f"/api/flows/{flow_ids['C']}", token=token)
        check("API：remove 移除指定标签", st == 200 and r["updated"] == 1 and r2["tags"] == ["重要"], str(r2.get("tags")))
        # set 整体覆盖（清空）
        st, r = api("/api/flows/batch-tags", "POST", {"ids": [flow_ids["C"]], "tags": [], "mode": "set"}, token)
        st, r2 = api(f"/api/flows/{flow_ids['C']}", token=token)
        check("API：set 空数组清空全部标签", st == 200 and r["updated"] == 1 and r2["tags"] == [], str(r2.get("tags")))

        # 越权/不存在跳过（普通用户打 admin 的流程 → forbidden；不存在 id → not_found）
        st, r = api("/api/users", "POST", {"username": "alice", "password": "pass123456", "is_admin": False}, token)
        assert st == 201, (st, r)
        st, alice_login = api("/api/auth/login", "POST", {"username": "alice", "password": "pass123456"})
        alice_token = alice_login.get("access_token", "")
        st, r = api("/api/flows/batch-tags", "POST", {"ids": [flow_ids["A"], 99999], "tags": ["重要"], "mode": "add"}, alice_token)
        check("API：越权 forbidden + 不存在 not_found 跳过", st == 200 and r["updated"] == 0 and sorted(r["skipped"], key=lambda s: s["id"]) == [
            {"id": flow_ids["A"], "reason": "forbidden"}, {"id": 99999, "reason": "not_found"},
        ], str(r))

        # 审计落库（batch: true + mode + 变更后 tags）
        st, r = api("/api/admin/audit-logs?page_size=50", token=token)
        tag_updates = [i for i in r.get("items", []) if (i.get("detail") or {}).get("batch") and (i.get("detail") or {}).get("mode") in ("add", "remove", "set")]
        check("API：审计落库 batch 标签操作 ≥4 条", st == 200 and len(tag_updates) >= 4, str(len(tag_updates)))

        # ---------- 4. UI：勾选批量 → 打标签「重要」→ 断言 chips + 筛选命中 ----------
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
            # 切到列表视图（flow-check-{id} 复选框仅列表视图存在；卡片视图为点击选中）
            page.evaluate("localStorage.setItem('datasail:flows_view', 'list')")
            page.goto(BASE + "/#/flows")
            page.wait_for_url("**/#/flows", timeout=10000)

            # 未勾选：批量工具栏不出现（打标签按钮不可用 = 无入口）
            page.locator(f'[data-testid="flow-open-{flow_ids["A"]}"]').wait_for(state="visible", timeout=10000)
            toolbar = page.locator('[data-testid="batch-toolbar"]')
            check("UI：未勾选任何流程时批量工具栏不出现", toolbar.count() == 0)

            # 勾选 A、B → 工具栏出现（打标签按钮在）
            page.locator(f'[data-testid="flow-check-{flow_ids["A"]}"]').check()
            page.locator(f'[data-testid="flow-check-{flow_ids["B"]}"]').check()
            toolbar.wait_for(state="visible", timeout=5000)
            check("UI：勾选 2 流程后批量工具栏出现", toolbar.is_visible())
            check("UI：工具栏含「打标签」按钮", toolbar.locator('[data-testid="batch-tag-btn"]').is_visible())

            # 打开打标签弹窗：输入「重要」→ 添加模式 → 确认
            page.click('[data-testid="batch-tag-btn"]')
            page.locator('[data-testid="batch-tag-modal"]').wait_for(state="visible", timeout=5000)
            inp = page.locator('[data-testid="batch-tag-input"]')
            inp.fill("重要")
            inp.press("Enter")
            page.locator('[data-testid="batch-tag-chip-重要"]').wait_for(state="visible", timeout=5000)
            check("UI：弹窗 chips 出现「重要」", page.locator('[data-testid="batch-tag-chip-重要"]').count() == 1)
            # 默认模式为添加（Segmented 选中态）
            page.click('[data-testid="batch-tag-confirm"]')
            # toast 成功（已添加标签「重要」…）
            page.wait_for_selector("text=已添加标签", timeout=8000)
            check("UI：toast 提示已添加标签", True)
            page.wait_for_timeout(800)

            # 断言：A/B 卡片标签 chip「重要」出现；C 无
            for key in ("A", "B"):
                tags = page.locator(f'[data-testid="flow-tags-{flow_ids[key]}"]')
                tags.wait_for(state="visible", timeout=5000)
                check(f"UI：流程 {key} 卡片显示「重要」chip", tags.locator('[data-tag="重要"]').count() == 1, tags.inner_text().strip())
            c_tags = page.locator(f'[data-testid="flow-tags-{flow_ids["C"]}"]')
            check("UI：未选中的 C 无「重要」chip", c_tags.locator('[data-tag="重要"]').count() == 0)

            # 标签筛选条：含「重要」→ 点击命中 A/B
            page.locator('[data-testid="flow-tag-filter-重要"]').wait_for(state="visible", timeout=5000)
            check("UI：筛选条聚合出「重要」", page.locator('[data-testid="flow-tag-filter-重要"]').count() == 1)
            page.click('[data-testid="flow-tag-filter-重要"]')
            page.locator(f'[data-testid="flow-open-{flow_ids["A"]}"]').wait_for(state="visible", timeout=5000)
            page.locator(f'[data-testid="flow-open-{flow_ids["B"]}"]').wait_for(state="visible", timeout=5000)
            page.locator(f'[data-testid="flow-open-{flow_ids["C"]}"]').wait_for(state="hidden", timeout=5000)
            check("UI：点「重要」筛选 → 仅 A/B 可见（可命中）", True)
            page.click('[data-testid="flow-tag-filter-all"]')

            # ---------- 5. UI：批量移除「重要」→ 标签消失 ----------
            page.locator(f'[data-testid="flow-check-{flow_ids["A"]}"]').check()
            page.locator(f'[data-testid="flow-check-{flow_ids["B"]}"]').check()
            page.click('[data-testid="batch-tag-btn"]')
            page.locator('[data-testid="batch-tag-modal"]').wait_for(state="visible", timeout=5000)
            # 既有标签快捷点选「重要」（或输入）→ 切到「移除」模式
            page.click('[data-testid="batch-tag-suggest-重要"]')
            page.locator('[data-testid="batch-tag-chip-重要"]').wait_for(state="visible", timeout=5000)
            page.click('[data-testid="batch-tag-mode-remove"]')
            page.click('[data-testid="batch-tag-confirm"]')
            page.wait_for_selector("text=已移除标签", timeout=8000)
            check("UI：toast 提示已移除标签", True)
            page.wait_for_timeout(800)

            for key in ("A", "B"):
                tags = page.locator(f'[data-testid="flow-tags-{flow_ids[key]}"]')
                n = tags.locator('[data-tag="重要"]').count()
                extra = tags.inner_text().strip() if n else ""  # 无标签时容器整体不渲染
                check(f"UI：流程 {key}「重要」chip 已消失", n == 0, extra)
            # 筛选条「重要」消失（无流程再含该标签；C 也未被打过）——先等列表刷新渲染
            page.wait_for_timeout(500)
            check("UI：筛选条「重要」消失", page.locator('[data-testid="flow-tag-filter-重要"]').count() == 0)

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

    print(f"\n{PREFIX}：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
