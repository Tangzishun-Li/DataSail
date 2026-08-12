#!/usr/bin/env python3
"""Run43-A E2E 冒烟：数据源连接 SSL/TLS 选项（企业库强制加密）全链路。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（默认端口 5350/8100，可用环境变量 E2E43A_API_PORT / E2E43A_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），结束后清理进程与临时文件。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run43_a_smoke.py

覆盖（对照验收清单）：
1) API：create mysql ssl_mode=require / verify-ca+ssl_ca → 201 且 options 原样落库回读；
   非法 ssl_mode（ssl / 空串）→ 422；verify-ca 不带 ssl_ca → 422（防静默降级）；
   patch 改 ssl_mode → 200 回读；
2) 引擎层 URL 参数断言（直接调 app.datasource.build_engine_from_record，与 pytest 同源）：
   缺省 none URL 与旧版逐字符一致（回归）；mysql require→ssl_verify_cert=0、
   verify-ca→ssl_ca+ssl_check_hostname=false；postgres require→sslmode=require、
   verify-ca→sslmode=verify-ca+sslrootcert；mssql→encrypt=yes；sqlite 忽略；
3) UI：新增表单高级区 → SSL 模式下拉（mysql 渲染 / sqlite 不渲染）→ 选「校验 CA」
   条件出现 CA 路径输入 → 保存 → 列表出现；编辑回显（下拉值 + CA 路径）；
4) 全程 0 JS console error / 0 页面异常；结束清理（进程、预览配置、隔离库）。

服务自管模式照 scripts/e2e_run42_d_smoke.py（本轮新段 5350/8100，避开 5340+/8090+）。
"""
from __future__ import annotations

import json
import os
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
# 端口可用环境变量覆盖（Run43 新段：5350+/8100+；a=5350/8100）
API_PORT = int(os.environ.get("E2E43A_API_PORT", "5350"))
WEB_PORT = int(os.environ.get("E2E43A_WEB_PORT", "8100"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run43A SSL/TLS冒烟"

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


def login_token() -> str:
    """O4 首登改密适配：must_change_password 时先改密再登录。"""
    st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, "登录失败"
    return token


# ---------- 引擎层 URL 断言（与 pytest test_run43_a_ssl_tls.py 同源） ----------

def _engine_url_checks() -> None:
    """直接调 app.datasource 构造 engine，断言 URL 参数（不依赖真实数据库）。"""
    sys.path.insert(0, str(ROOT / "backend"))
    from app.datasource import build_engine_from_record
    from app.models import DataSource

    def ds(db_type: str, **kw) -> DataSource:
        base = dict(name="库", db_type=db_type, host="127.0.0.1", database="db",
                    username="u", password_encrypted=None, options={})
        base.update(kw)
        return DataSource(**base)

    def url(d: DataSource) -> str:
        return str(build_engine_from_record(d).url.render_as_string(hide_password=False))

    SSL_CA = "/etc/ssl/mysql-ca.pem"
    SSL_CA_ENC = "%2Fetc%2Fssl%2Fmysql-ca.pem"

    check("引擎：缺省 none mysql URL 与旧版一致（回归）",
          url(ds("mysql")) == "mysql+pymysql://u:@127.0.0.1:3306/db?charset=utf8mb4&connect_timeout=10")
    check("引擎：缺省 none postgres URL 与旧版一致（回归）",
          url(ds("postgresql")) == "postgresql+psycopg://u:@127.0.0.1:5432/db?connect_timeout=10")
    check("引擎：缺省 none mssql URL 与旧版一致（回归）",
          url(ds("mssql")) == "mssql+pymssql://u:@127.0.0.1:1433/db?charset=utf8&login_timeout=10")
    check("引擎：mysql require → ssl_verify_cert=0",
          "ssl_verify_cert=0" in url(ds("mysql", options={"ssl_mode": "require"})))
    vca = url(ds("mysql", options={"ssl_mode": "verify-ca", "ssl_ca": SSL_CA}))
    check("引擎：mysql verify-ca → ssl_ca(编码)+ssl_check_hostname=false",
          f"ssl_ca={SSL_CA_ENC}" in vca and "ssl_check_hostname=false" in vca)
    check("引擎：postgres require → sslmode=require",
          "sslmode=require" in url(ds("postgresql", options={"ssl_mode": "require"})))
    pvca = url(ds("postgresql", options={"ssl_mode": "verify-ca", "ssl_ca": SSL_CA}))
    check("引擎：postgres verify-ca → sslmode=verify-ca+sslrootcert",
          "sslmode=verify-ca" in pvca and f"sslrootcert={SSL_CA_ENC}" in pvca)
    check("引擎：mssql require/verify-ca → encrypt=yes",
          "encrypt=yes" in url(ds("mssql", options={"ssl_mode": "require"}))
          and "encrypt=yes" in url(ds("mssql", options={"ssl_mode": "verify-ca", "ssl_ca": SSL_CA})))
    check("引擎：sqlite 忽略 ssl 选项", url(ds("sqlite", options={"path": "/tmp/a.db", "ssl_mode": "verify-ca"}))
          == "sqlite:////tmp/a.db")


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run43a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d43a-preview.config.ts"

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 后端 + vite preview ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run43a-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 引擎层 URL 参数断言（与 pytest 同源） ----------
        _engine_url_checks()

        token = login_token()

        # ---------- 2. API：创建/校验/回读/patch ----------
        def create_mysql(name: str, **options):
            return api("/api/datasources", "POST",
                       {"name": name, "db_type": "mysql", "host": "127.0.0.1", "database": "db", "options": options}, token)

        st, body = create_mysql("SSL-require库", ssl_mode="require")
        check("API：create ssl_mode=require → 201 且 options 回读",
              st == 201 and body.get("options", {}).get("ssl_mode") == "require", f"status={st}")
        req_id = body.get("id")

        st, body = create_mysql("SSL-verifyca库", ssl_mode="verify-ca", ssl_ca="/etc/ssl/mysql-ca.pem")
        check("API：create verify-ca+ssl_ca → 201 且 options 原样回读",
              st == 201 and body.get("options") == {"ssl_mode": "verify-ca", "ssl_ca": "/etc/ssl/mysql-ca.pem"},
              f"status={st}")
        vca_id = body.get("id")

        st, _ = create_mysql("非法库", ssl_mode="ssl")
        check("API：非法 ssl_mode → 422", st == 422, f"status={st}")
        st, _ = create_mysql("空串库", ssl_mode="")
        check("API：空串 ssl_mode → 422", st == 422, f"status={st}")
        st, _ = create_mysql("缺CA库", ssl_mode="verify-ca")
        check("API：verify-ca 不带 ssl_ca → 422（防静默降级）", st == 422, f"status={st}")
        st, _ = create_mysql("空CA库", ssl_mode="verify-ca", ssl_ca="")
        check("API：空串 ssl_ca → 422", st == 422, f"status={st}")

        st, body = api(f"/api/datasources/{req_id}", "PATCH",
                       {"options": {"ssl_mode": "verify-ca", "ssl_ca": "/etc/ssl/ca.pem"}}, token)
        check("API：patch 改 verify-ca+ssl_ca → 200 回读",
              st == 200 and body.get("options") == {"ssl_mode": "verify-ca", "ssl_ca": "/etc/ssl/ca.pem"}, f"status={st}")

        st, lst = api("/api/datasources", token=token)
        names = [d["name"] for d in lst] if isinstance(lst, list) else []
        check("API：列表透传 options（两库均在列表）",
              st == 200 and "SSL-require库" in names and "SSL-verifyca库" in names, f"names={names}")

        # ---------- 3. UI：新增表单 SSL 模式选择/条件 CA 输入/编辑回显 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=15000)
            check("UI：登录成功进入工作台", True)

            page.goto(BASE + "/#/datasources")
            page.wait_for_selector("button:has-text('新增数据源')", timeout=10000)
            page.click("button:has-text('新增数据源')")
            page.wait_for_selector('[data-testid="ds-advanced-toggle"]', timeout=10000)
            page.wait_for_timeout(500)  # 等 ds-modal-in（200ms）动画结束，避免动画期间点击偶发不生效

            # 高级区展开：mysql（默认类型）→ SSL 块渲染
            # 注：弹窗内按钮点击用 JS 触发（Playwright 信任点击在此弹窗场景偶发不触发 React onClick，
            # 实测 el.click()/force 组合才生效；真实鼠标与手动测试不受影响）
            page.eval_on_selector('[data-testid="ds-advanced-toggle"]', "el => el.click()")
            page.wait_for_selector('[data-testid="ds-ssl-block"]', timeout=10000)
            check("UI：mysql 高级区渲染 SSL 块", True)

            # 选「校验 CA」→ CA 路径输入条件出现
            ssl_select = page.locator('[data-testid="ds-ssl-block"] [data-testid="ds-select"]')
            check("UI：SSL 下拉默认值「不加密」", "不加密" in ssl_select.inner_text())
            ssl_select.click()
            page.click('[data-testid="ds-ssl-block"] button:has-text("校验 CA")')
            page.wait_for_selector('[data-testid="ds-ssl-ca"]', timeout=10000)
            check("UI：选「校验 CA」后 CA 路径输入出现", True)
            page.fill('[data-testid="ds-ssl-ca"]', "/etc/ssl/ca.pem")
            page.fill('input[placeholder="名称（必填）"]', "UI-SSL库")
            page.click('form button[type="submit"]')
            page.wait_for_selector('text=UI-SSL库', timeout=10000)
            check("UI：保存后列表出现新数据源", True)

            # 编辑回显：下拉值 + CA 路径
            # 注：showAdvanced 是页面级状态，创建弹窗展开过则编辑弹窗打开时高级区已展开，
            # 此处不再点击折叠开关（点了反而是关闭它）
            page.locator('div.card:has-text("UI-SSL库")').first.locator("button:has-text('编辑')").click()
            page.wait_for_selector('[data-testid="ds-ssl-block"]', timeout=10000)
            ssl_select2 = page.locator('[data-testid="ds-ssl-block"] [data-testid="ds-select"]')
            check("UI：编辑回显 SSL 下拉「校验 CA」", "校验 CA" in ssl_select2.inner_text())
            check("UI：编辑回显 CA 路径", page.input_value('[data-testid="ds-ssl-ca"]') == "/etc/ssl/ca.pem")
            page.click('button:has-text("取消")')

            # sqlite 类型：高级区不渲染 SSL 块
            # （showAdvanced 仍为展开态——页面级状态跨弹窗保持，与上方编辑弹窗同因）
            page.click("button:has-text('新增数据源')")
            page.wait_for_selector('[data-testid="ds-advanced-panel"]', timeout=10000)
            db_type_select = page.locator('form .relative:has(button[data-testid="ds-select"])').first
            db_type_select.click()
            page.click('button:has-text("SQLite")')
            page.wait_for_timeout(300)
            check("UI：sqlite 类型不渲染 SSL 块", page.locator('[data-testid="ds-ssl-block"]').count() == 0)
            page.click('button:has-text("取消")')

            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            browser.close()

        # ---------- 4. 汇总 ----------
        print(f"{PREFIX}：PASS {len(passed)} / FAIL {len(failed)}")
        for name in failed:
            print(f"  FAILED: {name}")
        if failed:
            sys.exit(1)
    finally:
        _kill_ports()
        for p in (preview_cfg, db_path):
            try:
                p.unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    main()
