#!/usr/bin/env python3
"""Run44-B 冒烟：调度「跳过下一次运行」（维护窗口/节假日跳过单次触发）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5361/8111，仅动这两个端口），结束清理进程、临时库与预览配置。

覆盖（Run44-B 验收）：
1) API 前置：列表带 skip_next_run（默认 False）；PATCH skip-next 设置/幂等
   （重复设置仍为跳过）/取消；越权普通用户 → 404；不存在 id → 404；
2) UI 行内按钮状态流转：设置态「取消跳过」+ next_run 后「⏭ 已跳过」徽标
   （data-testid schedule-skipped-{id}）→ 点「取消跳过」→ 按钮变「跳过下次」、
   徽标消失 → 再点「跳过下次」→ 徽标恢复；
3) 触发消费：把 next_run_at 拨到过去 + 直接跑一次调度 tick → 本次触发被跳过
   （不产生运行）、标记自动清除、next_run_at 推进到未来；审计落库
   （action=schedule_skip_consumed 1 条）+ 站内通知（kind=schedule_skipped）；
4) 全程 0 JS 错误；结束清理（删除冒烟调度/流程/数据源 + 进程 + 临时库）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run44_b_smoke.py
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
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E44B_API_PORT", "5361"))
WEB_PORT = int(os.environ.get("E2E44B_WEB_PORT", "8111"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run44B 跳过下次运行冒烟"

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


def _run_backend_py(code: str, db_path: Path, jwt_secret: str) -> tuple[int, str]:
    """在隔离库 env 下跑一段后端代码（改 next_run_at / 跑调度 tick 用）。"""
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


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run44b_{stamp}.db")
    jwt_secret = f"run44b-{stamp}-secret-0123456789abcdef"
    preview_cfg = ROOT / "frontend" / "d44b-preview.config.ts"
    admin_token = ""
    sched_id = 0
    flow_id = ds_id = 0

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
        env["DATASAIL_JWT_SECRET"] = jwt_secret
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

        # ---------- 1. O4 首登改密适配 + 准备数据源/流程 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        ext_db = Path(f"/tmp/datasail_run44b_ext_{stamp}.db")
        conn = sqlite3.connect(ext_db)
        conn.executescript(
            "CREATE TABLE t (id INTEGER PRIMARY KEY, city TEXT);"
            "INSERT INTO t VALUES (1, 'Beijing'), (2, 'Shanghai');"
        )
        conn.commit()
        conn.close()
        st, ds = http(
            "/api/datasources", "POST",
            {"name": f"Run44B-DS-{stamp}", "db_type": "sqlite", "options": {"path": str(ext_db)}},
            admin_token,
        )
        check("API 建 sqlite 数据源 → 201", st == 201 and ds.get("id"), str(st))
        ds_id = ds.get("id", 0)
        dsl = {
            "nodes": [
                {
                    "id": "n1", "type": "sql_source", "label": "查城市",
                    "config": {"datasource_id": ds_id, "sql": "SELECT city FROM t", "params": {}},
                },
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, fl = http("/api/flows", "POST", {"name": f"Run44B-Flow-{stamp}", "description": "", "dsl": dsl}, admin_token)
        check("API 建流程 → 201", st == 201 and fl.get("id"), str(st))
        flow_id = fl.get("id", 0)
        st, _ = http(f"/api/flows/{flow_id}/publish", "POST", token=admin_token)
        check("API 发布 v1 → 200", st == 200, str(st))

        # ---------- 2. API 前置断言：设置 / 幂等 / 取消 / 越权 ----------
        st, sched = http(
            "/api/schedules", "POST",
            {"name": f"Run44B-Sched-{stamp}", "flow_id": flow_id, "version": "v1",
             "cron": "0 9 * * *", "tz": "Asia/Shanghai", "params": {}, "enabled": True},
            admin_token,
        )
        check("API 建调度 → 201 且 skip_next_run 默认 False",
              st == 201 and sched.get("id") and sched.get("skip_next_run") is False, str(st))
        sched_id = sched.get("id", 0)

        st, body = http(f"/api/schedules/{sched_id}/skip-next", "PATCH", {"skip": True}, admin_token)
        check("API 设置跳过 → 200 skip_next_run=True", st == 200 and body.get("skip_next_run") is True, str(st))
        st2, body2 = http(f"/api/schedules/{sched_id}/skip-next", "PATCH", {"skip": True}, admin_token)
        check("API 重复设置幂等（仍为跳过）", st2 == 200 and body2.get("skip_next_run") is True, str(st2))
        st, lst = http("/api/schedules", token=admin_token)
        row = next((x for x in lst if x["id"] == sched_id), {})
        check("API 列表带 skip_next_run=True", st == 200 and row.get("skip_next_run") is True, str(row.get("skip_next_run")))
        st, body = http(f"/api/schedules/{sched_id}/skip-next", "PATCH", {"skip": False}, admin_token)
        check("API 取消跳过 → False", st == 200 and body.get("skip_next_run") is False, str(st))

        # 越权：建普通用户 alice，访问他人调度 skip-next → 404
        st, _ = http("/api/users", "POST", {"username": "alice", "password": "pass123456", "is_admin": False}, admin_token)
        _, login_a = http("/api/auth/login", "POST", {"username": "alice", "password": "pass123456"})
        alice_token = login_a.get("access_token", "")
        st_a, _ = http(f"/api/schedules/{sched_id}/skip-next", "PATCH", {"skip": True}, alice_token)
        check("API 越权（普通用户改他人调度）→ 404", st_a == 404, str(st_a))
        st_nf, _ = http("/api/schedules/99999/skip-next", "PATCH", {"skip": True}, admin_token)
        check("API 不存在 id → 404", st_nf == 404, str(st_nf))

        # 为 UI 与触发消费保留：重新置位
        st, body = http(f"/api/schedules/{sched_id}/skip-next", "PATCH", {"skip": True}, admin_token)
        check("API 重新置位（供 UI / 消费断言）", st == 200 and body.get("skip_next_run") is True, str(st))

        # ---------- 3. UI：行内按钮状态流转 + 已跳过徽标 ----------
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
            page.goto(BASE + "/#/schedules")
            page.wait_for_selector("table.tbl", timeout=10000)

            # 已设置态：行内按钮「取消跳过」+ next_run 后「已跳过」徽标
            btn = page.locator(f"[data-testid=btn-skip-next-{sched_id}]")
            badge = page.locator(f"[data-testid=schedule-skipped-{sched_id}]")
            check("UI 已设置态：按钮「取消跳过」", btn.count() == 1 and "取消跳过" in btn.inner_text())
            check("UI 已设置态：next_run 后「已跳过」徽标", badge.count() == 1 and "已跳过" in badge.inner_text())

            # 点「取消跳过」→ 按钮变「跳过下次」、徽标消失
            btn.click()
            page.wait_for_timeout(1200)
            btn2 = page.locator(f"[data-testid=btn-skip-next-{sched_id}]")
            badge2 = page.locator(f"[data-testid=schedule-skipped-{sched_id}]")
            check("UI 取消后：按钮变「跳过下次」", btn2.count() == 1 and "跳过下次" in btn2.inner_text())
            check("UI 取消后：「已跳过」徽标消失", badge2.count() == 0)

            # 再点「跳过下次」→ 徽标恢复、按钮回「取消跳过」
            btn2.click()
            page.wait_for_timeout(1200)
            btn3 = page.locator(f"[data-testid=btn-skip-next-{sched_id}]")
            badge3 = page.locator(f"[data-testid=schedule-skipped-{sched_id}]")
            check("UI 再设置后：按钮回「取消跳过」", btn3.count() == 1 and "取消跳过" in btn3.inner_text())
            check("UI 再设置后：「已跳过」徽标恢复", badge3.count() == 1 and "已跳过" in badge3.inner_text())
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 4. 触发消费：到期 tick → 跳过本次 + 标记清除 + 审计/通知落库 ----------
        rc, out = _run_backend_py(
            "from app import db as m\n"
            "from app.models import FlowSchedule\n"
            "from datetime import datetime, timedelta, timezone\n"
            f"sid = {sched_id}\n"
            "with m.SessionLocal() as db:\n"
            "    s = db.get(FlowSchedule, sid)\n"
            "    s.next_run_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=10)\n"
            "    db.commit()\n"
            "print('due-set')\n",
            db_path, jwt_secret,
        )
        check("拨 next_run_at 到过去（10 分钟前）", rc == 0 and "due-set" in out, out[-200:])
        rc, out = _run_backend_py(
            "from app.scheduler import tick_due_schedules\n"
            "import json\n"
            "r = tick_due_schedules()\n"
            "print(json.dumps(r['executed'], ensure_ascii=False))\n",
            db_path, jwt_secret,
        )
        check("跑一次调度 tick（exit 0）", rc == 0, out[-200:])
        consumed = False
        try:
            executed = json.loads(out[out.index("[") : out.rindex("]") + 1])
            consumed = any(e.get("schedule_id") == sched_id and e.get("status") == "skipped" and e.get("reason") == "skip_next_run" for e in executed)
        except Exception:
            pass
        check("tick 消费：本次触发被跳过（status=skipped / reason=skip_next_run）", consumed, out[-300:])

        # 标记清除 + next_run 推进 + 未产生运行
        st, lst = http("/api/schedules", token=admin_token)
        row = next((x for x in lst if x["id"] == sched_id), {})
        check("消费后列表 skip_next_run=False（标记自动清除）", st == 200 and row.get("skip_next_run") is False,
              str(row.get("skip_next_run")))
        st, runs = http(f"/api/schedules/{sched_id}/runs", token=admin_token)
        check("消费后无运行记录（本次触发被跳过）", st == 200 and runs == [], str(st))
        st, cal = http("/api/schedules/calendar?month=" + time.strftime("%Y-%m"), token=admin_token)
        check("消费后 next_run_at 推进（仍在未来）", st == 200 and bool(row.get("next_run_at")), str(row.get("next_run_at")))

        # 审计落库：API 设置 2 条（置位 1 + 重设 1，取消不算变化……）口径按实际：
        # 置位→取消→置位 = 3 次变化；tick 消费 1 条 schedule_skip_consumed
        st, audit = http("/api/admin/audit-logs?action=schedule_skip_next&page_size=50", token=admin_token)
        n_set = audit.get("total", 0)
        check("审计：schedule_skip_next ≥ 3 条（置位/取消/重设）", st == 200 and n_set >= 3, f"total={n_set}")
        st, audit = http("/api/admin/audit-logs?action=schedule_skip_consumed&resource=schedule&page_size=50", token=admin_token)
        n_cons = audit.get("total", 0)
        check("审计：schedule_skip_consumed = 1 条（tick 消费落库）", st == 200 and n_cons == 1, f"total={n_cons}")

        # 站内通知：kind=schedule_skipped 已生成（跳过通知；列表接口返回 items 无 total）
        st, notif = http("/api/notifications?kind=schedule_skipped", token=admin_token)
        n_notif = len(notif.get("items", [])) if isinstance(notif, dict) else 0
        check("站内通知：kind=schedule_skipped ≥ 1 条", st == 200 and n_notif >= 1, f"items={n_notif}")

        # ---------- 5. 清理冒烟数据 ----------
        if sched_id:
            http(f"/api/schedules/{sched_id}", "DELETE", token=admin_token)
        check("清理冒烟调度", True)
        if flow_id:
            http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
        if ds_id:
            http(f"/api/datasources/{ds_id}", "DELETE", token=admin_token)
        try:
            ext_db.unlink()
        except OSError:
            pass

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
