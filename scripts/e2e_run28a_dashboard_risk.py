#!/usr/bin/env python3
"""Run28-A E2E 冒烟：工作台「待办与风险」区块（未读通知 / 到期 Key / 失败数据源 / 今日失败运行，一键直达）。

自起自停（端口 5300/8050 自管）：全新隔离库 + 全新后端 + O4 首登改密适配。
验收覆盖（≥15 断言，0 JS error）：
1) 空态：全新库登录工作台 → 「待办与风险」区块显示「一切正常」空态，无风险卡、无合计；
2) 有风险：直写 1 条未读通知 + API 构造 3 把 Key（2 天内到期 / 30 天 / 2 天内到期已禁用）
   + 坏数据源（测试失败 last_test_ok=false）+ 好数据源（测试通过）+ 坏库流程发布后开放调用
   （自动再落 1 条 run_failed 通知 + 1 条今日失败运行）→ 刷新工作台：
   未读通知 2 / 到期 Key 1 / 失败数据源 1 / 今日失败运行 1，「共 5 项待处理」，健康提示条出现；
3) 一键直达：未读通知卡 → 通知中心抽屉（含两条未读标题）；到期 Key 卡 → /#/apikeys；
   失败数据源卡 → /#/datasources；今日失败运行卡 → /#/monitor?status=error
   （状态筛选自动切到「失败」，表格含本次失败运行行）；
4) 全程 0 JS error；结束清理（删流程/Key/数据源/运行记录，无孤儿 flow_runs）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run28a_dashboard_risk.py
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from playwright.sync_api import sync_playwright

BACKEND_PORT = 5300
FRONTEND_PORT = 8050
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"
BASE = f"http://127.0.0.1:{FRONTEND_PORT}"
API = f"http://127.0.0.1:{BACKEND_PORT}"
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "run28-a-risk")

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", key: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if key:
        req.add_header("X-API-Key", key)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=60) as r:
            raw = r.read()
            try:
                return r.status, json.loads(raw), dict(r.headers)
            except json.JSONDecodeError:
                return r.status, raw.decode("utf-8", "replace"), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read() or b"null"
        try:
            return e.code, json.loads(raw), dict(e.headers)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw[:200].decode("utf-8", "replace")}, dict(e.headers)


def hdr(headers: dict, name: str) -> str | None:
    """urllib 的 HTTPMessage 转 dict 后 key 是标题化形式（X-DataSail-…），按小写匹配。"""
    low = name.lower()
    return next((v for k, v in headers.items() if k.lower() == low), None)


def kill_ports():
    for port in (BACKEND_PORT, FRONTEND_PORT):
        try:
            out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True).stdout.strip()
            for pid in out.splitlines():
                if pid:
                    subprocess.run(["kill", "-9", pid], capture_output=True)
        except Exception:
            pass


def _list_of(resp, what: str) -> list:
    """清理辅助：接口期望返回 list；异常响应（dict/None）时打印诊断并降级为空列表，避免清理中断。"""
    if isinstance(resp, list):
        return resp
    print(f"  WARN 清理 {what}: 期望 list 实际 {type(resp).__name__}: {str(resp)[:200]}")
    return []


def main():
    stamp = str(int(time.time()))
    flow_name = f"Run28A风险冒烟-{stamp}"
    tmpdir = tempfile.mkdtemp(prefix="datasail_run28a_")
    db_path = os.path.join(tmpdir, "meta.db")

    kill_ports()  # 端口自管：清残留（只动 5300/8050）
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)  # 全局 PYTHONPATH 指向 hermes venv 会撞 pydantic_core
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["DATASAIL_JWT_SECRET"] = "run28a-secret-0123456789abcdef"
    env["VITE_API_BASE"] = API  # 前端直连独立后端，绕开 dev proxy

    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(BACKEND_PORT), "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    frontend = subprocess.Popen(
        ["node_modules/.bin/vite", "--host", "127.0.0.1", "--port", str(FRONTEND_PORT), "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )

    token = ""
    flow_id = None
    try:
        # ---- 等后端就绪 + 登录 ----
        for _ in range(120):
            try:
                s, login, _ = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
                if s == 200:
                    token = login.get("access_token", "")
                    break
            except Exception:
                pass
            time.sleep(0.5)
        else:
            print("FAIL 后端未就绪")
            sys.exit(1)
        # O4 首登改密适配：新建库默认管理员 must_change_password=True，
        # 登录后强制跳 /settings?tab=security 会卡住 wait_for_url(dashboard)；
        # 先改密清标志（admin123→admin123，token 不吊销）。
        st, pw, _ = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token=token)
        check("O4 首登改密适配（must_change_password 清除）", st == 200, f"status={st}")

        # ---- 等前端就绪 + 预热 vite（独立缓存目录下冷启动需预构建依赖）----
        for _ in range(240):
            try:
                with urllib.request.urlopen(BASE + "/", timeout=3) as r:
                    ok_root = r.status == 200
                with urllib.request.urlopen(BASE + "/src/main.tsx", timeout=5) as r:
                    ok_mod = r.status == 200
                if ok_root and ok_mod:
                    break
            except Exception:
                pass
            time.sleep(0.5)
        else:
            print("FAIL 前端未就绪")
            sys.exit(1)
        time.sleep(2)  # 预构建收尾

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=30000)
            page.wait_for_selector("[data-testid='risk-block']", timeout=30000)

            # ================= 1) 空态：无任何风险 → 「一切正常」 =================
            ok_el = page.locator("[data-testid='run28a-risk-ok']")
            ok_el.wait_for(state="visible", timeout=15000)
            check("空态：待办与风险区块显示「一切正常」", "一切正常" in ok_el.inner_text(), ok_el.inner_text().replace("\n", " "))
            check("空态：无风险卡片", page.locator("[data-testid='risk-cards']").count() == 0)
            check("空态：无「共 N 项待处理」合计", page.locator("[data-testid='run28a-risk-total']").count() == 0)
            os.makedirs(SHOTS, exist_ok=True)
            page.screenshot(path=os.path.join(SHOTS, "risk-empty.png"))

            # ================= 2) 种子数据 =================
            # 未读通知 ×1（直写隔离库；开放调用失败还会自动落 1 条 run_failed）
            conn = sqlite3.connect(db_path, timeout=10)
            try:
                uid = conn.execute("SELECT id FROM users WHERE username='admin'").fetchone()[0]
                now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                conn.execute(
                    "INSERT INTO notifications (user_id, kind, title, body, read_at, created_at) VALUES (?,?,?,?,NULL,?)",
                    (uid, "key_expiring", "Run28A 冒烟：Key 到期预警", "seed unread", now_iso),
                )
                conn.commit()
            finally:
                conn.close()

            # API Key：2 天内到期（计数）/ 30 天（不计）/ 2 天内到期但已禁用（不计）
            exp_soon = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
            exp_far = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
            _, ka, _ = api("/api/apikeys", "POST", {"name": "Run28A冒烟-到期Key", "expires_at": exp_soon}, token)
            _, kb, _ = api("/api/apikeys", "POST", {"name": "Run28A冒烟-远期Key", "expires_at": exp_far}, token)
            _, kc, _ = api("/api/apikeys", "POST", {"name": "Run28A冒烟-禁用Key", "expires_at": exp_soon}, token)
            api(f"/api/apikeys/{kc['id']}?enabled=false", "PATCH", token=token)
            check("种子：3 把 Key（到期/远期/禁用）", bool(ka.get("id") and kb.get("id") and kc.get("id")))

            # 数据源：坏库（父目录不存在 → 连接失败）/ 好库（真实文件 → 连接成功）
            bad_path = os.path.join(tmpdir, "missing_dir", "bad.db")
            _, bad_ds, _ = api("/api/datasources", "POST", {"name": "Run28A冒烟-坏库", "db_type": "sqlite", "options": {"path": bad_path}}, token)
            st_bad, _, _ = api(f"/api/datasources/{bad_ds['id']}/test", "POST", token=token)
            good_db = os.path.join(tmpdir, "good.db")
            gconn = sqlite3.connect(good_db)
            gconn.execute("CREATE TABLE t (id INTEGER)")
            gconn.commit()
            gconn.close()
            _, good_ds, _ = api("/api/datasources", "POST", {"name": "Run28A冒烟-好库", "db_type": "sqlite", "options": {"path": good_db}}, token)
            st_good, _, _ = api(f"/api/datasources/{good_ds['id']}/test", "POST", token=token)
            check("种子：坏数据源测试失败(400) / 好数据源测试通过(200)", st_bad == 400 and st_good == 200, f"bad={st_bad} good={st_good}")
            _, ds_all, _ = api("/api/datasources", token=token)
            bad_row = next((d for d in ds_all if d["id"] == bad_ds["id"]), None)
            check("种子：坏数据源 last_test_ok=false", bad_row is not None and bad_row.get("last_test_ok") is False, str(bad_row)[:120])

            # 坏库流程：发布 + 开放调用 → 1 条今日失败运行 + 1 条 run_failed 通知
            dsl = {
                "nodes": [
                    {"id": "n1", "type": "sql_source", "label": "查坏库", "config": {"datasource_id": bad_ds["id"], "sql": "SELECT * FROM t", "params": {}}},
                    {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
                ],
                "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
            }
            _, f, _ = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
            flow_id = f["id"]
            api(f"/api/flows/{flow_id}/publish", "POST", token=token)
            _, kopen, _ = api("/api/apikeys", "POST", {"name": "Run28A冒烟-开放Key", "flow_id": flow_id, "rate_limit_per_minute": 60}, token)
            st_open, _, hdrs = api(f"/api/open/{flow_id}/v1", "POST", {}, key=kopen["key"])
            run_id = hdr(hdrs, "X-DataSail-Run-Id")
            check("坏库开放调用失败(400) 且回显 run_id", st_open == 400 and bool(run_id), f"st={st_open} run_id={run_id}")
            _, runs, _ = api(f"/api/runs?flow_id={flow_id}&limit=5", token=token)
            items = runs.get("items", []) if isinstance(runs, dict) else []
            check("落库 1 条 error 运行", bool(items) and items[0]["status"] == "error", str(items[:1])[:120])
            _, unc, _ = api("/api/notifications/unread-count", token=token)
            check("未读通知合计 2 条（1 直写 + 1 开放失败自动）", unc.get("count") == 2, str(unc))

            # ================= 3) 有风险：刷新工作台 → 4 张风险卡 + 合计 =================
            page.reload()
            page.wait_for_selector("[data-testid='risk-block']", timeout=30000)
            page.wait_for_selector("[data-testid='risk-cards']", timeout=15000)
            page.wait_for_timeout(600)
            check("有风险：空态消失", page.locator("[data-testid='run28a-risk-ok']").count() == 0)

            def card_num(testid: str) -> int | None:
                txt = page.locator(f"[data-testid='{testid}']").first.inner_text()
                nums = [ln.strip() for ln in txt.splitlines() if ln.strip().isdigit()]
                return int(nums[0]) if nums else None

            check("有风险：未读通知卡 = 2", card_num("run28a-risk-unread") == 2, str(card_num("run28a-risk-unread")))
            check("有风险：到期 Key 卡 = 1", card_num("run28a-risk-key") == 1, str(card_num("run28a-risk-key")))
            check("有风险：失败数据源卡 = 1", card_num("run28a-risk-datasource") == 1, str(card_num("run28a-risk-datasource")))
            check("有风险：今日失败运行卡 = 1", card_num("run28a-risk-runs") == 1, str(card_num("run28a-risk-runs")))
            total_el = page.locator("[data-testid='run28a-risk-total']")
            check("有风险：合计「共 5 项待处理」", total_el.is_visible() and "共 5 项待处理" in total_el.inner_text(), total_el.inner_text())
            banner = page.locator("[data-testid='banner-today-failed']")
            check("有风险：健康提示条出现（今日 1 次失败）", banner.is_visible(), banner.inner_text().replace("\n", " "))
            page.screenshot(path=os.path.join(SHOTS, "risk-cards.png"))

            # ---- 未读通知卡 → 通知中心抽屉 ----
            page.locator("[data-testid='run28a-risk-unread']").click()
            drawer = page.locator("[data-testid='notification-drawer']")
            drawer.wait_for(state="visible", timeout=8000)
            # 列表异步加载：等条目渲染完成再断言标题（避免读到骨架屏）
            drawer.locator("[data-testid='notification-item']").first.wait_for(state="visible", timeout=8000)
            page.wait_for_timeout(500)
            check("直达：抽屉渲染 2 条通知条目", drawer.locator("[data-testid='notification-item']").count() == 2,
                  str(drawer.locator("[data-testid='notification-item']").count()))
            dtext = drawer.inner_text()
            check("直达：抽屉含直写未读通知（Key 到期预警）", "Key 到期预警" in dtext)
            check("直达：抽屉含开放调用失败通知（自动生成）", "开放端口运行失败" in dtext)
            page.screenshot(path=os.path.join(SHOTS, "risk-unread-drawer.png"))
            page.keyboard.press("Escape")
            drawer.wait_for(state="hidden", timeout=5000)

            # ---- 到期 Key 卡 → /#/apikeys ----
            page.locator("[data-testid='run28a-risk-key']").click()
            page.wait_for_url(re.compile(r"#/apikeys"), timeout=10000)
            check("直达：到期 Key 卡跳转 /apikeys", "apikeys" in page.url)
            page.goto(BASE + "/#/dashboard")
            page.wait_for_selector("[data-testid='risk-cards']", timeout=30000)

            # ---- 失败数据源卡 → /#/datasources ----
            page.locator("[data-testid='run28a-risk-datasource']").click()
            page.wait_for_url(re.compile(r"#/datasources"), timeout=10000)
            check("直达：失败数据源卡跳转 /datasources", "datasources" in page.url)
            page.goto(BASE + "/#/dashboard")
            page.wait_for_selector("[data-testid='risk-cards']", timeout=30000)

            # ---- 今日失败运行卡 → /#/monitor?status=error（失败筛选直达）----
            page.locator("[data-testid='run28a-risk-runs']").click()
            page.wait_for_url(re.compile(r"status=error"), timeout=10000)
            check("直达：今日失败运行卡跳转 monitor?status=error", "monitor" in page.url and "status=error" in page.url)
            page.wait_for_selector("[data-testid='recent-runs']", timeout=30000)
            page.wait_for_timeout(1200)
            first_sel = page.locator("[data-testid='ds-select']").first
            check("状态筛选自动切到「失败」", first_sel.inner_text().strip() == "失败", first_sel.inner_text())
            rrows = page.locator("[data-testid='recent-runs'] table tbody tr")
            check("监控表格含本次失败运行行（流程名 + 失败）", rrows.count() >= 1 and flow_name in rrows.first.inner_text() and "失败" in rrows.first.inner_text(), rrows.first.inner_text().replace("\n", " ") if rrows.count() else "")
            page.screenshot(path=os.path.join(SHOTS, "monitor-failed-filter.png"))

            check("全程 0 JS error", not js_errors and not page_errors, f"console={len(js_errors)} page={len(page_errors)}")
            if js_errors:
                print("  JS errors:", js_errors[:5])
            browser.close()
    finally:
        # ---- 清理：API 删流程/Key/数据源 + 直写 SQL 删运行记录 ----
        if token:
            for k in _list_of(api("/api/apikeys", token=token)[1], "apikeys 列表"):
                if isinstance(k, dict) and k.get("name", "").startswith("Run28A冒烟"):
                    api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
            for d in _list_of(api("/api/datasources", token=token)[1], "数据源列表"):
                if isinstance(d, dict) and d.get("name", "").startswith("Run28A冒烟"):
                    api(f"/api/datasources/{d['id']}", "DELETE", token=token)
            for fl in _list_of(api("/api/flows", token=token)[1], "流程列表"):
                if isinstance(fl, dict) and fl.get("name", "").startswith("Run28A风险冒烟"):
                    api(f"/api/flows/{fl['id']}", "DELETE", token=token)
        if flow_id and os.path.exists(db_path):
            conn = sqlite3.connect(db_path, timeout=10)
            try:
                conn.execute("DELETE FROM flow_runs WHERE flow_id = ?", (flow_id,))
                conn.commit()
                left = conn.execute("SELECT COUNT(*) FROM flow_runs WHERE flow_id = ?", (flow_id,)).fetchone()[0]
                check("清理：无孤儿运行记录", left == 0, f"left={left}")
            except sqlite3.Error as e:
                check("清理：运行记录", False, str(e))
            finally:
                conn.close()
        else:
            check("清理：运行记录", False, "flow_id 或 meta db 缺失")
        # 停服务 + 删临时库
        for port in (BACKEND_PORT, FRONTEND_PORT):
            try:
                out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True).stdout.strip()
                for pid in out.splitlines():
                    if pid:
                        subprocess.run(["kill", "-9", pid], capture_output=True)
            except Exception:
                pass
        shutil.rmtree(tmpdir, ignore_errors=True)

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
