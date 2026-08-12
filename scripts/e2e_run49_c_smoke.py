#!/usr/bin/env python3
"""Run49-C 冒烟：流程复制可携带测试用例 / Webhook / 调度（配套资产不丢）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5383/8133，Run48 段 5381-5385/8131-8135 已用，本轮沿用 5383/8133 自管，
避开用户 :8000/:8777），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run49-C 验收）：
1) API 层：建数据源 + 流程 + 发布 v1；建 2 条用例（嵌套 params + expected）、
   webhook（带签名密钥 + 校验请求头）、调度（cron/时区/enabled=true）；
2) 三携复制：副本测试用例 params/expected 深拷贝等价、结果字段重置；webhook
   token_hash/secret 与源不同（重新生成）且状态端点可用（200）；调度 cron/tz/
   enabled 一致、next_run_at=None 休眠不触发；
3) 全 false（缺省）复制 = 旧版行为：零资产携带；
4) 源流程不受影响：用例数量 / webhook token_hash / 调度 next_run_at 原样；
5) UI 层：流程编辑器「另存为副本」弹窗（三勾选框，默认不勾）→ 全勾确认 →
   跳转副本编辑器；全程 0 JS error / 0 pageerror；
6) 结束清理（进程 + 临时库含 wal/shm + 预览配置）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run49_c_smoke.py
（端口可用环境变量 E2E49C_API_PORT / E2E49C_WEB_PORT 覆盖）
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
API_PORT = int(os.environ.get("E2E49C_API_PORT", "5383"))
WEB_PORT = int(os.environ.get("E2E49C_WEB_PORT", "8133"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run49C 复制携带资产冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 30, headers: dict | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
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


def _login(username: str, password: str) -> tuple[int, dict]:
    return http("/api/auth/login", "POST", {"username": username, "password": password})


def _backend_py(code: str, db_path: Path, secret: str) -> tuple[int, str]:
    """在 backend 目录、同一隔离库下跑一段后端代码（ORM 读 token_hash/secret）。"""
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["DATASAIL_JWT_SECRET"] = secret
    r = subprocess.run(
        [VENV_PY, "-c", code],
        cwd=ROOT / "backend",
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    return r.returncode, r.stdout.strip() + r.stderr.strip()


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run49c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d49c-preview.config.ts"
    ext_db = Path(f"/tmp/datasail_run49c_ext_{stamp}.db")

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview ----------
        for pth in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm"), ext_db):
            if pth.exists():
                pth.unlink()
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
        env["DATASAIL_JWT_SECRET"] = f"run49c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 登录（O4 首登改密适配）+ 建数据源 / 流程 / 发布 ----------
        st, login = _login("admin", "admin123")
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（清标志）", st == 200)
            st, login2 = _login("admin", "admin123")
            admin_token = login2.get("access_token", "")
        check("管理员登录成功", bool(admin_token))

        # 外部 sqlite 库（数据源节点用）
        conn = __import__("sqlite3").connect(ext_db)
        conn.executescript(
            "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);"
            "INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');"
            "INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');"
        )
        conn.commit()
        conn.close()

        st, ds = http("/api/datasources", "POST", {"name": "示例库", "db_type": "sqlite", "options": {"path": str(ext_db)}}, admin_token)
        check("建数据源 201", st == 201, str(ds)[:80])
        dsl = {
            "nodes": [
                {
                    "id": "n1", "type": "sql_source", "label": "查客户",
                    "config": {
                        "datasource_id": ds.get("id", 1),
                        "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}'",
                        "params": {"city": "input.city"},
                    },
                },
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, flow = http("/api/flows", "POST", {"name": "城市客户查询", "description": "冒烟专用", "dsl": dsl, "tags": ["smoke49c"]}, admin_token)
        check("建流程 201", st == 201, str(flow)[:80])
        flow_id = flow["id"]
        st, pub = http(f"/api/flows/{flow_id}/publish", "POST", token=admin_token)
        check("发布 v1", st == 200 and pub.get("version") == "v1", str(pub)[:80])

        # ---------- 2. 建配套资产：2 用例 + webhook（secret+校验头）+ 调度 ----------
        nested_params = {"city": "Beijing", "nested": {"arr": [1, 2, 3], "s": "值"}}
        expected = {"records": [{"name": "Alice", "amount": 1200.0}], "count": 1}
        st, c1 = http(f"/api/flows/{flow_id}/testcases", "POST", {"name": "北京客", "params": nested_params, "expected": expected}, admin_token)
        st2, c2 = http(f"/api/flows/{flow_id}/testcases", "POST", {"name": "上海客", "params": {"city": "Shanghai"}}, admin_token)
        check("建 2 条测试用例", st == 201 and st2 == 201, f"{c1.get('id')},{c2.get('id')}")

        st, wh = http(
            f"/api/flows/{flow_id}/webhook", "POST",
            {"require_header_name": "X-Hook-Token", "require_header_value": "smoke49c-secret"},
            admin_token,
        )
        check("建 webhook（带签名密钥+校验头）", st == 200 and wh.get("token") and wh.get("secret"), str(wh)[:100])

        st, sched = http(
            "/api/schedules", "POST",
            {"name": "冒烟定时", "flow_id": flow_id, "version": "v1", "cron": "30 2 * * *", "tz": "America/New_York", "params": {"city": "Beijing"}, "enabled": True},
            admin_token,
        )
        check("建调度（cron+时区+enabled）", st == 201 and sched.get("next_run_at") is not None, str(sched)[:100])
        src_sched_id = sched["id"]

        # ---------- 3. 三携复制 ----------
        st, copy = http(
            f"/api/flows/{flow_id}/duplicate", "POST",
            {"include_testcases": True, "include_webhook": True, "include_schedules": True},
            admin_token,
        )
        check("三携复制 201", st == 201, str(copy)[:80])
        copy_id = copy["id"]
        check("副本名带「（副本）」且草稿态", copy.get("name") == "城市客户查询（副本）" and copy.get("current_version") == "", str(copy.get("current_version")))

        st, cases = http(f"/api/flows/{copy_id}/testcases", token=admin_token)
        by_name = {c["name"]: c for c in cases} if isinstance(cases, list) else {}
        check(
            "副本用例 2 条且 params/expected 等价",
            st == 200 and len(by_name) == 2
            and by_name.get("北京客", {}).get("params") == nested_params
            and by_name.get("北京客", {}).get("expected") == expected
            and by_name.get("上海客", {}).get("params") == {"city": "Shanghai"},
            str([c["name"] for c in cases]) if isinstance(cases, list) else str(cases)[:80],
        )
        check(
            "副本用例结果字段重置（last_pass/last_run_at 为 None）",
            all(c.get("last_pass") is None and c.get("last_run_at") is None for c in (cases if isinstance(cases, list) else [])),
        )

        st, copy_wh = http(f"/api/flows/{copy_id}/webhook", token=admin_token)
        st_src_wh = http(f"/api/flows/{flow_id}/webhook", token=admin_token)[1]
        check(
            "副本 webhook 可用（状态 200 + enabled + 校验头继承）",
            st == 200 and copy_wh.get("enabled") is True
            and copy_wh.get("require_header_configured") is True
            and copy_wh.get("require_header_name") == "X-Hook-Token",
            str(copy_wh)[:120],
        )
        check(
            "副本 webhook token_prefix / secret_prefix 与源不同（重新生成）",
            copy_wh.get("token_prefix") and copy_wh.get("token_prefix") != st_src_wh.get("token_prefix")
            and copy_wh.get("secret_prefix") and copy_wh.get("secret_prefix") != st_src_wh.get("secret_prefix"),
            f"src={st_src_wh.get('token_prefix')} dst={copy_wh.get('token_prefix')}",
        )

        # 直读库校验 token_hash / secret 均不与源相同
        _DUMP_HASHES = r"""
import json
from app import db as db_module
from app.models import FlowWebhook
from app.security import decrypt_secret
db_module.configure("sqlite:///%(db)s")
out = {}
with db_module.SessionLocal() as s:
    for w in s.query(FlowWebhook).all():
        out[w.flow_id] = {"token_hash": w.token_hash, "secret_plain": decrypt_secret(w.secret_enc) if w.secret_enc else None}
print(json.dumps(out, ensure_ascii=False))
"""
        rc, out = _backend_py(_DUMP_HASHES % {"db": db_path}, db_path, env.get("DATASAIL_JWT_SECRET", ""))
        hashes = json.loads(out.splitlines()[-1]) if rc == 0 and out.strip() else {}
        src_h = hashes.get(str(flow_id), {})
        dst_h = hashes.get(str(copy_id), {})
        check(
            "token_hash / secret 明文均与源不同（防旧密钥随复制泄露）",
            bool(src_h.get("token_hash") and dst_h.get("token_hash"))
            and src_h["token_hash"] != dst_h["token_hash"]
            and src_h.get("secret_plain") and dst_h.get("secret_plain")
            and src_h["secret_plain"] != dst_h["secret_plain"],
            f"src_hash={str(src_h.get('token_hash'))[:12]}… dst_hash={str(dst_h.get('token_hash'))[:12]}…",
        )
        # 源 webhook 仍可用：带校验头用源明文 token 触发一次
        st, trig = http(f"/api/webhook/{wh['token']}", "POST", {"city": "Beijing"}, headers={"X-Hook-Token": "smoke49c-secret"})
        check("源 webhook 触发可用（复制后源不受影响）", st == 200, str(trig)[:80])

        st, scheds = http("/api/schedules", token=admin_token)
        mine = [s for s in scheds if s.get("flow_id") == copy_id] if isinstance(scheds, list) else []
        check(
            "副本调度 cron/tz/enabled 一致 + next_run_at=None 休眠",
            len(mine) == 1
            and mine[0]["cron"] == "30 2 * * *"
            and mine[0]["tz"] == "America/New_York"
            and mine[0]["enabled"] is True
            and mine[0]["next_run_at"] is None,
            str(mine[0])[:160] if mine else "无副本调度",
        )
        orig = next((s for s in scheds if s.get("id") == src_sched_id), {}) if isinstance(scheds, list) else {}
        check(
            "源调度不受影响（next_run_at 原样保留）",
            bool(orig.get("next_run_at")) and orig.get("cron") == "30 2 * * *",
            str(orig.get("next_run_at")),
        )

        # ---------- 4. 缺省复制 = 旧版行为（零资产携带） ----------
        st, bare = http(f"/api/flows/{flow_id}/duplicate", "POST", {}, admin_token)
        bare_id = bare.get("id")
        st_c, cases_bare = http(f"/api/flows/{bare_id}/testcases", token=admin_token)
        st_w, _ = http(f"/api/flows/{bare_id}/webhook", token=admin_token)
        st_s, scheds2 = http("/api/schedules", token=admin_token)
        bare_scheds = [s for s in scheds2 if s.get("flow_id") == bare_id] if isinstance(scheds2, list) else []
        check(
            "缺省复制（旧行为）：零用例 / 无 webhook / 无调度",
            st == 201 and st_c == 200 and cases_bare == [] and st_w == 404 and len(bare_scheds) == 0,
            f"cases={len(cases_bare) if isinstance(cases_bare, list) else '?'} wh={st_w}",
        )

        # 审计 detail 记录携带项
        st, audits = http("/api/admin/audit-logs?page_size=30", token=admin_token)
        hit = next(
            (i["detail"] for i in audits.get("items", []) if i.get("resource_id") == copy_id and i.get("action") == "duplicate"),
            {},
        )
        check(
            "审计 detail 记录携带项（testcases=2/webhook/schedules=1）",
            hit.get("testcases") == 2 and hit.get("webhook") is True and hit.get("schedules") == 1,
            str(hit)[:120],
        )

        # ---------- 5. UI：编辑器「另存为副本」弹窗三勾选框 ----------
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
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_selector('[data-testid="ribbon-tab-file"]', timeout=15000)
            page.click('[data-testid="ribbon-tab-file"]')
            page.wait_for_selector("text=另存为副本", timeout=8000)
            page.click("text=另存为副本")
            page.wait_for_selector("text=复制测试用例", timeout=8000)
            check("编辑器「另存为副本」弹出携带项弹窗", page.locator("text=复制 Webhook").count() >= 1 and page.locator("text=复制定时任务").count() >= 1)
            checks = page.locator('.ds-modal-in input[type="checkbox"]')
            check("弹窗三个勾选框默认不勾选", checks.count() == 3 and all(not checks.nth(i).is_checked() for i in range(3)), f"count={checks.count()}")
            for i in range(3):
                checks.nth(i).check()
            page.locator('.ds-modal-in button:has-text("创建副本")').click()
            try:
                # UI 复制会新建一个独立副本（非 API 段的 copy_id），验证跳转到「非源流程」的编辑器
                page.wait_for_url(lambda u: "/flows/" in u and f"/flows/{flow_id}" not in u, timeout=10000)
                check("确认后跳转副本编辑器（新 id）", True, page.url)
            except Exception:
                check("确认后跳转副本编辑器（新 id）", False, page.url)
            page.wait_for_timeout(1500)
            check("副本编辑器打开无报错", "/flows/" in page.url and not page_errors, f"pg={page_errors[:1]}")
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
        for pth in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm"), ext_db, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
