#!/usr/bin/env python3
"""Run48-B 冒烟：数据源测试日志保留策略（默认 90 天 + 只增不删治理 + 0 = 不清理）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5382/8132，Run47 段 5375-5378/8125-8128 已用，本轮用 5382+/8132+，
避开用户 :8000/:8777），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run48-B 验收）：
1) API 前置：GET /api/settings/retention 含 datasource_test_log_retention_days
   且初始回落 config 默认 90（对齐 audit 口径；0 = 不清理）；
2) 清理语义端到端：ORM 造数据源 + 100 天前 / 10 天前测试日志 → 调
   datasource_test_log_cleanup（与后端同库同函数）→ 超期被清、窗口内保留、
   audit 落 cleanup/datasource_test_log（deleted=1）；
3) 前端测试历史列表行为不变：清理后 GET /api/datasources/{id}/test-history
   只剩窗口内记录；
4) retention=0 不清理：PUT 0 → 再造超期记录 → 清理跳过（skipped），记录保留；
5) UI 设置页「数据保留」区块出现「数据源测试日志保留天数」输入框（默认 90），
   填 90 保存 → toast「数据保留策略已保存」→ API 复核落库 → 刷新回显；
6) 全程 0 JS error / 0 pageerror；结束清理（进程 + 临时库含 wal/shm + 预览配置）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run48_b_smoke.py
（端口可用环境变量 E2E48B_API_PORT / E2E48B_WEB_PORT 覆盖）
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
API_PORT = int(os.environ.get("E2E48B_API_PORT", "5382"))
WEB_PORT = int(os.environ.get("E2E48B_WEB_PORT", "8132"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run48B 测试日志保留冒烟"
RETENTION_KEY = "datasource_test_log_retention_days"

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


def _backend_py(code: str, db_path: Path) -> tuple[int, str]:
    """在 backend 目录、同一隔离库下跑一段后端代码（造数 / 清理 / 断言审计）。"""
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["DATASAIL_JWT_SECRET"] = "run48b-smoke-secret-0123456789abcdef"
    r = subprocess.run(
        [VENV_PY, "-c", code],
        cwd=ROOT / "backend",
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    return r.returncode, r.stdout.strip() + r.stderr.strip()


# 后端造数/清理/审计查询脚本（同一隔离库；ORM 直连，绕过 API 造超期数据）
_SEED_AND_CLEAN = r"""
import json
from datetime import datetime, timedelta, timezone
from app import db as db_module
from app.models import AuditLog, DataSource, DataSourceTestLog
from app.scheduler import datasource_test_log_cleanup

db_module.configure("sqlite:///%(db)s")
now = datetime.now(timezone.utc).replace(tzinfo=None)

with db_module.SessionLocal() as db:
    ds = db.query(DataSource).filter(DataSource.name == "Run48B 冒烟数据源").first()
    if ds is None:
        ds = DataSource(name="Run48B 冒烟数据源", db_type="sqlite")
        db.add(ds)
        db.commit()

    # 造两条测试日志：100 天前（超期）+ 10 天前（窗口内），created_at 显式控制
    if db.query(DataSourceTestLog).count() == 0:
        db.add_all([
            DataSourceTestLog(datasource_id=ds.id, ok=True, detail="", ip="127.0.0.1",
                              created_at=now - timedelta(days=100)),
            DataSourceTestLog(datasource_id=ds.id, ok=True, detail="", ip="127.0.0.1",
                              created_at=now - timedelta(days=10)),
        ])
        db.commit()

    result = datasource_test_log_cleanup(db)  # 未设键 → 回落 config 默认 90
    db.commit()

    remaining = db.query(DataSourceTestLog).count()
    audits = [
        {"action": a.action, "resource_type": a.resource_type, "deleted": (a.detail or {}).get("deleted")}
        for a in db.query(AuditLog).filter(AuditLog.action == "cleanup").all()
    ]
    print(json.dumps({"ds_id": ds.id, "result": result, "remaining": remaining, "audits": audits}, ensure_ascii=False))
"""

_SEED_OLD_ONLY = r"""
import json
from datetime import datetime, timedelta, timezone
from app import db as db_module
from app.models import DataSource, DataSourceTestLog
from app.scheduler import datasource_test_log_cleanup

db_module.configure("sqlite:///%(db)s")
now = datetime.now(timezone.utc).replace(tzinfo=None)

with db_module.SessionLocal() as db:
    ds = db.query(DataSource).filter(DataSource.name == "Run48B 冒烟数据源").first()
    db.add(DataSourceTestLog(datasource_id=ds.id, ok=True, detail="", ip="127.0.0.1",
                             created_at=now - timedelta(days=200)))
    db.commit()
    result = datasource_test_log_cleanup(db)
    db.commit()
    remaining = db.query(DataSourceTestLog).count()
    print(json.dumps({"result": result, "remaining": remaining}, ensure_ascii=False))
"""


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run48b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d48b-preview.config.ts"

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()
        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            f"    preview: {{\n"
            f"        port: {WEB_PORT},\n"
            "        host: '127.0.0.1',\n"
            "        strictPort: true,\n"
            "        proxy: {\n"
            f"            '/api': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
            "        },\n"
            "    },\n"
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
        env["DATASAIL_JWT_SECRET"] = f"run48b-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + API 前置断言 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # API 前置：GET 含新键且回落 config 默认 90（对齐 audit 口径）；0 = 不清理
        st, body = http("/api/settings/retention", token=admin_token)
        check("GET retention 含 datasource_test_log_retention_days", st == 200 and RETENTION_KEY in body, str(body))
        check("初始回落默认 90（config 默认）", st == 200 and body.get(RETENTION_KEY) == 90, str(body.get(RETENTION_KEY)))
        st, body2 = http(
            "/api/settings/retention", "PUT",
            {RETENTION_KEY: 90, "runs_retention_days": 15},
            admin_token,
        )
        check(
            "PUT 写 90（与 runs=15 共存）→ 回显",
            st == 200 and body2.get(RETENTION_KEY) == 90 and body2.get("runs_retention_days") == 15
            and body2.get("audit_retention_days") == 90,
            str(body2),
        )
        # 恢复默认（UI 侧再从 90 开始填 90，走完整用户路径；显式 0 留给「不清理」用例）
        http("/api/settings/retention", "PUT", {RETENTION_KEY: 90, "runs_retention_days": 0}, admin_token)

        # ---------- 2. 清理语义端到端：超期被清 / 窗口内保留 / audit 落痕 ----------
        rc, out = _backend_py(_SEED_AND_CLEAN % {"db": db_path}, db_path)
        data = {}
        try:
            data = json.loads(out[out.index("{"):out.rindex("}") + 1])
        except Exception:
            pass
        check("后端造数 + 清理调用成功", rc == 0, out[-300:])
        check(
            "清理按默认 90 天：超期 1 条被清",
            data.get("result") == {"deleted": 1, "retention_days": 90},
            str(data.get("result")),
        )
        check("窗口内记录保留（剩 1 条）", data.get("remaining") == 1, str(data.get("remaining")))
        audits = data.get("audits") or []
        check(
            "audit 落 cleanup/datasource_test_log（deleted=1）",
            any(a.get("action") == "cleanup" and a.get("resource_type") == "datasource_test_log" and a.get("deleted") == 1 for a in audits),
            str(audits),
        )

        # 前端测试历史列表行为不变：只剩窗口内那条
        ds_id = data.get("ds_id") or 1
        st, hist = http(f"/api/datasources/{ds_id}/test-history", token=admin_token)
        check(
            "测试历史端点只剩窗口内记录（行为不变）",
            st == 200 and isinstance(hist, list) and len(hist) == 1,
            str(hist)[:200],
        )

        # ---------- 3. retention=0 不清理（配置变更生效：PUT 0 → 跳过） ----------
        st, body3 = http("/api/settings/retention", "PUT", {RETENTION_KEY: 0}, admin_token)
        check("PUT 0 回显（0 = 不清理）", st == 200 and body3.get(RETENTION_KEY) == 0, str(body3.get(RETENTION_KEY)))
        rc2, out2 = _backend_py(_SEED_OLD_ONLY % {"db": db_path}, db_path)
        data2 = {}
        try:
            data2 = json.loads(out2[out2.index("{"):out2.rindex("}") + 1])
        except Exception:
            pass
        check("retention=0 时清理跳过（skipped）", data2.get("result") == {"deleted": 0, "retention_days": 0, "skipped": True}, str(data2.get("result")))
        check("retention=0 时超期记录保留", data2.get("remaining") == 2, str(data2.get("remaining")))

        # 恢复 90（UI 断言默认值用）
        http("/api/settings/retention", "PUT", {RETENTION_KEY: 90}, admin_token)

        # ---------- 4. UI：设置页该项默认 90 → 填 90 保存 → 刷新保留 ----------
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
            page.goto(BASE + "/#/settings")
            page.wait_for_selector("text=数据保留", timeout=10000)
            page.click("text=数据保留")
            inp = page.locator(f'[data-testid="retention-{RETENTION_KEY}"]')
            inp.wait_for(timeout=10000)

            # 该项出现 + 同布局（数字输入 + 「天（0 = 不清理）」后缀）+ 默认 90
            row = page.locator("div", has_text="数据源测试日志保留天数").last
            check("设置页出现「数据源测试日志保留天数」项", row.count() > 0)
            check("该项默认 90（config 默认）", inp.input_value() == "90", inp.input_value())
            suffix_ok = False
            try:
                suffix_ok = "天（0 = 不清理）" in inp.locator("xpath=..").inner_text()
            except Exception:
                pass
            check("与既有项同布局（天（0 = 不清理）后缀）", suffix_ok)
            check(
                "既有四项仍完整（运行/通知/审计/投递）",
                page.locator('[data-testid="retention-runs_retention_days"]').count() == 1
                and page.locator('[data-testid="retention-notifications_retention_days"]').count() == 1
                and page.locator('[data-testid="retention-audit_retention_days"]').count() == 1
                and page.locator('[data-testid="retention-webhook_deliveries_retention_days"]').count() == 1,
            )

            # 填 90 → 保存 → toast
            inp.fill("90")
            page.click("button:has-text('保存')")
            try:
                page.wait_for_selector("text=数据保留策略已保存", timeout=8000)
                check("保存成功 toast「数据保留策略已保存」", True)
            except Exception:
                check("保存成功 toast「数据保留策略已保存」", False, "未出现 toast")

            st, body4 = http("/api/settings/retention", token=admin_token)
            check("API 复核 UI 保存值 90", st == 200 and body4.get(RETENTION_KEY) == 90, str(body4.get(RETENTION_KEY)))

            # 刷新保留：reload 后重新点「数据保留」→ 输入框回显 90（服务端持久化，刷新不丢）
            page.reload()
            page.wait_for_selector("text=数据保留", timeout=10000)
            page.click("text=数据保留")
            page.wait_for_selector(f'[data-testid="retention-{RETENTION_KEY}"]', timeout=10000)
            check("刷新后回显 90（保留持久化）", inp.input_value() == "90", inp.input_value())
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        for pth in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm"), preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
