#!/usr/bin/env python3
"""Run46-E 冒烟：测试用例回归失败 → 站内通知（回归资产可感知）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5374/8124，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run46-E 验收，后端部分 pytest 已覆盖，此处补前端可观测断言）：
1) API 前置：建流程 F1 + 3 用例（1 过 2 败）→ run-all → 通知写入
   （kind=testcase_failed / title 含流程名 / body「失败 2/3」+ 失败用例名 / flow_id）；
   同流程二次 run-all 失败 → 1h 去重不新增；全绿流程 → 不通知；
   单用例失败 → 独立流程各写一条；unread-count?kind=testcase_failed 计数；
2) UI 通知中心：抽屉显示「用例回归失败」类型 tab + 通知条目（title/body）；
   点开通知 → 跳转该流程编辑器（/#/flows/:id，功能区「测试用例」入口出现）；
3) 类型开关（Run31-E localStorage 语义）：设置页关闭「用例回归失败」→ 新失败
   通知抽屉不显示（后端仍有，写链路不受前端开关影响）→ 类型 tab 隐藏 → 角标消失；
4) 全程 0 JS error；结束清理（删除冒烟流程 + 进程 + 临时库含 wal/shm）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run46_e_smoke.py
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
API_PORT = int(os.environ.get("E2E46E_API_PORT", "5374"))
WEB_PORT = int(os.environ.get("E2E46E_WEB_PORT", "8124"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run46E 回归失败站内通知冒烟"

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
GOOD_EXP = {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2}
BAD_EXP = {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}, {"a": 5, "b": 6}], "count": 3}


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run46e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d46e-preview.config.ts"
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
        env["DATASAIL_JWT_SECRET"] = f"run46e-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + API 前置：通知写入 / 去重 / 全绿不通知 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        def make_flow(name: str) -> tuple[int, str]:
            st, fl = http("/api/flows", "POST", {"name": name, "description": "", "dsl": BLANK_DSL}, admin_token)
            assert st == 201, f"建流程失败 {st}: {fl}"
            flow_ids.append(fl["id"])
            return fl["id"], fl["name"]

        def add_case(flow_id: int, name: str, expected: dict | None) -> None:
            st, c = http(f"/api/flows/{flow_id}/testcases", "POST", {"name": name, "params": {}, "expected": expected}, admin_token)
            assert st == 201, f"建用例失败 {st}: {c}"

        def failed_notices() -> list[dict]:
            st, items = http("/api/notifications?kind=testcase_failed", token=admin_token)
            assert st == 200
            return items["items"]

        # F1：1 过 2 败 → run-all 失败 2/3 → 通知 1 条
        f1_id, f1_name = make_flow(f"Run46E回归-主流程-{stamp}")
        add_case(f1_id, "通过用例", GOOD_EXP)
        add_case(f1_id, "失败用例A", BAD_EXP)
        add_case(f1_id, "失败用例B", BAD_EXP)
        st, rr = http(f"/api/flows/{f1_id}/testcases/run-all", "POST", {}, admin_token)
        check("F1 run-all 失败 2/3（API 汇总）", st == 200 and rr.get("failed") == 2 and rr.get("total") == 3, f"failed={rr.get('failed')}")
        n1 = failed_notices()
        body_ok = "失败 2/3" in n1[0]["body"] and "失败用例A" in n1[0]["body"] and "失败用例B" in n1[0]["body"]
        check("通知写入：kind=testcase_failed + title 含流程名 + body 失败 2/3 与用例名", len(n1) == 1 and n1[0]["kind"] == "testcase_failed" and f1_name in n1[0]["title"] and body_ok and n1[0]["flow_id"] == f1_id, n1[0]["body"] if n1 else "无")

        # 同流程二次 run-all 失败 → 1h 去重不新增
        st, rr = http(f"/api/flows/{f1_id}/testcases/run-all", "POST", {}, admin_token)
        check("同流程二次失败 → 1h 去重仍 1 条", st == 200 and rr.get("failed") == 2 and len(failed_notices()) == 1, f"count={len(failed_notices())}")

        # F2：全绿 → 不通知；后加失败用例单跑 → 各流程独立通知
        f2_id, f2_name = make_flow(f"Run46E全绿-{stamp}")
        add_case(f2_id, "全绿用例", GOOD_EXP)
        st, rr = http(f"/api/flows/{f2_id}/testcases/run-all", "POST", {}, admin_token)
        check("F2 全绿 run-all → 不通知", st == 200 and rr.get("failed") == 0 and len(failed_notices()) == 1, f"count={len(failed_notices())}")
        add_case(f2_id, "单跑失败", BAD_EXP)
        cid = 0
        st, cases = http(f"/api/flows/{f2_id}/testcases", token=admin_token)
        cid = next(c["id"] for c in cases if c["name"] == "单跑失败")
        st, sr = http(f"/api/testcases/{cid}/run", "POST", {}, admin_token)
        check("F2 单用例失败 → 通知写入（失败 1/1）", st == 200 and sr.get("pass") is False and len(failed_notices()) == 2 and "失败 1/1" in failed_notices()[0]["body"] and "单跑失败" in failed_notices()[0]["body"], f"count={len(failed_notices())}")
        st, uc = http("/api/notifications/unread-count?kind=testcase_failed", token=admin_token)
        check("unread-count?kind=testcase_failed = 2", st == 200 and uc.get("count") == 2, str(uc))

        # ---------- 2. UI：通知中心展示 + 点开跳转流程编辑器 ----------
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
            page.goto(BASE + "/#/dashboard")
            page.wait_for_selector("[data-testid=notification-bell]", timeout=15000)

            # 打开通知中心抽屉：类型 tab「用例回归失败」存在 + 通知条目展示
            page.locator("[data-testid=notification-bell]").click()
            page.wait_for_selector("[data-testid=notification-drawer]", timeout=8000)
            check("抽屉「用例回归失败」类型 tab 存在", page.locator("[data-testid=notification-tab-testcase_failed]").count() == 1)
            page.wait_for_selector("text=回归失败", timeout=8000)
            item_f1 = page.locator("[data-testid=notification-item]", has_text=f1_name)
            check("抽屉显示 F1 回归失败通知（title 含流程名 + body 失败 2/3）",
                  item_f1.count() >= 1 and "失败 2/3" in (item_f1.first.inner_text() or ""), (item_f1.first.inner_text() or "")[:120])

            # 点开 F1 通知 → 跳转该流程编辑器
            item_f1.first.click()
            page.wait_for_timeout(1500)
            check("点通知跳转流程编辑器（/#/flows/:id）", f"/#/flows/{f1_id}" in page.url, page.url)
            page.wait_for_selector("[data-testid=ribbon-testcases]", timeout=15000)
            check("流程编辑器功能区「测试用例」入口出现", True)

            # ---------- 3. 类型开关（Run31-E）：关闭「用例回归失败」→ 抽屉不显示、tab 隐藏、角标消失 ----------
            # 先再造一条失败通知（F3，独立流程避免 1h 去重吞掉）
            f3_id, f3_name = make_flow(f"Run46E开关验证-{stamp}")
            add_case(f3_id, "开关验证失败", BAD_EXP)
            st, rr = http(f"/api/flows/{f3_id}/testcases/run-all", "POST", {}, admin_token)
            check("F3 run-all 失败 → 后端通知 3 条", st == 200 and rr.get("failed") == 1 and len(failed_notices()) == 3, f"count={len(failed_notices())}")

            page.goto(BASE + "/#/settings")
            page.wait_for_selector("[data-testid=settings-tab-notify]", timeout=15000)
            page.locator("[data-testid=settings-tab-notify]").click()
            row = page.locator("[data-testid=run31e-notify-kind-testcase_failed]")
            row.wait_for(timeout=8000)
            sw = row.locator("[role=switch]")
            check("设置页「用例回归失败」开关默认开（aria-checked=true）", sw.get_attribute("aria-checked") == "true")
            sw.click()
            page.wait_for_timeout(600)
            check("关闭后开关 aria-checked=false", row.locator("[role=switch]").get_attribute("aria-checked") == "false")
            st, ls = http("/api/notifications?kind=testcase_failed", token=admin_token)
            check("后端写链路不受前端开关影响（仍有 3 条）", st == 200 and len(ls["items"]) == 3, f"count={len(ls['items'])}")

            # 抽屉：F3 通知不显示 + 类型 tab 隐藏 + 铃铛角标消失
            page.goto(BASE + "/#/dashboard")
            page.wait_for_selector("[data-testid=notification-bell]", timeout=15000)
            check("关闭类型后铃铛角标消失", page.locator("[data-testid=notification-badge]").count() == 0)
            page.locator("[data-testid=notification-bell]").click()
            page.wait_for_selector("[data-testid=notification-drawer]", timeout=8000)
            page.wait_for_timeout(800)
            check("关闭类型后抽屉不显示新通知（F3 不可见）", page.locator("[data-testid=notification-item]", has_text=f3_name).count() == 0)
            check("关闭类型后「用例回归失败」tab 隐藏", page.locator("[data-testid=notification-tab-testcase_failed]").count() == 0)
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)

            # 重新开启 → 恢复显示（F3 通知重新可见）
            page.goto(BASE + "/#/settings")
            page.wait_for_selector("[data-testid=settings-tab-notify]", timeout=15000)
            page.locator("[data-testid=settings-tab-notify]").click()
            page.wait_for_selector("[data-testid=run31e-notify-kind-testcase_failed]", timeout=8000)
            page.locator("[data-testid=run31e-notify-kind-testcase_failed] [role=switch]").click()
            page.wait_for_timeout(600)
            page.goto(BASE + "/#/dashboard")
            page.wait_for_selector("[data-testid=notification-bell]", timeout=15000)
            page.locator("[data-testid=notification-bell]").click()
            page.wait_for_selector("[data-testid=notification-drawer]", timeout=8000)
            page.wait_for_selector("[data-testid=notification-tab-testcase_failed]", timeout=8000)
            page.wait_for_selector(f"text={f3_name}", timeout=8000)
            check("重新开启后 F3 通知恢复显示 + 类型 tab 恢复", True)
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
