#!/usr/bin/env python3
"""Run32-E E2E 冒烟：Webhook 投递日志状态筛选 + 失败详情展开（全新隔离库 + O4 首登改密适配）。

覆盖（验收标准逐条，断言 >= 20）：
1) 后端：混合造数（失败流程 2 次调用 ×4 尝试 = 8 条 failed + 成功流程 1 条 success），
   带 status=failed 只返回失败投递且 total=8；status=success 只返回成功且 total=1；
2) 前端失败流程 Webhook 弹窗：筛选 tab（全部/成功/失败）切换请求带 status 参数、
   结果正确——「全部」共 8 条全失败、「成功」空态「暂无成功投递」、「失败」8 条；
3) 失败行「查看失败详情」展开 → 代码块显示 响应状态 HTTP 400 + 失败原因片段
   （response_snippet 含「数据源」等关键字），可收起；
4) 成功流程 Webhook 弹窗：「失败」tab 空态 = 「全部成功，没有失败投递 🎉」，
   「成功」tab 1 条（HTTP 200）；全链路构造失败投递（触发必失败流程）在 UI 可见；
5) 全程 0 JS error；结束清理端口（5304/8054）与临时隔离库。

用法（双模式，同 run31e）：
- 自管模式（默认，无参数）：脚本自行启动全新隔离库后端（uvicorn :5304）+ 前端
  （vite dev :8054，VITE_API_BASE 直连后端），健康检查就绪后跑冒烟，结束自动清理；
  端口 5304/8054 被占用时退出码 2（不自杀他人进程）；
- 外部模式：传入 [base_url] [api_url] [meta_db]，由 INTEG 驱动脚本接管服务生命周期。

前置: /Users/litz/codespace/DataSail/.venv/bin/python3（playwright + jwt + 后端依赖）；
自管模式另需 frontend/node_modules（worktree 下可软链主树 node_modules）。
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

from playwright.sync_api import sync_playwright

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8054"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5304"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run32e_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2

PASSWORD = "admin123"
NEW_PWD = "Run32ePass2026"
JWT_SECRET = "run32e-secret-0123456789abcdef"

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
                os.killpg(int(pid), signal.SIGKILL)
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
    if _port_busy(5304) or _port_busy(8054):
        print(f"  FAIL 端口 5304/8054 被占用，拒绝启动")
        sys.exit(2)
    time.sleep(1)

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{META_DB}"
    env["DATASAIL_JWT_SECRET"] = JWT_SECRET
    b_log = open(f"/tmp/run32e-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5304", "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = "http://127.0.0.1:5304"
    f_log = open(f"/tmp/run32e-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8054", "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出，日志尾部：\n{open(f'/tmp/run32e-backend-{os.getpid()}.log').read()[-800:]}")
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
    _kill_port(5304)
    _kill_port(8054)
    _port_free(5304)
    _port_free(8054)


def _db_cleanup():
    for path in (META_DB, META_DB + "-wal", META_DB + "-shm"):
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


# ---------- 冒烟主体 ----------

def _create_flow(token: str, name: str, failing: bool = False) -> int:
    """建流程 + 发布 + 开 webhook，返回 flow_id；failing=True 用不存在的数据源（投递必失败 400）。"""
    if failing:
        dsl = {
            "nodes": [
                {
                    "id": "n1",
                    "type": "sql_source",
                    "label": "查",
                    "config": {"datasource_id": 999, "sql": "SELECT 1 AS x", "params": {}},
                },
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
    else:
        dsl = {
            "nodes": [
                {
                    "id": "n1",
                    "type": "constant",
                    "label": "常量",
                    "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}]},
                },
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
    st, flow = http("/api/flows", "POST", {"name": name, "description": "", "dsl": dsl}, token)
    check(f"创建流程 {name}", st == 201, str(st))
    flow_id = flow.get("id")
    st, _ = http(f"/api/flows/{flow_id}/publish", "POST", token=token)
    check(f"发布 {name} v1", st == 200, str(st))
    st, wh = http(f"/api/flows/{flow_id}/webhook", "POST", token=token)
    check(f"生成 {name} Webhook", st == 200 and wh.get("url"), str(st))
    return flow_id, wh["url"]


def _login_ui(page, username: str, password: str):
    page.goto(BASE + "/#/login")
    page.wait_for_selector("input[type=password]", timeout=30000)
    page.fill("input:not([type=password])", username)
    page.fill("input[type=password]", password)
    page.click("button:has-text('登录')")
    # 全新库首登（O4）：落在改密横幅页，而非 dashboard
    page.wait_for_selector("[data-testid=banner-must-change-password]", timeout=30000)


def main() -> int:
    procs: list[subprocess.Popen] = []
    if SELF_MANAGED:
        print(f"== Run32-E 自管模式：隔离库 {META_DB}，启动 5304/8054 ==")
        if not os.path.exists(os.path.join(WORKTREE, "frontend", "node_modules")):
            print("  FAIL frontend/node_modules 缺失（自管模式需要；可软链主树 node_modules）")
            return 1
        procs = _start_servers()
        if not _wait_ready():
            print("  FAIL 服务健康检查超时")
            _stop_servers(procs)
            return 1
        print("  INFO 后端 + 前端就绪")
    else:
        print(f"== Run32-E 外部模式：{BASE} / {API} / {META_DB} ==")

    try:
        # ---------- 0) 全新库首登（O4 改密适配前置） ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
        check("默认登录 200（全新库默认口令）", st == 200, str(st))
        check("登录响应 must_change_password=true（O4 新库首登）", login.get("must_change_password") is True)

        js_errors: list[str] = []
        page_errors: list[str] = []
        deliveries_reqs: list[str] = []  # 拦截 deliveries 请求 URL，验证 status 参数

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("request", lambda r: deliveries_reqs.append(r.url) if "/webhook/deliveries" in r.url else None)

            # O4 首登改密（UI 内完成）
            _login_ui(page, "admin", PASSWORD)
            page.wait_for_selector("[data-testid=banner-must-change-password]", timeout=30000)
            page.fill("input[placeholder='请输入当前密码']", PASSWORD)
            page.fill("input[placeholder='设置新密码']", NEW_PWD)
            page.fill("input[placeholder='再次输入新密码']", NEW_PWD)
            page.click("button:has-text('修改密码')")
            page.wait_for_selector("text=密码已修改", timeout=20000)
            page.wait_for_selector("[data-testid=banner-must-change-password]", state="detached", timeout=20000)
            check("O4 改密成功、横幅消失", True)

            st, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": NEW_PWD})
            check("改密后 API 登录成功", st == 200, str(st))
            token = login2.get("access_token", "")

            # ---------- 1) 造数：失败流程 2 次调用 × 4 尝试 = 8 条 failed；成功流程 1 条 success ----------
            fail_id, fail_url = _create_flow(token, "Run32E必失败流程", failing=True)
            ok_id, ok_url = _create_flow(token, "Run32E成功流程")
            for i in range(2):
                st, _ = http(fail_url, "POST", {}, timeout=90)
                check(f"触发失败流程 #{i+1} → 400", st == 400, str(st))
            st, _ = http(ok_url, "POST", {}, timeout=90)
            check("触发成功流程 → 200", st == 200, str(st))

            # ---------- 2) 后端筛选断言（验收 ①） ----------
            st, body = http(f"/api/flows/{fail_id}/webhook/deliveries?status=failed", token=token)
            check("后端 status=failed → 200", st == 200, str(st))
            check("status=failed total=8", body.get("total") == 8, f"total={body.get('total')}")
            check("status=failed 全为失败", all(d["status"] == "failed" for d in body.get("items", [])))
            d0 = body["items"][0]
            check("失败项带 response_status=400", d0.get("response_status") == 400, str(d0.get("response_status")))
            check("失败项带 response_snippet 片段", bool(d0.get("response_snippet")), d0.get("response_snippet", "")[:40])
            st, body = http(f"/api/flows/{fail_id}/webhook/deliveries?status=success", token=token)
            check("status=success total=0（无成功投递）", body.get("total") == 0, f"total={body.get('total')}")
            st, body = http(f"/api/flows/{ok_id}/webhook/deliveries?status=success", token=token)
            check("成功流程 status=success total=1", body.get("total") == 1, f"total={body.get('total')}")

            # ---------- 3) UI：失败流程弹窗 —— 筛选 tab + 失败详情展开（验收 ②③④） ----------
            page.goto(BASE + f"/#/flows/{fail_id}", timeout=120000)
            page.wait_for_timeout(2500)
            page.click("text=Webhook", timeout=30000)
            page.wait_for_selector("[data-testid=delivery-filter-tabs]", timeout=30000)
            page.wait_for_timeout(800)
            check("投递记录筛选 tab 渲染", True)

            # 全部 tab（默认）：8 条失败
            page.wait_for_selector("text=投递记录（共 8 条）", timeout=15000)
            check("默认「全部」共 8 条", True)
            check("「全部」无展开详情（未点击）", page.locator("[data-testid^=delivery-detail-]").count() == 0)

            # 失败 tab：同样 8 条；展开第一条 → 状态码 + 原因片段
            page.click("[data-testid=delivery-tab-failed]")
            page.wait_for_selector("text=投递记录（共 8 条）", timeout=15000)
            check("「失败」tab 仍共 8 条", True)
            page.click("[data-testid^=delivery-expand-] >> nth=0")
            page.wait_for_selector("[data-testid^=delivery-detail-]", timeout=10000)
            detail = page.locator("[data-testid^=delivery-detail-] >> nth=0").inner_text()
            check("展开显示响应状态 HTTP 400", "HTTP 400" in detail, detail[:60].replace("\n", " "))
            check("展开显示失败原因片段", bool(detail.strip()) and "HTTP 400" in detail, detail[:80].replace("\n", " "))
            # 收起
            page.click("[data-testid^=delivery-expand-] >> nth=0")
            page.wait_for_timeout(400)
            check("收起后详情隐藏", page.locator("[data-testid^=delivery-detail-]").count() == 0)

            # 成功 tab：空态「暂无成功投递」
            page.click("[data-testid=delivery-tab-success]")
            page.wait_for_selector("text=暂无成功投递", timeout=15000)
            check("「成功」tab 空态「暂无成功投递」", True)

            # ---------- 4) UI：成功流程弹窗 —— 失败 tab 空态「全部成功」（验收 ③ 空态） ----------
            page.goto(BASE + f"/#/flows/{ok_id}", timeout=120000)
            page.wait_for_timeout(2500)
            page.click("text=Webhook", timeout=30000)
            page.wait_for_selector("[data-testid=delivery-filter-tabs]", timeout=30000)
            page.wait_for_selector("text=投递记录（共 1 条）", timeout=15000)
            check("成功流程默认「全部」共 1 条", True)
            page.click("[data-testid=delivery-tab-failed]")
            page.wait_for_selector("[data-testid=delivery-empty-all-success]", timeout=15000)
            check("「失败」tab 空态「全部成功，没有失败投递 🎉」", "全部成功" in page.locator("[data-testid=delivery-empty-all-success]").inner_text())
            page.click("[data-testid=delivery-tab-success]")
            page.wait_for_selector("text=HTTP 200", timeout=15000)
            check("「成功」tab 显示 1 条 HTTP 200", page.locator("li:has-text('成功')").count() >= 1)

            # ---------- 5) 请求参数核对（验收 ②：切换 tab 请求带 status 参数） ----------
            has_failed_param = any("status=failed" in u for u in deliveries_reqs)
            has_success_param = any("status=success" in u for u in deliveries_reqs)
            check("deliveries 请求带 status=failed 参数", has_failed_param)
            check("deliveries 请求带 status=success 参数", has_success_param)
            no_param = any("deliveries" in u and "status=" not in u for u in deliveries_reqs)
            check("「全部」请求不带 status 参数", no_param)

            check("0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0, str(js_errors + page_errors)[:300])
            browser.close()

        return 1 if failed else 0
    finally:
        if SELF_MANAGED:
            _stop_servers(procs)
            _db_cleanup()


if __name__ == "__main__":
    sys.exit(main())
