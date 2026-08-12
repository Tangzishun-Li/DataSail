#!/usr/bin/env python3
"""Run47-E 冒烟：测试用例批量管理——批量选择 → 删除 → 列表刷新（回归资产治理）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5375/8125，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run47-E 验收，后端部分 pytest 已覆盖，此处补前端可观测断言）：
1) API 前置：建流程 F1 + 5 用例 → batch-delete 3 条（含 1 不存在 id）→
   {deleted:2, skipped:[not_found]}，列表剩 3；审计 action=testcase_delete 落库
   （2 行 testcase + batch=True）；clear-all → {deleted:3}，审计汇总 1 行；
2) UI 用例抽屉：列表 5 行 + 行 checkbox + 全选 checkbox 存在；
   勾选 2 行 → 批量删除按钮出现「（2）」→ 点开 → 二次确认弹窗 → 确认 →
   列表刷新剩 3 行 + 选中清空；再全选 3 行 → 批量删除确认 → 列表剩 0 行
   （空态提示出现）；
3) UI 清空：重建 2 用例 → 点「清空全部」→ 二次确认弹窗 → 确认 → 列表空；
4) 全程 0 JS error；结束清理（删除冒烟流程 + 进程 + 临时库含 wal/shm）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run47_e_smoke.py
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
API_PORT = int(os.environ.get("E2E47E_API_PORT", "5375"))
WEB_PORT = int(os.environ.get("E2E47E_WEB_PORT", "8125"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run47E 测试用例批量管理冒烟"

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


BLANK_DSL = {
    "nodes": [
        {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]}},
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
    db_path = Path(f"/tmp/datasail_run47e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d47e-preview.config.ts"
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
        env["DATASAIL_JWT_SECRET"] = f"run47e-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + API 前置 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        def make_flow(name: str) -> int:
            st, fl = http("/api/flows", "POST", {"name": name, "description": "", "dsl": BLANK_DSL}, admin_token)
            assert st == 201, f"建流程失败 {st}: {fl}"
            flow_ids.append(fl["id"])
            return fl["id"]

        def add_case(flow_id: int, name: str) -> int:
            st, c = http(f"/api/flows/{flow_id}/testcases", "POST", {"name": name, "params": {}, "expected": None}, admin_token)
            assert st == 201, f"建用例失败 {st}: {c}"
            return c["id"]

        def list_cases(flow_id: int):
            st, rows = http(f"/api/flows/{flow_id}/testcases", token=admin_token)
            assert st == 200
            return rows

        # F1：5 用例 → batch-delete 3（含 1 不存在）→ 剩 3；审计落库；clear-all → 0
        f1 = make_flow(f"Run47E批量-主流程-{stamp}")
        ids = [add_case(f1, f"用例{i}") for i in range(1, 6)]
        st, bd = http(
            f"/api/flows/{f1}/testcases/batch-delete", "POST",
            {"ids": [ids[0], ids[1], 999999]}, admin_token,
        )
        check("batch-delete：deleted 2 + skipped 1（not_found）", st == 200 and bd.get("deleted") == 2 and bd.get("skipped") == [{"id": 999999, "reason": "not_found"}], str(bd))
        check("batch-delete 后列表剩 3", len(list_cases(f1)) == 3)
        st, al = http("/api/admin/audit-logs?action=testcase_delete&resource=testcase", token=admin_token)
        check("审计：testcase_delete ×2 落库（batch=True）", st == 200 and len(al["items"]) == 2 and all(i["detail"].get("batch") for i in al["items"]), f"count={len(al['items'])}")

        st, cd = http(f"/api/flows/{f1}/testcases", "DELETE", token=admin_token)
        check("clear-all：deleted 3", st == 200 and cd.get("deleted") == 3, str(cd))
        check("clear-all 后列表空", list_cases(f1) == [])
        st, al = http("/api/admin/audit-logs?action=testcase_delete&resource=flow", token=admin_token)
        check("审计：clear-all 汇总 1 行（clear_all=True）", st == 200 and len(al["items"]) == 1 and al["items"][0]["detail"].get("clear_all") is True, f"count={len(al['items'])}")

        # ---------- 2. UI：用例抽屉多选 → 批量删除 → 列表刷新 ----------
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

            # 重建 5 个用例供 UI 操作
            for i in range(1, 6):
                add_case(f1, f"UI用例{i}")

            page.goto(BASE + f"/#/flows/{f1}")
            page.wait_for_selector("[data-testid=ribbon-testcases]", timeout=15000)
            page.locator("[data-testid=ribbon-testcases]").click()
            page.wait_for_selector("text=测试用例集", timeout=8000)
            page.wait_for_timeout(600)
            check("抽屉列表 5 行 + 行 checkbox ×5 + 全选 checkbox", page.locator("tbody tr").count() == 5 and page.locator("input[data-testid^=testcases-check-]").count() == 5 and page.locator("[data-testid=testcases-select-all]").count() == 1)
            check("批量删除按钮初始禁用", page.locator("[data-testid=testcases-batch-delete-btn]").is_disabled())

            # 勾选 2 行 → 按钮出现「（2）」→ 确认弹窗 → 确认 → 列表剩 3
            page.locator("[data-testid=testcases-check-1]").check()
            page.locator("[data-testid=testcases-check-2]").check()
            page.wait_for_timeout(200)
            btn = page.locator("[data-testid=testcases-batch-delete-btn]")
            check("勾选 2 行后批量删除按钮启用且显示（2）", not btn.is_disabled() and "（2）" in btn.inner_text(), btn.inner_text())
            btn.click()
            page.wait_for_selector("text=批量删除测试用例", timeout=5000)
            check("批量删除二次确认弹窗出现", True)
            page.locator("button", has_text="删除").last.click()  # 弹窗确认按钮
            page.wait_for_timeout(1000)
            page.wait_for_selector("tbody tr", timeout=8000)
            check("批量删除确认后列表刷新剩 3 行", page.locator("tbody tr").count() == 3)
            check("删除后选中清空（批量删除按钮回到禁用）", page.locator("[data-testid=testcases-batch-delete-btn]").is_disabled())
            check("后端列表同步剩 3", len(list_cases(f1)) == 3)

            # 全选 3 行 → 批量删除 → 列表空（空态提示）
            page.locator("[data-testid=testcases-select-all]").check()
            page.wait_for_timeout(200)
            check("全选后批量删除按钮显示（3）", "（3）" in page.locator("[data-testid=testcases-batch-delete-btn]").inner_text())
            page.locator("[data-testid=testcases-batch-delete-btn]").click()
            page.wait_for_selector("text=批量删除测试用例", timeout=5000)
            page.locator("button", has_text="删除").last.click()
            page.wait_for_timeout(1000)
            page.wait_for_selector("text=还没有用例", timeout=8000)
            check("全选批量删除后列表空态出现", page.locator("text=还没有用例").count() >= 1)
            check("后端列表同步 0", list_cases(f1) == [])

            # ---------- 3. UI：清空全部（二次确认） ----------
            for i in range(1, 3):
                add_case(f1, f"重建{i}")
            # API 在抽屉背后加了用例：重开抽屉让列表刷新（模拟真实使用路径）
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
            page.locator("[data-testid=ribbon-testcases]").click()
            page.wait_for_selector("text=测试用例集", timeout=8000)
            page.wait_for_selector("tbody tr", timeout=8000)
            check("重开抽屉后列表 2 行（API 新加用例可见）", page.locator("tbody tr").count() == 2)
            page.locator("[data-testid=testcases-clear-all-btn]").click()
            page.wait_for_selector("text=清空全部测试用例", timeout=5000)
            check("清空全部二次确认弹窗出现", True)
            page.locator("button", has_text="清空").last.click()
            page.wait_for_timeout(1000)
            page.wait_for_selector("text=还没有用例", timeout=8000)
            check("清空确认后列表空态出现", page.locator("text=还没有用例").count() >= 1)
            check("后端清空同步 0", list_cases(f1) == [])
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 4. 清理冒烟数据 ----------
        for fid in flow_ids:
            st, _ = http(f"/api/flows/{fid}", "DELETE", token=admin_token)
            if st != 204:
                check(f"清理冒烟流程 {fid}", False, str(st))
        check(f"清理冒烟流程 {len(flow_ids)} 个", True)

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        for pth in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
