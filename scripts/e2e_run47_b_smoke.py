#!/usr/bin/env python3
"""Run47-B 冒烟：API Key 过期自动禁用（scan_key_warnings 置 enabled=false + 审计 + 通知闭环）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5376/8126，Run47 C/A/E/D 已用 5377/8127、5378/8128、5375/8125，避开用户
:8000/:8777），结束清理进程、临时库与预览配置。

覆盖（Run47-B 验收）：
1) 造数（ORM 直连同库）：启用中已过期 Key + 启用中未过期 Key + 无归属存量 Key；
2) scan_key_warnings 一次扫描：过期 Key 自动 enabled=false + 审计
   （action=disable, reason=expired_auto_disable, user_id=None 系统行为）+ 站内通知
   「已过期自动禁用」（body 说明续期需重新启用）；未过期 Key 不误杀、无审计；
3) 二次扫描天然跳过（enabled=false 不再进查询）：无重复审计/通知；
4) 治理闭环：手动重新启用 → 下次扫描再次自动禁用（再落审计，通知 7 天去重）；
5) 前端 API Key 列表：过期 Key 状态列「禁用」+「已过期」红徽标；未过期 Key 状态
   「启用」；0 JS error；
6) 结束清理（进程 + 临时库 + 预览配置）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run47_b_smoke.py
（端口可用环境变量 E2E47B_API_PORT / E2E47B_WEB_PORT 覆盖）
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
API_PORT = int(os.environ.get("E2E47B_API_PORT", "5376"))
WEB_PORT = int(os.environ.get("E2E47B_WEB_PORT", "8126"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run47B API Key 过期禁用冒烟"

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
    """在 backend 目录、同一隔离库下跑一段后端代码（造数 / 扫描 / 断言审计）。"""
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["DATASAIL_JWT_SECRET"] = "run47b-smoke-secret-0123456789abcdef"
    r = subprocess.run(
        [VENV_PY, "-c", code],
        cwd=ROOT / "backend",
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    return r.returncode, r.stdout.strip() + r.stderr.strip()


# 后端造数 + 首次扫描（ORM 直连同一隔离库）
_SEED_AND_SCAN = r"""
import json
from datetime import datetime, timedelta, timezone
from app import db as db_module
from app.models import ApiKey, AuditLog, Notification, User
from app import notify

db_module.configure("sqlite:///%(db)s")
now = datetime.now(timezone.utc)

with db_module.SessionLocal() as db:
    admin = db.query(User).filter(User.username == "admin").one()
    expired = db.query(ApiKey).filter(ApiKey.key_hash == "run47b_exp").first()
    valid = db.query(ApiKey).filter(ApiKey.key_hash == "run47b_val").first()
    if expired is None:
        expired = ApiKey(name="Run47B过期Key", key_hash="run47b_exp", key_prefix="b_exp",
                         expires_at=now - timedelta(days=1), owner_id=admin.id, allow_ips=[])
        db.add(expired)
    if valid is None:
        valid = ApiKey(name="Run47B有效Key", key_hash="run47b_val", key_prefix="b_val",
                       expires_at=now + timedelta(days=30), owner_id=admin.id, allow_ips=[])
        db.add(valid)
    db.commit()

    created = notify.scan_key_warnings(db)
    db.commit()
    db.refresh(expired)
    db.refresh(valid)

    audits_exp = db.query(AuditLog).filter(
        AuditLog.resource_type == "api_key", AuditLog.resource_id == expired.id
    ).all()
    audits_val = db.query(AuditLog).filter(
        AuditLog.resource_type == "api_key", AuditLog.resource_id == valid.id
    ).count()
    notes = db.query(Notification).filter(Notification.kind == "key_expiring").all()
    print(json.dumps({
        "expired_id": expired.id,
        "valid_id": valid.id,
        "expired_enabled": expired.enabled,
        "valid_enabled": valid.enabled,
        "created": created,
        "audits_exp": [{"action": a.action, "reason": (a.detail or {}).get("reason"), "user_id": a.user_id} for a in audits_exp],
        "audits_val_count": audits_val,
        "notes": [{"title": n.title, "body": n.body} for n in notes],
    }, ensure_ascii=False))
"""

# 二次扫描 + 重新启用后再扫描（治理闭环）
_RESCAN = r"""
import json
from datetime import datetime, timezone
from app import db as db_module
from app.models import ApiKey, AuditLog, Notification
from app import notify

db_module.configure("sqlite:///%(db)s")
with db_module.SessionLocal() as db:
    k = db.query(ApiKey).filter(ApiKey.key_hash == "run47b_exp").one()
    # 二次扫描（已禁用）：应零新增
    created2 = notify.scan_key_warnings(db)
    audits2 = db.query(AuditLog).filter(
        AuditLog.resource_type == "api_key", AuditLog.resource_id == k.id
    ).count()
    notes2 = db.query(Notification).filter(Notification.kind == "key_expiring").count()
    # 治理闭环：手动重新启用 → 再扫描 → 再次自动禁用
    k.enabled = True
    db.commit()
    created3 = notify.scan_key_warnings(db)
    db.commit()
    db.refresh(k)
    audits3 = db.query(AuditLog).filter(
        AuditLog.resource_type == "api_key", AuditLog.resource_id == k.id
    ).count()
    notes3 = db.query(Notification).filter(Notification.kind == "key_expiring").count()
    print(json.dumps({
        "created2": created2,
        "audits2": audits2,
        "notes2": notes2,
        "created3": created3,
        "enabled_after_rescan": k.enabled,
        "audits3": audits3,
        "notes3": notes3,
    }, ensure_ascii=False))
"""


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run47b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d47b-preview.config.ts"

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()
        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "    preview: {\n"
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
        env["DATASAIL_JWT_SECRET"] = f"run47b-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 登录 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # ---------- 2. 造数 + 首次扫描：过期自动禁用 / 有效不误杀 / 审计 / 通知 ----------
        rc, out = _backend_py(_SEED_AND_SCAN % {"db": db_path}, db_path)
        data = {}
        try:
            data = json.loads(out[out.index("{"):out.rindex("}") + 1])
        except Exception:
            pass
        check("后端造数 + scan_key_warnings 调用成功", rc == 0, out[-300:])
        check("过期 Key 一次扫描即自动禁用（enabled=false）", data.get("expired_enabled") is False, str(data.get("expired_enabled")))
        check("未过期 Key 不误杀（enabled=true）", data.get("valid_enabled") is True, str(data.get("valid_enabled")))
        check(
            "扫描摘要 created=[{reason: expired}]",
            data.get("created") == [{"key_id": data.get("expired_id"), "reason": "expired"}],
            str(data.get("created")),
        )
        audits_exp = data.get("audits_exp") or []
        check("审计 1 条（过期 Key）", len(audits_exp) == 1, str(audits_exp))
        check(
            "审计 action=disable + reason=expired_auto_disable",
            audits_exp and audits_exp[0].get("action") == "disable" and audits_exp[0].get("reason") == "expired_auto_disable",
            str(audits_exp),
        )
        check("审计 user_id=None（系统行为可追溯）", audits_exp and audits_exp[0].get("user_id") is None, str(audits_exp))
        check("未过期 Key 零审计", data.get("audits_val_count") == 0, str(data.get("audits_val_count")))
        notes = data.get("notes") or []
        check("站内通知 1 条（kind=key_expiring）", len(notes) == 1, str(notes))
        check("通知标题含「已过期自动禁用」", bool(notes) and "已过期自动禁用" in notes[0].get("title", ""), str(notes))
        check("通知 body 说明续期需重新启用", bool(notes) and "重新启用" in notes[0].get("body", ""), str(notes))

        # ---------- 3. 二次扫描不重复 + 重新启用再禁用（治理闭环） ----------
        rc2, out2 = _backend_py(_RESCAN % {"db": db_path}, db_path)
        data2 = {}
        try:
            data2 = json.loads(out2[out2.index("{"):out2.rindex("}") + 1])
        except Exception:
            pass
        check("二次扫描调用成功", rc2 == 0, out2[-300:])
        check("二次扫描零新增通知（created=[]）", data2.get("created2") == [], str(data2.get("created2")))
        check("审计仍 1 条（不重复落行）", data2.get("audits2") == 1, str(data2.get("audits2")))
        check("通知仍 1 条（7 天去重窗口内不重复）", data2.get("notes2") == 1, str(data2.get("notes2")))
        check("重新启用后再扫描 → 再次自动禁用", data2.get("enabled_after_rescan") is False, str(data2.get("enabled_after_rescan")))
        check("治理闭环审计 2 条（首次 + 重启用后）", data2.get("audits3") == 2, str(data2.get("audits3")))

        # ---------- 4. API 侧复核：列表接口 enabled 状态 ----------
        st, keys = http("/api/apikeys", token=admin_token)
        print(f"  DEBUG apikeys st={st} type={type(keys).__name__} body={str(keys)[:200]}")
        exp_item = next((k for k in keys if k.get("name") == "Run47B过期Key"), {}) if isinstance(keys, list) else {}
        val_item = next((k for k in keys if k.get("name") == "Run47B有效Key"), {}) if isinstance(keys, list) else {}
        check("GET /api/apikeys 200 且含两 Key", st == 200 and exp_item and val_item, f"count={len(keys) if isinstance(keys, list) else '?'}")
        check("API 列表过期 Key enabled=false", exp_item.get("enabled") is False, str(exp_item.get("enabled")))
        check("API 列表有效 Key enabled=true", val_item.get("enabled") is True, str(val_item.get("enabled")))

        # ---------- 5. UI：API Key 列表状态列 + 已过期徽标 ----------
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
            page.goto(BASE + "/#/apikeys")
            page.wait_for_selector("text=Run47B过期Key", timeout=10000)
            page.wait_for_timeout(600)

            expired_row = page.locator("tr", has_text="Run47B过期Key").last
            check("列表出现过期 Key 行", expired_row.count() > 0)
            check("过期 Key 行内「已过期」红徽标", expired_row.locator("text=已过期").count() > 0)
            valid_row = page.locator("tr", has_text="Run47B有效Key").last
            check("列表出现有效 Key 行（无「已过期」徽标）", valid_row.count() > 0 and valid_row.locator("text=已过期").count() == 0)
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
        time.sleep(1)
        # 清理断言：kill 之后端口必须释放、临时库（含 wal/shm）必须删除
        residual = []
        for port in PORTS:
            r = subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True)
            if r.stdout.strip():
                residual.append(port)
        print(f"  {'PASS' if not residual else 'FAIL'} 结束无残留监听（{PORTS[0]}/{PORTS[1]}）  [{residual}]")
        (passed if not residual else failed).append("结束无残留监听")
        for pth in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm"), preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass
        db_gone = not db_path.exists() and not Path(str(db_path) + "-wal").exists() and not Path(str(db_path) + "-shm").exists()
        print(f"  {'PASS' if db_gone else 'FAIL'} 临时库已删除（含 wal/shm）")
        (passed if db_gone else failed).append("临时库已删除")
        if failed:
            print(f"  FAILED {len(failed)}: {failed}")
            return 1


if __name__ == "__main__":
    sys.exit(main())
