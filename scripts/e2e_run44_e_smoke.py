#!/usr/bin/env python3
"""Run44-E 冒烟：流程标签管理（全量清单 / 重命名合并 / 全局删除）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5364/8114，仅动这两个端口），结束清理进程、临时库与预览配置。

覆盖（Run44-E 验收）：
1) API 前置：GET /api/flows/tags 聚合计数与排序；POST /tags/rename 替换 +
   new 已存在合并（聚合计数自然合并）；POST /tags/delete 全局移除；
   old/tag 不存在 → 404；未登录 → 401；普通用户作用域（只看自己/改他人 404）；
2) UI 管理弹窗：标签筛选条旁齿轮入口 → 弹窗列出全量标签（标签名 + 流程数）；
3) UI 重命名：行内输入 → 保存 → 弹窗清单刷新 + 关闭后筛选条与流程卡片标签同步；
4) UI 删除二次确认：点删除 → danger 确认弹窗 → 取消不删 → 再删确认 → 清单/筛选条同步；
5) 全程 0 JS 错误；结束清理（删除冒烟流程 + 进程 + 临时库）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run44_e_smoke.py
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
API_PORT = int(os.environ.get("E2E44E_API_PORT", "5364"))
WEB_PORT = int(os.environ.get("E2E44E_WEB_PORT", "8114"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run44E 标签管理冒烟"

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


BLANK_DSL = {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []}


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run44e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d44e-preview.config.ts"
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
        env["DATASAIL_JWT_SECRET"] = f"run44e-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 建带标签流程 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        def mk_flow(name: str, tags: list[str]) -> int:
            st, fl = http("/api/flows", "POST", {"name": name, "description": "", "dsl": BLANK_DSL, "tags": tags}, admin_token)
            assert st == 201, f"建流程失败 {st}: {fl}"
            return fl["id"]

        # 管理员流程：f1[订单,报表] f2[订单,订单表] f3[报表] → 聚合 订单:2 报表:2 订单表:1
        f1 = mk_flow(f"Run44E-FlowA-{stamp}", ["订单", "报表"])
        f2 = mk_flow(f"Run44E-FlowB-{stamp}", ["订单", "订单表"])
        f3 = mk_flow(f"Run44E-FlowC-{stamp}", ["报表"])
        flow_ids = [f1, f2, f3]
        check("API 建 3 个带标签流程 → 201", len(flow_ids) == 3, f"{flow_ids}")

        # 普通用户 alice：自己的流程带 [私有]（作用域断言用）
        st, u = http("/api/users", "POST", {"username": f"run44e-alice-{stamp}", "password": "pass123456", "is_admin": False}, admin_token)
        check("API 建普通用户 alice → 201", st == 201, str(st))
        _, alice_login = http("/api/auth/login", "POST", {"username": f"run44e-alice-{stamp}", "password": "pass123456"})
        alice_token = alice_login.get("access_token", "")
        assert alice_token, "alice 登录失败"
        st, af = http("/api/flows", "POST", {"name": f"Run44E-Alice-{stamp}", "description": "", "dsl": BLANK_DSL, "tags": ["私有"]}, alice_token)
        check("API alice 建带标签流程 → 201", st == 201, str(st))
        alice_flow = af.get("id", 0)
        flow_ids.append(alice_flow)

        # ---------- 2. API 前置断言：聚合 / 重命名合并 / 删除 / 404 / 401 / 作用域 ----------
        # 此时库里：f1[订单,报表] f2[订单,订单表] f3[报表] alice[私有]
        st, tags = http("/api/flows/tags", token=admin_token)
        check("API 聚合排序（报表2/订单2/私有1/订单表1，count 降序+同名序）",
              st == 200 and tags == [{"tag": "报表", "count": 2}, {"tag": "订单", "count": 2}, {"tag": "私有", "count": 1}, {"tag": "订单表", "count": 1}],
              str(tags))

        # 重命名合并：订单表 → 订单（f2 已含 订单 → 同流程去重，计数不增），聚合 报表2/订单2/私有1
        st, rn = http("/api/flows/tags/rename", "POST", {"old": "订单表", "new": "订单"}, admin_token)
        check("API 重命名合并 updated=1（f2 不含 old 者不计数）", st == 200 and rn.get("updated") == 1, str(rn))
        st, tags = http("/api/flows/tags", token=admin_token)
        check("API 重命名后聚合（报表:2 订单:2 私有:1，同名合并去重）",
              st == 200 and tags == [{"tag": "报表", "count": 2}, {"tag": "订单", "count": 2}, {"tag": "私有", "count": 1}], str(tags))
        st, fl2 = http(f"/api/flows/{f2}", token=admin_token)
        check("API 重命名后流程标签同步（f2=[订单]）", st == 200 and fl2.get("tags") == ["订单"], str(fl2.get("tags")))

        # 全局删除：报表 → f1/f3 移除，removed=2
        st, dl = http("/api/flows/tags/delete", "POST", {"tag": "报表"}, admin_token)
        check("API 全局删除 removed=2（f1/f3 受影响）", st == 200 and dl.get("removed") == 2, str(dl))
        st, tags = http("/api/flows/tags", token=admin_token)
        check("API 删除后聚合（仅 订单:2 + 私有:1）", st == 200 and tags == [{"tag": "订单", "count": 2}, {"tag": "私有", "count": 1}], str(tags))
        st, fl1 = http(f"/api/flows/{f1}", token=admin_token)
        check("API 删除后流程标签同步（f1=[订单]）", st == 200 and fl1.get("tags") == ["订单"], str(fl1.get("tags")))

        # 404：old/tag 不存在
        st, _ = http("/api/flows/tags/rename", "POST", {"old": "不存在的", "new": "x"}, admin_token)
        check("API 重命名不存在标签 → 404", st == 404, str(st))
        st, _ = http("/api/flows/tags/delete", "POST", {"tag": "不存在的"}, admin_token)
        check("API 删除不存在标签 → 404", st == 404, str(st))
        # 401：未登录
        st, _ = http("/api/flows/tags")
        check("API 未登录聚合 → 401", st == 401, str(st))

        # 作用域：alice 只看自己的；改他人（订单）→ 404
        st, tags = http("/api/flows/tags", token=alice_token)
        check("API alice 聚合只看自己的（私有:1）", st == 200 and tags == [{"tag": "私有", "count": 1}], str(tags))
        st, _ = http("/api/flows/tags/rename", "POST", {"old": "订单", "new": "x"}, alice_token)
        check("API alice 重命名他人标签 → 404（作用域外）", st == 404, str(st))
        st, _ = http("/api/flows/tags/delete", "POST", {"tag": "订单"}, alice_token)
        check("API alice 删除他人标签 → 404（作用域外）", st == 404, str(st))

        # ---------- 3. UI：齿轮入口 → 管理弹窗列表 → 重命名同步 → 删除二次确认 ----------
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
            page.goto(BASE + "/#/flows")
            page.wait_for_selector("[data-testid=flow-tag-filter-bar]", timeout=10000)
            check("UI 标签筛选条出现（含齿轮入口）", page.locator("[data-testid=tag-manage-btn]").count() == 1)
            # 筛选条 chips：订单(2) 与 私有(1)（管理员全量）
            check("UI 筛选条 chips（订单/私有）",
                  page.locator("[data-testid=flow-tag-filter-订单]").count() == 1
                  and page.locator("[data-testid=flow-tag-filter-私有]").count() == 1)

            # 打开管理弹窗：全量清单（标签名 + 流程数）——等行渲染完（异步拉清单）再断言
            page.locator("[data-testid=tag-manage-btn]").click()
            page.wait_for_selector("[data-testid=tag-manage-modal]", timeout=6000)
            page.wait_for_selector("[data-testid=tag-manage-row-订单]", timeout=6000)
            row_dd = page.locator("[data-testid=tag-manage-row-订单]")
            row_priv = page.locator("[data-testid=tag-manage-row-私有]")
            check("UI 管理弹窗列出全量标签（订单/私有 行）",
                  row_dd.count() == 1 and row_priv.count() == 1)
            check("UI 行内流程数（订单:2 个流程 / 私有:1 个流程）",
                  "2 个流程" in row_dd.inner_text() and "1 个流程" in row_priv.inner_text(),
                  f"订单行={row_dd.inner_text()!r} 私有行={row_priv.inner_text()!r}")

            # 重命名：订单 → 订单表（行内输入 + 保存）
            page.locator("[data-testid=tag-manage-rename-订单]").click()
            page.wait_for_selector("[data-testid=tag-manage-rename-input]", timeout=4000)
            page.locator("[data-testid=tag-manage-rename-input]").fill("订单表")
            page.locator("[data-testid=tag-manage-rename-confirm]").click()
            page.wait_for_selector("[data-testid=tag-manage-row-订单表]", timeout=6000)
            check("UI 重命名后弹窗清单刷新（订单表 行出现、订单 行消失）",
                  page.locator("[data-testid=tag-manage-row-订单表]").count() == 1
                  and page.locator("[data-testid=tag-manage-row-订单]").count() == 0)
            check("UI 重命名后合并计数（订单表:2 个流程）",
                  "2 个流程" in page.locator("[data-testid=tag-manage-row-订单表]").inner_text())

            # 关闭弹窗 → 筛选条与流程卡片标签同步（f1/f2 卡片显示 订单表）
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=tag-manage-modal]", state="detached", timeout=5000)
            check("UI Esc 关闭管理弹窗", True)
            check("UI 重命名后筛选条 chips 同步（订单表 出现、订单 消失）",
                  page.locator("[data-testid=flow-tag-filter-订单表]").count() == 1
                  and page.locator("[data-testid=flow-tag-filter-订单]").count() == 0)
            check("UI 重命名后流程卡片标签同步（f1 卡片含 订单表）",
                  page.locator(f"[data-testid=flow-tags-{f1}] [data-tag=订单表]").count() == 1)

            # 删除二次确认：点删除 → danger 确认弹窗 → 取消不删 → 再删确认
            page.locator("[data-testid=tag-manage-btn]").click()
            page.wait_for_selector("[data-testid=tag-manage-modal]", timeout=6000)
            page.locator("[data-testid=tag-manage-delete-私有]").click()
            confirm_dlg = page.locator('[role=dialog][aria-label="删除标签"]')
            page.wait_for_selector('[role=dialog][aria-label="删除标签"]', timeout=4000)
            check("UI 删除二次确认弹窗出现（danger）", confirm_dlg.count() == 1)
            # 取消路径：弹窗关闭、行仍在
            confirm_dlg.locator("button", has_text="取消").click()
            page.wait_for_selector('[role=dialog][aria-label="删除标签"]', state="detached", timeout=4000)
            check("UI 确认弹窗取消 → 标签仍在（未删除）",
                  page.locator("[data-testid=tag-manage-row-私有]").count() == 1)
            # 确认路径：再次删除 → 确认 → 行消失
            page.locator("[data-testid=tag-manage-delete-私有]").click()
            page.wait_for_selector('[role=dialog][aria-label="删除标签"]', timeout=4000)
            confirm_dlg = page.locator('[role=dialog][aria-label="删除标签"]')
            confirm_dlg.locator("button", has_text="删除").click()
            page.wait_for_selector("[data-testid=tag-manage-row-私有]", state="detached", timeout=6000)
            check("UI 确认删除 → 清单刷新（私有 行消失）", True)
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=tag-manage-modal]", state="detached", timeout=5000)
            check("UI 删除后筛选条同步（私有 chip 消失）",
                  page.locator("[data-testid=flow-tag-filter-私有]").count() == 0)
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 4. 清理冒烟数据 ----------
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
        check("清理冒烟流程 %d 个" % len(flow_ids), True)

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
