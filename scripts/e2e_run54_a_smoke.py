#!/usr/bin/env python3
"""Run54-A E2E 冒烟：测试用例列表「搜索 + 结果筛选」——名称搜索（防抖/大小写不敏感）+ 通过/失败/从未跑过筛选。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5381/8131，可用环境变量 E2E54A_API_PORT / E2E54A_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run54_a_smoke.py

覆盖（对照验收清单，断言 24）：
1) API 层准备：建流程 + 5 个用例（2 通过 / 1 失败 / 2 从未跑过，run 接口落 last_pass）；
2) UI 层（TestCasesDialog）：
   - 搜索：大小写不敏感子串过滤（order→3 行、user→2 行），计数「筛选出 N / 共 M」；
   - Esc（有词只清搜索不关弹窗）/ × 清空复原；
   - 结果筛选 tab：全部 5 / 通过 2 / 失败 1 / 从未跑过 2；
   - 搜索 + 筛选 AND 叠加（订单+通过→1 行）；
   - 无命中空态「清除搜索与筛选」一键恢复全量；
   - 重开弹窗恢复全量（搜索空 / 筛选全部 / 5 行）；
   - 筛选态全选只选可见行；切 tab 后选中集裁剪（被过滤行自动取消选中）；
   - 筛选态批量删除只删可见选中行（用户 2 行删掉，订单 3 行保留，API 复核）；
3) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、
   preview 配置）。

服务自管模式照 scripts/e2e_run53_a_smoke.py（同端口约定 5381/8131）。
"""
from __future__ import annotations

import json
import os
import select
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
API_PORT = int(os.environ.get("E2E54A_API_PORT", "5381"))
WEB_PORT = int(os.environ.get("E2E54A_WEB_PORT", "8131"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run54A搜索筛选冒烟"
FLOW_NAME_PREFIX = "Run54A流程"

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


def wait_for(page, sel: str, timeout: float = 15.0) -> bool:
    """轮询等待选择器出现（React 状态更新后 DOM 重渲染）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if page.locator(sel).count() > 0:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def wait_visible_rows(page, n: int, timeout: float = 15.0) -> bool:
    """等待列表可见行数（行 checkbox testid）稳定为 n（防抖 + 渲染）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if page.locator('[data-testid^="testcases-check-"]').count() == n:
                return True
        except Exception:
            pass
        time.sleep(0.15)
    return False


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    db_path = Path("/tmp/datasail_run54_a.db")  # 隔离库（任务约定固定名）
    preview_cfg = ROOT / "frontend" / "d54a-preview.config.ts"
    flow_id: int | None = None

    try:
        # ---------- 0b. 临时 preview 配置 + 建库 ----------
        for p in (db_path,):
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
        env["DATASAIL_JWT_SECRET"] = "run54a-secret-0123456789abcdef"
        backend_log: list[str] = []
        frontend_log: list[str] = []

        def _spawn(cmd, cwd):
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            _our_pgids.append(proc.pid)
            return proc

        backend_proc = _spawn(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
            ROOT / "backend",
        )
        frontend_proc = _spawn(
            ["npx", "vite", "preview", "--config", preview_cfg.name],
            ROOT / "frontend",
        )
        time.sleep(6)
        if backend_proc.poll() is not None:
            print(f"[dbg] backend exited rc={backend_proc.returncode} early", flush=True)
            r, _, _ = select.select([backend_proc.stdout], [], [], 2) if backend_proc.stdout else (None, None, None)
            if r:
                print("[dbg] backend stderr:", os.read(backend_proc.stdout.fileno(), 65536).decode("utf-8", "replace")[:3000], flush=True)
        ready = _wait_ready()
        for log, proc in ((backend_log, backend_proc), (frontend_log, frontend_proc)):
            if proc.stdout is None:
                continue
            try:
                r, _, _ = select.select([proc.stdout], [], [], 2)
                if r:
                    log.append(os.read(proc.stdout.fileno(), 65536).decode("utf-8", "replace"))
            except Exception:
                pass
        check("自管服务就绪（后端 %d + 前端 %d）" % (API_PORT, WEB_PORT), ready, f"db={db_path.name}")
        if not ready:
            print("  [backend log]", " | ".join(backend_log)[-1500:])
            print("  [frontend log]", " | ".join(frontend_log)[-1500:])

        # ---------- 1. 管理员登录 + 建流程 + 5 个用例（2 通过 / 1 失败 / 2 从未跑过） ----------
        admin = admin_login()
        check("管理员登录成功（O4 首登改密适配）", True)

        st, fl = api(
            "/api/flows", "POST",
            {"name": f"{FLOW_NAME_PREFIX}-{int(time.time())}", "description": "", "dsl": {
                "nodes": [
                    {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]}},
                    {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
                ],
                "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
            }},
            admin,
        )
        check("API 建流程（常量 2 行 → 输出）", st == 201 and fl.get("id"), f"status={st}")
        flow_id = fl.get("id")

        # 用例命名含英文段，顺带覆盖搜索大小写不敏感断言
        rows2 = {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2}
        cases = [
            ("订单-ORDER-全量", rows2),      # run → 通过
            ("订单-ORDER-筛选", {"records": [{"a": 1, "b": 99}, {"a": 3, "b": 4}], "count": 2}),  # run → 失败
            ("订单-ORDER-导出", rows2),      # 不跑 → 从未
            ("用户-USER-统计", rows2),       # run → 通过
            ("用户-USER-明细", rows2),       # 不跑 → 从未
        ]
        ids: dict[str, int] = {}
        all_ok = True
        for cname, expected in cases:
            st, c = api(
                f"/api/flows/{flow_id}/testcases", "POST",
                {"name": cname, "params": {}, "expected": expected},
                admin,
            )
            if st != 201 or not c.get("id"):
                all_ok = False
            ids[cname] = c.get("id")
        check("API 存 5 个用例", all_ok and len(ids) == 5, f"ids={len(ids)}")

        # 落 last_pass：订单-全量 / 用户-统计 通过；订单-筛选 失败；其余不跑
        st, r1 = api(f"/api/testcases/{ids['订单-ORDER-全量']}/run", "POST", token=admin)
        st, r2 = api(f"/api/testcases/{ids['订单-ORDER-筛选']}/run", "POST", token=admin)
        st, r4 = api(f"/api/testcases/{ids['用户-USER-统计']}/run", "POST", token=admin)
        check(
            "API 落 last_pass（2 通过 / 1 失败 / 2 从未跑过）",
            r1.get("pass") is True and r2.get("pass") is False and r4.get("pass") is True,
            f"pass={r1.get('pass')}/{r2.get('pass')}/{r4.get('pass')}",
        )
        st, lst = api(f"/api/flows/{flow_id}/testcases", token=admin)
        states = {c["name"]: c.get("last_pass") for c in lst}
        check(
            "API 复核 last_pass 分布",
            states.get("订单-ORDER-全量") is True
            and states.get("订单-ORDER-筛选") is False
            and states.get("订单-ORDER-导出") is None
            and states.get("用户-USER-统计") is True
            and states.get("用户-USER-明细") is None,
            f"states={states}",
        )

        # ---------- 2. UI 层：搜索 / 筛选 / 叠加 / 复原 / 批量删除 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.set_default_timeout(60000)
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.add_init_script(f"localStorage.setItem('datasail_token', {json.dumps(admin)})")
            page.goto(BASE + f"/#/flows/{flow_id}", timeout=120000)
            page.wait_for_selector('[data-testid="ribbon-testcases"]', timeout=60000)
            page.locator('[data-testid="ribbon-testcases"]').first.click()
            ok_panel = wait_visible_rows(page, 5, timeout=20)
            check("UI：用例面板打开（全量 5 行可见）", ok_panel)
            check("UI：初始无筛选计数（非筛选态）", page.locator("[data-testid=testcases-filter-count]").count() == 0)

            # --- 2a. 搜索：大小写不敏感 + 防抖后行数正确 + 计数 ---
            page.locator("[data-testid=testcases-search]").fill("order")
            ok3 = wait_visible_rows(page, 3, timeout=10)
            cnt = page.locator("[data-testid=testcases-filter-count]").inner_text() if page.locator("[data-testid=testcases-filter-count]").count() else ""
            check("UI：搜索 order（大小写不敏感）→ 3 行", ok3, f"rows=3 count={cnt!r}")
            check("UI：筛选计数文案「筛选出 3 / 共 5 个」", "筛选出 3 / 共 5 个" in cnt, f"count={cnt!r}")

            # --- 2b. Esc（有词只清搜索，不关弹窗）→ 复原 ---
            page.keyboard.press("Escape")
            ok5 = wait_visible_rows(page, 5, timeout=10)
            search_val = page.locator("[data-testid=testcases-search]").input_value() if page.locator("[data-testid=testcases-search]").count() else "GONE"
            check("UI：Esc 清空搜索 → 5 行复原且弹窗未关", ok5 and search_val == "", f"search={search_val!r}")

            # --- 2c. × 清空搜索 → 复原 ---
            page.locator("[data-testid=testcases-search]").fill("订单")
            ok3b = wait_visible_rows(page, 3, timeout=10)
            page.locator("[data-testid=testcases-search-clear]").click()
            ok5b = wait_visible_rows(page, 5, timeout=10)
            check("UI：× 清空搜索 → 5 行复原", ok3b and ok5b)

            # --- 2d. 结果筛选 tab：各自命中正确子集 ---
            page.locator("[data-testid=testcases-filter-passed]").click()
            ok2 = wait_visible_rows(page, 2, timeout=10)
            page.locator("[data-testid=testcases-filter-failed]").click()
            ok1 = wait_visible_rows(page, 1, timeout=10)
            page.locator("[data-testid=testcases-filter-never]").click()
            ok2n = wait_visible_rows(page, 2, timeout=10)
            page.locator("[data-testid=testcases-filter-all]").click()
            ok5c = wait_visible_rows(page, 5, timeout=10)
            check(
                "UI：筛选 tab 各自命中（通过2 / 失败1 / 从未2 / 全部5）",
                ok2 and ok1 and ok2n and ok5c,
                f"passed={ok2} failed={ok1} never={ok2n} all={ok5c}",
            )

            # --- 2e. 搜索 + 筛选 AND 叠加（订单 + 通过 → 1 行） ---
            page.locator("[data-testid=testcases-filter-passed]").click()
            page.locator("[data-testid=testcases-search]").fill("订单")
            ok1x = wait_visible_rows(page, 1, timeout=10)
            cnt2 = page.locator("[data-testid=testcases-filter-count]").inner_text() if page.locator("[data-testid=testcases-filter-count]").count() else ""
            check("UI：搜索+筛选 AND 叠加（订单+通过 → 1 行）", ok1x, f"count={cnt2!r}")
            page.locator("[data-testid=testcases-search-clear]").click()
            page.locator("[data-testid=testcases-filter-all]").click()
            wait_visible_rows(page, 5, timeout=10)

            # --- 2f. 无命中空态「清除搜索与筛选」一键恢复全量 ---
            page.locator("[data-testid=testcases-search]").fill("不存在的词zzz")
            ok_empty = wait_for(page, "[data-testid=testcases-search-empty]", timeout=10)
            empty_txt = page.locator("[data-testid=testcases-search-empty]").inner_text() if ok_empty else ""
            check("UI：无命中空态出现（含提示）", ok_empty and "没有匹配的用例" in empty_txt, f"txt={empty_txt[:60]!r}")
            page.locator("[data-testid=testcases-search-clear-all]").click()
            ok_restore = wait_visible_rows(page, 5, timeout=10)
            check(
                "UI：空态按钮清除搜索与筛选 → 全量 5 行 + tab 回全部",
                ok_restore and page.locator("[data-testid=testcases-filter-all]").get_attribute("aria-pressed") == "true",
            )

            # --- 2g. 重开弹窗恢复全量（搜索空 / 筛选全部 / 5 行） ---
            page.keyboard.press("Escape")  # 搜索为空 → 关闭弹窗
            ok_closed = wait_for(page, "[data-testid=testcases-search]", timeout=5) is False
            page.locator('[data-testid="ribbon-testcases"]').first.click()
            ok_reopen = wait_visible_rows(page, 5, timeout=20)
            search_val2 = page.locator("[data-testid=testcases-search]").input_value()
            check(
                "UI：重开弹窗恢复全量（5 行 / 搜索空 / 筛选全部）",
                ok_reopen and search_val2 == "" and page.locator("[data-testid=testcases-filter-all]").get_attribute("aria-pressed") == "true",
                f"search={search_val2!r}",
            )

            # --- 2h. 筛选态全选只选可见行；切 tab 后选中集裁剪 ---
            page.locator("[data-testid=testcases-filter-passed]").click()
            wait_visible_rows(page, 2, timeout=10)
            page.locator("[data-testid=testcases-select-all]").click()
            page.wait_for_timeout(300)
            batch_txt = page.locator("[data-testid=testcases-batch-delete-btn]").inner_text()
            checked_n = page.locator('[data-testid^="testcases-check-"]:checked').count()
            check(
                "UI：通过 tab 全选 → 只选中可见 2 行（批量删除（2））",
                "（2）" in batch_txt and checked_n == 2,
                f"btn={batch_txt!r} checked={checked_n}",
            )
            page.locator("[data-testid=testcases-filter-failed]").click()
            wait_visible_rows(page, 1, timeout=10)
            page.wait_for_timeout(300)
            check(
                "UI：切失败 tab → 选中集裁剪（批量删除禁用，可见 1 行未选）",
                page.locator("[data-testid=testcases-batch-delete-btn]").is_disabled(),
            )
            page.locator("[data-testid=testcases-filter-all]").click()
            wait_visible_rows(page, 5, timeout=10)

            # --- 2i. 筛选态批量删除只删可见选中行（用户 2 行删掉，订单 3 行保留） ---
            page.locator("[data-testid=testcases-search]").fill("用户")
            ok2u = wait_visible_rows(page, 2, timeout=10)
            page.locator("[data-testid=testcases-select-all]").click()
            page.wait_for_timeout(300)
            page.locator("[data-testid=testcases-batch-delete-btn]").click()
            ok_confirm = wait_for(page, 'text=确定删除选中的 2 个测试用例', timeout=10)
            # 确认弹窗是最内层 dialog：其内「删除」按钮即确认
            page.locator('[role="dialog"]').last.locator('button:has-text("删除")').click()
            ok_toast = wait_for(page, '[role=status]:has-text("已批量删除 2 个用例")', timeout=15)
            # 搜索词仍在 → 用户行已删 → 无命中空态
            ok_empty2 = wait_for(page, "[data-testid=testcases-search-empty]", timeout=10)
            page.locator("[data-testid=testcases-search-clear-all]").click()
            ok3c = wait_visible_rows(page, 3, timeout=10)
            check(
                "UI：筛选态批量删除只删可见选中行（剩订单 3 行）",
                ok2u and ok_confirm and ok_toast and ok_empty2 and ok3c,
                f"rows2={ok2u} confirm={ok_confirm} toast={ok_toast} empty={ok_empty2} left3={ok3c}",
            )

            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            if page_errors or js_errors:
                print(f"  [dbg] UI 期间 js={js_errors[:4]} page={page_errors[:4]}", flush=True)
            browser.close()

        # ---------- 3. API 复核批量删除结果 + 清理冒烟数据 + 结束零残留复核 ----------
        st, lst2 = api(f"/api/flows/{flow_id}/testcases", token=admin)
        names = [c["name"] for c in lst2]
        check(
            "API 复核：剩 3 个且均为订单组（用户组已删）",
            len(names) == 3 and all("订单" in n for n in names),
            f"names={names}",
        )
        if flow_id:
            api(f"/api/flows/{flow_id}", "DELETE", token=admin)
            api(f"/api/flows/{flow_id}/permanent", "DELETE", token=admin)
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        for p in (db_path,):
            for suffix in ("", "-wal", "-shm"):
                try:
                    p.with_name(p.name + suffix).unlink()
                except FileNotFoundError:
                    pass
        time.sleep(0.5)
        residue = [port for port in PORTS if subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True).stdout.strip()]
        db_left = any(
            p.with_name(p.name + s).exists()
            for p in (db_path,)
            for s in ("", "-wal", "-shm")
        )
        cfg_left = preview_cfg.exists()
        check("结束零残留（无监听 / 临时库含 wal/shm / preview 配置）", not residue and not db_left and not cfg_left)

        # ---------- 4. 汇总 ----------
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
        for p in (db_path,):
            for suffix in ("", "-wal", "-shm"):
                try:
                    p.with_name(p.name + suffix).unlink()
                except FileNotFoundError:
                    pass


if __name__ == "__main__":
    main()
