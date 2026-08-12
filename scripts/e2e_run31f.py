#!/usr/bin/env python3
"""Run31-F E2E 冒烟：数据源复制（快速克隆）全链路（全新隔离库 + O4 首登改密适配）。

覆盖（验收标准逐条）：
1) 全新库首登：admin/admin123 → must_change_password=true → 设置页安全 tab 改密
   （O4 首登改密适配：UI 内改密清标志，继续主流程）；
2) API 建 MySQL 数据源（带密码）→ UI 数据源页「复制」按钮 → 弹窗名称预填
   「xxx（副本）」可改名 → 确认复制 → 成功面板 + toast「密码未复制」+
   列表刷新出现「xxx（副本）」；
3) 一键跳转编辑：成功面板「去编辑新数据源」→ 编辑弹窗打开、密码输入框为空
   （placeholder=留空则保持原密码不变）；
4) API 侧断言：副本字段全量复制（host/port/database/username/db_type/options/
   tags）、password_encrypted 为空（直查隔离库）、健康状态不复制（未测试）、
   不存在 id 404、改名覆盖生效；
5) 全程 0 JS error；结束清理（删除冒烟数据源 + 端口 5300/8050 + 临时隔离库）。

用法（双模式）：
- 自管模式（默认，无参数）：脚本自行启动全新隔离库后端（uvicorn :5300）+ 前端
  （vite dev :8050，VITE_API_BASE 直连后端），健康检查就绪后跑冒烟，结束自动清理；
  端口 5300/8050 被占用时退出码 2（不自杀他人进程）；
- 外部模式：传入 [base_url] [api_url] [meta_db]，由 INTEG 驱动脚本接管服务生命周期。

前置: /Users/litz/codespace/DataSail/.venv/bin/python3（playwright + jwt + 后端依赖）；
自管模式另需 frontend/node_modules（worktree 下可软链主树 node_modules）。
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

from playwright.sync_api import sync_playwright

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

# 自管模式端口（可用环境变量覆盖，避免与并行 worker 的 5300/8050 冲突）
BPORT = int(os.environ.get("RUN31F_BPORT", "5300"))
FPORT = int(os.environ.get("RUN31F_FPORT", "8050"))

BASE = sys.argv[1] if len(sys.argv) > 1 else f"http://127.0.0.1:{FPORT}"
API = sys.argv[2] if len(sys.argv) > 2 else f"http://127.0.0.1:{BPORT}"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run31f_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）

PASSWORD = "admin123"
# O4 首登改密：新密码必须与旧密码不同（changePassword 校验拦截同密码）
NEW_PWD = "Run31fPass2026"
JWT_SECRET = "run31f-secret-0123456789abcdef"

SRC_NAME = "Run31F冒烟-源库"
COPY_NAME = "Run31F冒烟-源库（副本）"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 60):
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
        raw = e.read() or b"null"
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw[:200].decode("utf-8", "replace")}


# ---------- 自管模式：进程生命周期 ----------

def _port_busy(port: int) -> bool:
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
        return bool(out.stdout.strip())
    except Exception:
        return False


def _kill_port(port: int):
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
        for pid in out.stdout.split():
            try:
                os.killpg(int(pid), signal.SIGKILL)  # 进程组级击杀（npx 子进程树）
            except ProcessLookupError:
                pass
            except PermissionError:
                os.kill(int(pid), signal.SIGKILL)
    except Exception:
        pass


def _port_free(port: int, timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=5)
            if not out.stdout.strip():
                return True
        except Exception:
            return True
        time.sleep(0.5)
    return False


def _start_servers() -> list[subprocess.Popen]:
    if _port_busy(BPORT) or _port_busy(FPORT):
        print(f"  FAIL 端口 {BPORT}/{FPORT} 被占用（{BPORT if _port_busy(BPORT) else FPORT}），拒绝启动")
        sys.exit(2)
    time.sleep(1)

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{META_DB}"
    env["DATASAIL_JWT_SECRET"] = JWT_SECRET
    b_log = open(f"/tmp/run31f-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(BPORT), "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = f"http://127.0.0.1:{BPORT}"  # 前端直连本脚本后端（不经代理）
    f_log = open(f"/tmp/run31f-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", str(FPORT), "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run31f-backend-{os.getpid()}.log').read()[-800:]}")
    return [backend, frontend]


def _wait_ready(timeout: int = 150) -> bool:
    for _ in range(timeout):
        try:
            with urllib.request.urlopen(API + "/api/health", timeout=3) as r:
                b_ok = r.status == 200
        except Exception:
            b_ok = False
        try:
            with urllib.request.urlopen(BASE + "/", timeout=3) as r:
                f_ok = r.status == 200
        except Exception:
            f_ok = False
        if b_ok and f_ok:
            return True
        time.sleep(1)
    return False


def _stop_servers(procs: list[subprocess.Popen]):
    for p in procs:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except Exception:
            pass
    time.sleep(2)
    for p in procs:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except Exception:
            pass
    _kill_port(BPORT)
    _kill_port(FPORT)
    _port_free(BPORT)
    _port_free(FPORT)


def _db_cleanup():
    for path in (META_DB, META_DB + "-wal", META_DB + "-shm"):
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


# ---------- 冒烟主体 ----------

def main() -> int:
    procs: list[subprocess.Popen] = []
    src_id = 0
    if SELF_MANAGED:
        print(f"== Run31-F 自管模式：隔离库 {META_DB}，启动 {BPORT}/{FPORT} ==")
        if not os.path.exists(os.path.join(WORKTREE, "frontend", "node_modules")):
            print("  FAIL frontend/node_modules 缺失（自管模式需要；可软链主树 node_modules）")
            return 1
        procs = _start_servers()
        if not _wait_ready():
            print("  FAIL 服务健康检查超时（后端/api/health 或前端 / 未就绪）")
            _stop_servers(procs)
            return 1
        print("  INFO 后端 + 前端就绪")
    else:
        print(f"== Run31-F 外部模式：{BASE} / {API} / {META_DB} ==")

    try:
        # ---------- 0) 全新库首登（O4 改密适配前置） ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
        check("默认登录 200（全新库默认口令）", st == 200, str(st))
        check("登录响应 must_change_password=true（O4 新库首登）", login.get("must_change_password") is True)

        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # ---------- 1) O4 首登改密（UI 内完成，清标志后继续主流程） ----------
            page.goto(BASE + "/#/login")
            # 等待 React 挂载（冷启动 vite 预构建可能较慢）：登录按钮由 React 渲染，出现即已水合
            page.wait_for_selector("button:has-text('登录')", timeout=60000)
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", PASSWORD)
            page.click("button:has-text('登录')")
            # 登录成功 → SPA 跳转设置页安全 tab（O4 强制改密入口），再等横幅
            page.wait_for_url("**/#/settings**", timeout=30000)
            page.wait_for_selector("[data-testid=banner-must-change-password]", timeout=30000)
            page.fill("input[placeholder='请输入当前密码']", PASSWORD)
            page.fill("input[placeholder='设置新密码']", NEW_PWD)
            page.fill("input[placeholder='再次输入新密码']", NEW_PWD)
            page.click("button:has-text('修改密码')")
            page.wait_for_selector("text=密码已修改", timeout=20000)
            page.wait_for_selector("[data-testid=banner-must-change-password]", state="detached", timeout=20000)
            check("O4 改密成功、横幅消失", True)

        # API 侧重新登录拿 token（改密后的新密码）
        st, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": NEW_PWD})
        check("改密后 API 登录成功", st == 200, str(st))
        token = login2.get("access_token", "")

        # ---------- 2) API 建源数据源（MySQL 带密码，验证密码不复制） ----------
        st, src = http(
            "/api/datasources", "POST",
            {
                "name": SRC_NAME, "db_type": "mysql",
                "host": "db.run31f.internal", "port": 3307,
                "database": "orders31", "username": "dup_reader",
                "password": "SrcSecret#2026", "options": {"charset": "utf8mb4"},
                "tags": ["冒烟", "run31f"],
            },
            token,
        )
        check("API 建源数据源 201（带密码）", st == 201, str(st))
        src_id = src.get("id", 0)
        check("源数据源 id 有效", src_id > 0, str(src_id))

        # ---------- 3) 前置 API 断言：404 / 改名覆盖 ----------
        st, _ = http(f"/api/datasources/99999/duplicate", "POST", {}, token)
        check("不存在 id 复制 404", st == 404, str(st))
        st, renamed = http(f"/api/datasources/{src_id}/duplicate", "POST", {"name": "Run31F改名副本"}, token)
        check("请求体改名覆盖 201", st == 201 and renamed.get("name") == "Run31F改名副本", str(st))
        renamed_id = renamed.get("id", 0)
        # 清理改名副本（后续 UI 流程用默认后缀副本）
        st, _ = http(f"/api/datasources/{renamed_id}", "DELETE", token=token)
        check("清理改名副本 204", st == 204, str(st))

        # ---------- 4) UI：复制流程 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("button:has-text('登录')", timeout=60000)
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", NEW_PWD)
            page.click("button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=30000)
            page.wait_for_selector("[data-testid=dashboard-page]", timeout=30000)

            page.goto(BASE + "/#/datasources")
            page.wait_for_selector(f"[data-testid=ds-dup-{src_id}]", timeout=30000)
            check("数据源页出现源卡片（含复制按钮）", True)

            # 打开复制弹窗：名称预填「原名（副本）」
            page.click(f"[data-testid=ds-dup-{src_id}]")
            page.wait_for_selector("[data-testid=ds-dup-name]", timeout=10000)
            prefilled = page.input_value("[data-testid=ds-dup-name]")
            check("复制弹窗名称预填「原名（副本）」", prefilled == COPY_NAME, prefilled)

            # 确认复制 → 成功面板 + toast + 列表刷新
            page.click("[data-testid=ds-dup-confirm]")
            page.wait_for_selector("[data-testid=ds-dup-done]", timeout=15000)
            check("复制成功面板出现", True)
            done_text = page.locator("[data-testid=ds-dup-done]").inner_text()
            check("成功面板提示密码未复制", "密码未复制" in done_text and "重新填写" in done_text, done_text[:120])
            toast_text = ""
            try:
                toast_text = page.locator("[role=status]", has_text="已复制为").first.inner_text(timeout=3000)
            except Exception:
                toast_text = ""
            check("toast 成功并提示密码需重新填写", "已复制为" in toast_text and "密码未复制" in toast_text, toast_text[:120])
            page.wait_for_selector(f"text={COPY_NAME}", timeout=15000)
            check("列表刷新出现「xxx（副本）」", page.locator(".card", has_text=COPY_NAME).count() == 1)

            # 一键跳转编辑：编辑弹窗打开、密码输入框为空
            page.click("[data-testid=ds-dup-edit]")
            page.wait_for_selector(f"text=编辑数据源「{COPY_NAME}」", timeout=10000)
            pwd = page.locator("[role=dialog] input[type=password]")
            check("跳转编辑弹窗打开", pwd.count() == 1)
            check("编辑弹窗密码输入框为空", pwd.first.input_value() == "", pwd.first.input_value())
            ph = pwd.first.get_attribute("placeholder") or ""
            check("密码框 placeholder=留空保持原密码", "留空则保持原密码不变" in ph, ph)
            # 非敏感字段已复制（编辑表单回显）
            host_val = page.locator("[role=dialog] input[placeholder='主机']").first.input_value()
            db_val = page.locator("[role=dialog] input[placeholder='数据库名']").first.input_value()
            user_val = page.locator("[role=dialog] input[placeholder='用户名']").first.input_value()
            check("编辑表单回显 host 已复制", host_val == "db.run31f.internal", host_val)
            check("编辑表单回显 database 已复制", db_val == "orders31", db_val)
            check("编辑表单回显 username 已复制", user_val == "dup_reader", user_val)
            page.keyboard.press("Escape")
            page.wait_for_selector("[role=dialog]", state="detached", timeout=10000)
            check("关闭编辑弹窗", True)

        # ---------- 5) API 侧断言：副本落库密码为空 + 字段复制 + 健康不复制 ----------
        st, rows = http("/api/datasources", token=token)
        copy = next((x for x in rows if x["name"] == COPY_NAME), None)
        check("API 列表出现副本", copy is not None, str(st))
        copy_id = copy["id"] if copy else 0
        check("副本字段全量复制", copy is not None and copy["db_type"] == "mysql" and copy["host"] == "db.run31f.internal"
              and copy["port"] == 3307 and copy["database"] == "orders31" and copy["username"] == "dup_reader"
              and copy["options"] == {"charset": "utf8mb4"} and copy["tags"] == ["冒烟", "run31f"],
              str(copy) if copy else "")
        check("副本健康状态未复制（未测试）", copy is not None and copy.get("last_tested_at") is None and copy.get("last_test_ok") is None)
        check("响应不含密码字段", copy is not None and "password" not in copy and "password_encrypted" not in copy)

        # 直查隔离库：password_encrypted 必须为空
        if os.path.exists(META_DB):
            conn = sqlite3.connect(META_DB)
            try:
                row = conn.execute(
                    "SELECT password_encrypted FROM datasources WHERE id = ?", (copy_id,)
                ).fetchone()
            finally:
                conn.close()
            check("副本 password_encrypted 为空（直查库）", row is not None and row[0] == "", str(row))
        else:
            check("副本 password_encrypted 为空（直查库）", False, "meta db 不存在")

        # ---------- 6) 清理冒烟数据（保留副本删除以验证 API 删除路径） ----------
        for ds_id in (copy_id, src_id):
            if ds_id:
                st, _ = http(f"/api/datasources/{ds_id}", "DELETE", token=token)
        check("冒烟数据源清理完成", True)

        # ---------- 7) 0 JS error ----------
        check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
              f"console={js_errors[:3]} pageerror={page_errors[:3]}")

    finally:
        _stop_servers(procs)
        _db_cleanup()

    n_pass, n_fail = len(passed), len(failed)
    print(f"\nRun31-F E2E: {n_pass}/{n_pass + n_fail} 通过")
    if failed:
        print("失败项:", failed)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
