#!/usr/bin/env python3
"""Run31-D E2E 冒烟：流程标签（创建携带 / 列表 chips / 顶部标签筛选条 / 编辑器编辑）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口；被占用时退出码 2，绝不误杀其他进程），
结束后清理进程与临时文件。用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run31d.py

覆盖（验收标准逐条，断言 ≥20）：
1) API：创建带 tags 的流程 → 响应/列表透出；重复+空白标签规范化去重；
2) API：/api/flows?tag= 单值单选 + 多值 AND（?tag=a&tag=b 需同时包含）；
3) UI：流程卡片显示标签 chips（flow-tags-{id} 内 data-tag）；
4) UI：顶部标签筛选条（含「全部」）从可见流程聚合；点标签 → 列表只剩对应流程；
   多选 AND 叠加；「全部」恢复；
5) UI：编辑器「文件」功能区标签编辑——chips 展示、× 删除、回车添加、去重；
   保存后回列表 → 卡片 chip 更新、筛选条聚合同步；
6) O4 首登改密适配（must_change_password 清标志）；全程 0 JS 错误；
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
API_PORT = int(os.environ.get("E2E31D_API_PORT", "5300"))
WEB_PORT = int(os.environ.get("E2E31D_WEB_PORT", "8050"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run31D流程标签冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    # 中文标签等非 ASCII 需百分号编码（urllib 不自动编码 path/query）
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
    """清理本脚本自起的进程组；兜底扫端口（启动前已确认空闲，残留只可能是本脚本孤儿）。"""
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
    db_path = Path(f"/tmp/datasail_run31d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d31d-preview.config.ts"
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
        env["DATASAIL_JWT_SECRET"] = f"run31d-{stamp}-secret-0123456789abcdef"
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

        # ---------- 2. API：创建带标签流程 + 规范化去重 ----------
        def mk(name: str, tags: list[str]) -> int:
            nonlocal token
            st, r = api("/api/flows", "POST", {"name": name, "dsl": BLANK_DSL, "tags": tags}, token)
            assert st == 201, (st, r)
            return r["id"]

        flow_ids["A"] = mk("Run31D报表流程", ["报表"])
        flow_ids["B"] = mk("Run31D订单流程", ["订单"])
        flow_ids["C"] = mk("Run31D综合流程", ["报表", "订单"])
        flow_ids["D"] = mk("Run31D去重流程", ["报表", "报表", " 报表 ", ""])
        st, r = api(f"/api/flows/{flow_ids['D']}", token=token)
        check("API：重复/空白标签规范化去重（保序）", st == 200 and r["tags"] == ["报表"], str(r.get("tags")))
        st, r = api(f"/api/flows/{flow_ids['C']}", token=token)
        check("API：多标签流程响应透出 tags", st == 200 and r["tags"] == ["报表", "订单"], str(r.get("tags")))
        st, r = api("/api/flows", token=token)
        check("API：列表透出 tags（4 个流程）", st == 200 and len(r) == 4 and all("tags" in x for x in r), str(len(r)))

        # ---------- 3. API：?tag= 单值单选 + 多值 AND ----------
        st, r = api("/api/flows?tag=报表", token=token)
        got = {x["name"] for x in r}
        check("API：?tag=报表 单选命中 A/C/D", st == 200 and got == {"Run31D报表流程", "Run31D综合流程", "Run31D去重流程"}, str(sorted(got)))
        st, r = api("/api/flows?tag=订单", token=token)
        got = {x["name"] for x in r}
        check("API：?tag=订单 单选命中 B/C", st == 200 and got == {"Run31D订单流程", "Run31D综合流程"}, str(sorted(got)))
        st, r = api("/api/flows?tag=报表&tag=订单", token=token)
        got = {x["name"] for x in r}
        check("API：?tag=报表&tag=订单 多值 AND 仅 C", st == 200 and got == {"Run31D综合流程"}, str(sorted(got)))
        st, r = api("/api/flows?tag=不存在", token=token)
        check("API：不存在的标签 → 空列表", st == 200 and r == [], str(r))

        # ---------- 4. UI：卡片 chips + 顶部标签筛选条 ----------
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
            page.goto(BASE + "/#/flows")
            page.wait_for_url("**/#/flows", timeout=10000)

            # 卡片与 chips 渲染
            for key in ("A", "B", "C", "D"):
                page.locator(f'[data-testid="flow-card-{flow_ids[key]}"]').wait_for(state="visible", timeout=10000)
            a_tags = page.locator(f'[data-testid="flow-tags-{flow_ids["A"]}"]')
            check("UI：卡片 A 显示标签 chip 报表", a_tags.locator('[data-tag="报表"]').count() == 1, a_tags.inner_text().strip())
            b_tags = page.locator(f'[data-testid="flow-tags-{flow_ids["B"]}"]')
            check("UI：卡片 B 显示标签 chip 订单", b_tags.locator('[data-tag="订单"]').count() == 1, b_tags.inner_text().strip())
            d_tags = page.locator(f'[data-testid="flow-tags-{flow_ids["D"]}"]')
            check("UI：卡片 D 去重后仅一个 报表 chip", d_tags.locator('[data-tag="报表"]').count() == 1, d_tags.inner_text().strip())

            # 标签筛选条：全部 + 报表 + 订单（从可见流程聚合）
            bar = page.locator('[data-testid="flow-tag-filter-bar"]')
            bar.wait_for(state="visible", timeout=10000)
            check("UI：筛选条含「全部」", page.locator('[data-testid="flow-tag-filter-all"]').count() == 1)
            check("UI：筛选条含 报表/订单 chips", bar.locator('[data-testid="flow-tag-filter-报表"]').count() == 1 and bar.locator('[data-testid="flow-tag-filter-订单"]').count() == 1)

            # 点「报表」→ A/C/D 可见，B 消失
            page.click('[data-testid="flow-tag-filter-报表"]')
            page.locator(f'[data-testid="flow-card-{flow_ids["A"]}"]').wait_for(state="visible", timeout=5000)
            page.locator(f'[data-testid="flow-card-{flow_ids["C"]}"]').wait_for(state="visible", timeout=5000)
            page.locator(f'[data-testid="flow-card-{flow_ids["B"]}"]').wait_for(state="hidden", timeout=5000)
            check("UI：点「报表」→ 列表只剩带报表的流程", True)
            check("UI：筛选条「报表」进入选中态", page.locator('[data-testid="flow-tag-filter-报表"]').get_attribute("aria-pressed") == "true")

            # 再点「订单」（多选 AND）→ 仅 C
            page.click('[data-testid="flow-tag-filter-订单"]')
            page.locator(f'[data-testid="flow-card-{flow_ids["C"]}"]').wait_for(state="visible", timeout=5000)
            page.locator(f'[data-testid="flow-card-{flow_ids["A"]}"]').wait_for(state="hidden", timeout=5000)
            page.locator(f'[data-testid="flow-card-{flow_ids["D"]}"]').wait_for(state="hidden", timeout=5000)
            check("UI：报表+订单 多选 AND → 仅综合流程", True)

            # 「全部」恢复
            page.click('[data-testid="flow-tag-filter-all"]')
            for key in ("A", "B", "C", "D"):
                page.locator(f'[data-testid="flow-card-{flow_ids[key]}"]').wait_for(state="visible", timeout=5000)
            check("UI：点「全部」恢复 4 个流程", True)

            # ---------- 5. UI：编辑器「文件」功能区编辑标签（删除 + 回车添加 + 去重） ----------
            page.locator(f'[data-testid="flow-card-{flow_ids["A"]}"]').click()
            page.wait_for_url(f"**/#/flows/{flow_ids['A']}", timeout=10000)
            # 默认功能区 tab 是「运行」，切到「文件」后才出现标签组
            page.click('button:has-text("文件")', timeout=10000)
            page.wait_for_selector('[data-testid="editor-tags"]', timeout=10000)
            chip = page.locator('[data-testid="editor-tag-报表"]')
            chip.wait_for(state="visible", timeout=5000)
            check("UI：编辑器标签组展示既有 chip 报表", chip.count() == 1)
            # × 删除
            page.click('[data-testid="editor-tag-报表"] button[aria-label="删除标签 报表"]')
            page.locator('[data-testid="editor-tag-报表"]').wait_for(state="hidden", timeout=5000)
            check("UI：× 删除后 chip 消失", True)
            # 回车添加 + 去重（输入两次同值只出现一个）
            inp = page.locator('[data-testid="editor-tag-input"]')
            inp.fill("日志")
            inp.press("Enter")
            page.locator('[data-testid="editor-tag-日志"]').wait_for(state="visible", timeout=5000)
            inp.fill("日志")
            inp.press("Enter")
            check("UI：回车添加 chip 日志", page.locator('[data-testid="editor-tag-日志"]').count() == 1, str(page.locator('[data-testid="editor-tag-日志"]').count()))
            # 逗号一次加两个（不再加 报表——保持「删除后不复活」断言成立）
            inp.fill("审计,生产")
            inp.press("Enter")
            page.locator('[data-testid="editor-tag-审计"]').wait_for(state="visible", timeout=5000)
            check("UI：逗号分隔一次添加 审计/生产", page.locator('[data-testid="editor-tag-审计"]').count() == 1 and page.locator('[data-testid="editor-tag-生产"]').count() == 1)
            # 保存
            page.click('button[title^="保存"]')
            page.wait_for_selector("text=已保存", timeout=8000)
            check("UI：保存成功（已保存 toast/徽标）", True)

            # 回列表：卡片 A 的 chips 更新（报表没了、日志在），筛选条同步聚合
            page.click('button:has-text("返回")')
            page.wait_for_url("**/#/flows", timeout=10000)
            page.locator(f'[data-testid="flow-card-{flow_ids["A"]}"]').wait_for(state="visible", timeout=10000)
            a_tags = page.locator(f'[data-testid="flow-tags-{flow_ids["A"]}"]')
            check("UI：保存后卡片 A 无 报表 chip", a_tags.locator('[data-tag="报表"]').count() == 0, a_tags.inner_text().strip())
            check("UI：保存后卡片 A 有 日志 chip", a_tags.locator('[data-tag="日志"]').count() == 1, a_tags.inner_text().strip())
            check("UI：保存后卡片 A 有 生产 chip", a_tags.locator('[data-tag="生产"]').count() == 1, a_tags.inner_text().strip())
            page.locator('[data-testid="flow-tag-filter-日志"]').wait_for(state="visible", timeout=5000)
            page.locator('[data-testid="flow-tag-filter-报表"]').wait_for(state="visible", timeout=5000)
            check("UI：筛选条聚合同步（日志新出现、报表仍在）", True)
            # 点「日志」→ 仅 A
            page.click('[data-testid="flow-tag-filter-日志"]')
            page.locator(f'[data-testid="flow-card-{flow_ids["A"]}"]').wait_for(state="visible", timeout=5000)
            page.locator(f'[data-testid="flow-card-{flow_ids["C"]}"]').wait_for(state="hidden", timeout=5000)
            check("UI：点「日志」→ 仅报表流程 A", True)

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
