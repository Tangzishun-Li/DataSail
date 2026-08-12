#!/usr/bin/env python3
"""Run52-E E2E 冒烟：通知免打扰时段——调度轰炸夜间停，失败通知永不吞。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5385/8135，仅动这两个端口，可用 E2E52E_API_PORT / E2E52E_WEB_PORT 覆盖），
结束清理进程、预览配置与隔离库（含 wal/shm）。

验收覆盖（对照任务卡）：
1) 设置页「通知 → 通知免打扰」：卡片出现 → 开关开启 → 起止时间（本地时间，
   30 分钟粒度，本脚本按当前时刻构造 60 分钟窗口必含 now）→ 保存 → 成功 toast；
   API 回读 GET /api/me/notify-preferences 与所选一致；
2) 时段内：模拟成功类通知写入（预留 kind=schedule_succeeded，经后端 snippet
   直写通知创建点）→ 不落库（列表查无）——免打扰生效；
3) 调度触发成功运行（好流程 + 到期 tick）→ 无任何新通知（成功路径不轰炸）；
4) 调度触发失败运行（坏流程 datasource_id=999 + 到期 tick）→ schedule_failed
   通知仍落库（失败必须可见，勿静默吞掉）——时段内失败必达；
5) 清空偏好（开关关闭 + 保存）→ API 回读全 null → 再写成功类通知 → 照常落库
   （清空偏好恢复默认行为）；
6) 全程 0 JS error；结束清理（进程/预览配置/隔离库含 wal/shm/流程），复核端口空闲。

用法:
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run52_e_smoke.py
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E52E_API_PORT", "5385"))
WEB_PORT = int(os.environ.get("E2E52E_WEB_PORT", "8135"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run52E免打扰冒烟"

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
        with urllib.request.urlopen(req, data=data, timeout=120) as r:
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


_our_pgids: list[int] = []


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


def _run_backend_py(code: str, db_path: Path, jwt_secret: str) -> tuple[int, str]:
    """在隔离库 env 下跑一段后端代码（改 next_run_at / 跑调度 tick / 直写通知用）。"""
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["DATASAIL_JWT_SECRET"] = jwt_secret
    r = subprocess.run(
        [VENV_PY, "-c", code],
        cwd=ROOT / "backend",
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return r.returncode, (r.stdout + r.stderr)[-1500:]


def _notifications(token: str) -> list[dict]:
    st, body = api("/api/notifications?limit=50", token=token)
    return body.get("items", []) if st == 200 else []


def _notify_kinds(token: str) -> list[str]:
    return [n["kind"] for n in _notifications(token)]


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run52e_{stamp}.db")
    jwt_secret = f"run52e-{stamp}-secret-0123456789abcdef"
    preview_cfg = ROOT / "frontend" / "d52e-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""
    flow_ok = flow_bad = sched_ok = sched_bad = 0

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
        env["DATASAIL_JWT_SECRET"] = jwt_secret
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

        # ---------- 1. O4 首登改密适配 + 建流程/调度 ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login, str(login.get("must_change_password")))
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert token, "登录失败"

        # 清理旧残留（重跑安全）
        _, flows = api("/api/flows", token=token)
        for f in flows:
            if f["name"].startswith(PREFIX + "-"):
                api(f"/api/flows/{f['id']}", "DELETE", token=token)
                api(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)

        # 好流程：mock 10 行 → 输出（调度成功路径）
        dsl_ok = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "数据查询", "config": {
                    "datasource_id": None, "sql": "SELECT 1 AS id",
                    "mock_rows": 10, "mock_columns": [{"name": "id", "type": "number"}],
                }},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, f = api("/api/flows", "POST", {"name": f"{PREFIX}-好-{stamp}", "description": "", "dsl": dsl_ok}, token)
        assert st == 201, (st, f)
        flow_ok = f["id"]
        st, _ = api(f"/api/flows/{flow_ok}/publish", "POST", token=token)
        check("建好流程 + 发布 v1（成功路径）", st == 200, f"flow_id={flow_ok}")

        # 坏流程：SQL 引用不存在的数据源 → 每次运行必然失败（失败路径，Run30-F 同款）
        dsl_bad = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "数据查询", "config": {
                    "datasource_id": 999, "sql": "SELECT 1", "params": {},
                }},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, f = api("/api/flows", "POST", {"name": f"{PREFIX}-坏-{stamp}", "description": "", "dsl": dsl_bad}, token)
        assert st == 201, (st, f)
        flow_bad = f["id"]
        st, _ = api(f"/api/flows/{flow_bad}/publish", "POST", token=token)
        check("建坏流程 + 发布 v1（失败路径）", st == 200, f"flow_id={flow_bad}")

        st, s = api("/api/schedules", "POST", {
            "name": f"{PREFIX}-好调度-{stamp}", "flow_id": flow_ok, "version": "v1",
            "cron": "* * * * *", "tz": "Asia/Shanghai", "params": {}, "enabled": True,
        }, token)
        assert st == 201, (st, s)
        sched_ok = s["id"]
        st, s = api("/api/schedules", "POST", {
            "name": f"{PREFIX}-坏调度-{stamp}", "flow_id": flow_bad, "version": "v1",
            "cron": "* * * * *", "tz": "Asia/Shanghai", "params": {}, "enabled": True,
        }, token)
        assert st == 201, (st, s)
        sched_bad = s["id"]
        check("建两个调度（好/坏）", sched_ok and sched_bad, f"ok={sched_ok} bad={sched_bad}")

        # 免打扰窗口：当前本地时刻所在 30 分钟槽起，后延 60 分钟（必含 now，两端为合法选项值）
        from zoneinfo import ZoneInfo

        cst = datetime.now(ZoneInfo("Asia/Shanghai"))
        cur_min = cst.hour * 60 + cst.minute
        quiet_start = (cur_min // 30) * 30
        quiet_end = (quiet_start + 60) % 1440
        check("免打扰窗口构造（必含当前时刻）", True, f"{quiet_start}-{quiet_end} cur={cur_min}")

        # ---------- 2. UI：设置 → 通知 → 开启免打扰 + 选时保存 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=30000)

            page.goto(BASE + "/#/settings")
            page.wait_for_selector("[data-testid=settings-tab-notify]", timeout=30000)
            page.locator("[data-testid=settings-tab-notify]").click()
            card = page.locator("[data-testid=run52e-quiet-card]")
            card.wait_for(state="visible", timeout=10000)
            check("设置页通知 tab：免打扰卡片出现", card.count() == 1)

            # 开关：默认关 → 点开 → 起止 select 出现
            sw = card.locator("[role=switch]")
            check("免打扰默认关闭（switch 未勾选）", sw.get_attribute("aria-checked") == "false")
            sw.click()
            page.wait_for_timeout(300)
            check("开启后 switch 勾选 + 起止 select 出现",
                  sw.get_attribute("aria-checked") == "true"
                  and card.locator("[data-testid=run52e-quiet-start]").count() == 1
                  and card.locator("[data-testid=run52e-quiet-end]").count() == 1)
            card.locator("[data-testid=run52e-quiet-start]").select_option(str(quiet_start))
            card.locator("[data-testid=run52e-quiet-end]").select_option(str(quiet_end))
            page.wait_for_timeout(200)
            card.get_by_role("button", name="保存").click()
            page.wait_for_selector("text=免打扰已开启", timeout=10000)
            check("保存成功 toast（免打扰已开启 + 时段文案）", True, f"{quiet_start}-{quiet_end}")
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 3. API 回读偏好 ----------
        st, prefs = api("/api/me/notify-preferences", token=token)
        check("API 回读偏好 = 设置值",
              st == 200 and prefs.get("quiet_start_min") == quiet_start and prefs.get("quiet_end_min") == quiet_end,
              str(prefs))

        # ---------- 4. 时段内：成功类通知静默（不落库） ----------
        rc, out = _run_backend_py(
            "from app.db import SessionLocal\n"
            "from app.models import User\n"
            "from app.notify import create_notification\n"
            "with SessionLocal() as db:\n"
            "    u = db.query(User).filter(User.username == 'admin').first()\n"
            "    n = create_notification(db, user_id=u.id, kind='schedule_succeeded', title='success-in-quiet', body='')\n"
            "    db.commit()\n"
            "print('suppressed' if n is None else 'landed')\n",
            db_path, jwt_secret,
        )
        check("时段内写成功类通知 → 被静默（不落库）", rc == 0 and "suppressed" in out, out[-120:])
        check("通知列表无 schedule_succeeded", "schedule_succeeded" not in _notify_kinds(token))

        # ---------- 5. 调度触发成功运行：时段内无新通知（成功不轰炸） ----------
        before = len(_notifications(token))
        rc, out = _run_backend_py(
            "from app import db as m\n"
            "from app.models import FlowSchedule\n"
            "from datetime import datetime, timedelta, timezone\n"
            f"sid = {sched_ok}\n"
            f"other = {sched_bad}\n"
            "with m.SessionLocal() as db:\n"
            "    s = db.get(FlowSchedule, sid)\n"
            "    s.next_run_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=10)\n"
            "    o = db.get(FlowSchedule, other)\n"
            "    o.next_run_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)\n"
            "    db.commit()\n"
            "print('due-set')\n",
            db_path, jwt_secret,
        )
        check("拨好调度 next_run_at 到过去（坏调度拨远）", rc == 0 and "due-set" in out, out[-120:])
        rc, out = _run_backend_py(
            "from app.scheduler import tick_due_schedules\n"
            "import json\n"
            "r = tick_due_schedules()\n"
            "print(json.dumps([e for e in r['executed']], ensure_ascii=False))\n",
            db_path, jwt_secret,
        )
        executed = ""
        try:
            executed = out[out.index("[") : out.rindex("]") + 1]
        except ValueError:
            pass
        ok_run = json.loads(executed) if executed else []
        ran_ok = any(e.get("schedule_id") == sched_ok and e.get("status") == "ok" for e in ok_run)
        check("好调度到期 tick → 运行成功（status=ok）", rc == 0 and ran_ok, executed[-200:])
        after = len(_notifications(token))
        check("成功运行时段内无新通知（通知数不变）", after == before, f"{before}→{after}")

        # ---------- 6. 调度触发失败运行：时段内失败通知仍落库 ----------
        rc, out = _run_backend_py(
            "from app import db as m\n"
            "from app.models import FlowSchedule\n"
            "from datetime import datetime, timedelta, timezone\n"
            f"sid = {sched_bad}\n"
            f"other = {sched_ok}\n"
            "with m.SessionLocal() as db:\n"
            "    s = db.get(FlowSchedule, sid)\n"
            "    s.next_run_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=10)\n"
            "    o = db.get(FlowSchedule, other)\n"
            "    o.next_run_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)\n"
            "    db.commit()\n"
            "print('due-set')\n",
            db_path, jwt_secret,
        )
        check("拨坏调度 next_run_at 到过去（好调度拨远）", rc == 0 and "due-set" in out, out[-120:])
        rc, out = _run_backend_py(
            "from app.scheduler import tick_due_schedules\n"
            "import json\n"
            "r = tick_due_schedules()\n"
            "print(json.dumps([e for e in r['executed']], ensure_ascii=False))\n",
            db_path, jwt_secret,
        )
        executed = ""
        try:
            executed = out[out.index("[") : out.rindex("]") + 1]
        except ValueError:
            pass
        bad_run = json.loads(executed) if executed else []
        ran_bad = any(e.get("schedule_id") == sched_bad and e.get("status") == "error" for e in bad_run)
        check("坏调度到期 tick → 运行失败（status=error）", rc == 0 and ran_bad, executed[-200:])
        kinds = _notify_kinds(token)
        check("失败通知仍落库（kind=schedule_failed 在列表中）", "schedule_failed" in kinds, str(kinds))

        # ---------- 7. 清空偏好 → 恢复默认：成功类通知照常落库 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=30000)
            page.goto(BASE + "/#/settings")
            page.wait_for_selector("[data-testid=settings-tab-notify]", timeout=30000)
            page.locator("[data-testid=settings-tab-notify]").click()
            card = page.locator("[data-testid=run52e-quiet-card]")
            card.wait_for(state="visible", timeout=10000)
            sw = card.locator("[role=switch]")
            # 回显已开启（偏好从后端异步加载，等待勾选态）
            try:
                page.wait_for_function(
                    "() => document.querySelector('[data-testid=run52e-quiet-card] [role=switch]')"
                    "?.getAttribute('aria-checked') === 'true'",
                    timeout=10000,
                )
                echoed = True
            except Exception:
                echoed = False
            check("重进设置页：免打扰开关回显开启", echoed, f"aria={sw.get_attribute('aria-checked')}")
            sw.click()
            page.wait_for_timeout(300)
            check("关闭后开关未勾选 + 时段选择隐藏", sw.get_attribute("aria-checked") == "false"
                  and card.locator("[data-testid=run52e-quiet-start]").count() == 0)
            card.get_by_role("button", name="保存").click()
            page.wait_for_selector("text=通知免打扰已关闭", timeout=10000)
            check("保存成功 toast（通知免打扰已关闭）", True)
            browser.close()

        st, prefs = api("/api/me/notify-preferences", token=token)
        check("API 回读偏好 = 全 null（已关闭）",
              st == 200 and prefs.get("quiet_start_min") is None and prefs.get("quiet_end_min") is None, str(prefs))

        rc, out = _run_backend_py(
            "from app.db import SessionLocal\n"
            "from app.models import User\n"
            "from app.notify import create_notification\n"
            "with SessionLocal() as db:\n"
            "    u = db.query(User).filter(User.username == 'admin').first()\n"
            "    n = create_notification(db, user_id=u.id, kind='schedule_succeeded', title='success-after-clear', body='')\n"
            "    db.commit()\n"
            "print('landed' if n is not None else 'suppressed')\n",
            db_path, jwt_secret,
        )
        check("清空偏好后写成功类通知 → 照常落库（恢复默认）", rc == 0 and "landed" in out, out[-120:])
        kinds = _notify_kinds(token)
        check("通知列表含 schedule_succeeded（恢复后可见）", "schedule_succeeded" in kinds, str(kinds))
        check("UI 全程 0 JS error / 0 pageerror（两段合计）", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 8. 清理冒烟数据（流程/调度随流程删除） ----------
        if flow_ok:
            api(f"/api/flows/{flow_ok}", "DELETE", token=token)
            api(f"/api/flows/{flow_ok}/permanent", "DELETE", token=token)
        if flow_bad:
            api(f"/api/flows/{flow_bad}", "DELETE", token=token)
            api(f"/api/flows/{flow_bad}/permanent", "DELETE", token=token)
        st, flows = api("/api/flows", token=token)
        leftover = [f["name"] for f in flows if f["name"].startswith(PREFIX + "-")]
        check("冒烟流程已清理", not leftover, f"leftover={leftover}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f_ in failed:
                print(f"  FAIL: {f_}")
            return 1
        return 0
    finally:
        _kill_ports()
        time.sleep(1)
        for pth in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass
        ports_free = _ports_free()
        leftovers = [p for p in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg) if p.exists()]
        print(f"  清理复核：端口 {'空闲' if ports_free else '仍被占用!'} 临时文件残留 {[p.name for p in leftovers] or '无'}")
        if not ports_free or leftovers:
            print("  残留告警：清理不彻底，请人工检查")


if __name__ == "__main__":
    sys.exit(main())
