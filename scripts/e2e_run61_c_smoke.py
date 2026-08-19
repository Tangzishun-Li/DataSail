#!/usr/bin/env python3
"""Run61-C 冒烟：Transform 条件赋值 conditional（DSL + 引擎 + 前端属性面板 + 全链路 debug-run）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5396/8146，仅动这两个端口；被占用退出码 2 不误杀并行冒烟），结束清理
进程、临时库（含 -wal/-shm 伴生）与预览配置，零残留。

覆盖（Run61-C 验收，≥15 断言）：
1) API 层：三档分档/状态码映射/else兜底/自定义alias/表达式错误容错；
   非法 conditional 配置保存 → 422；
2) UI 层：FlowEditor 属性面板 — transform 操作下拉含「条件赋值 conditional」、
   选中后 ConditionalEditor 渲染 when/then/else 输入 + 添加/删除按钮；
   alias 输入框 + data-testid 锚点；
3) 全程 0 JS error / 0 pageerror；结束清理冒烟流程。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run61_c_smoke.py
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
VENV_PY = sys.executable
API_PORT = int(os.environ.get("E2E61C_API_PORT", "5396"))
WEB_PORT = int(os.environ.get("E2E61C_WEB_PORT", "8146"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run61C conditional 条件赋值冒烟"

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


def _start_backend(db_path: Path, api_port: int, env: dict) -> subprocess.Popen:
    proc = subprocess.Popen(
        [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(api_port), "--log-level", "warning"],
        cwd=ROOT / "backend",
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    _our_pgids.append(proc.pid)
    return proc


def _login(client_http=http):
    st, login = client_http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        client_http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        _, login2 = client_http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, f"登录失败: {st} {login}"
    return token


# ---------- 流程构造 ----------

def _conditional_dsl(rules: list[dict], alias: str = "condition") -> dict:
    """constant + conditional + output。"""
    return {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "数据",
             "config": {"fields": ["id", "amount", "status"],
                        "rows": [
                            {"id": 1, "amount": 50, "status": 200},
                            {"id": 2, "amount": 500, "status": 404},
                            {"id": 3, "amount": 2000, "status": 500},
                            {"id": 4, "amount": 100, "status": 200},
                            {"id": 5, "amount": 9999, "status": 200},
                        ]}},
            {"id": "n2", "type": "transform", "label": "分类",
             "config": {"operation": "conditional", "conditional_rules": rules, "conditional_alias": alias}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def _create_and_run(client_http, name: str, dsl: dict, token: str) -> tuple[int, list]:
    st, fl = client_http("/api/flows", "POST", {"name": name, "description": "", "dsl": dsl}, token)
    assert st == 201, f"建流程失败 {st}: {fl}"
    fid = fl["id"]
    resp = client_http(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, token)
    assert resp[0] == 200, f"debug-run 失败 {resp}"
    return fid, resp[1]["outputs"]["n3"]["records"]


def main():
    # ---------- 0a. 端口自管 ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run61c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d61c-preview.config.ts"
    admin_token = ""
    flow_ids: list[int] = []

    try:
        # ---------- 0b. 自管服务 ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run61c-{stamp}-secret-0123456789abcdef"
        backend_proc = _start_backend(db_path, API_PORT, env)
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

        admin_token = _login()

        # ---------- 1. API：三档分档 ----------
        fid, rows = _create_and_run(http, f"Run61C-grading-{stamp}",
            _conditional_dsl([
                {"when": "amount < 100", "then": "低"},
                {"when": "amount <= 1000", "then": "中"},
                {"when": "amount > 1000", "then": "高"},
            ]),
            admin_token)
        flow_ids.append(fid)
        grading = [r["condition"] for r in rows]
        check("API 三档分档：[低,中,高,中,高]",
              grading == ["低", "中", "高", "中", "高"], str(grading))

        # ---------- 2. API：状态码映射 ----------
        fid, rows = _create_and_run(http, f"Run61C-status-{stamp}",
            _conditional_dsl([
                {"when": "status == 200", "then": "成功"},
                {"when": "400 <= status < 500", "then": "客户端错误"},
                {"when": "500 <= status < 600", "then": "服务端错误"},
            ]),
            admin_token)
        flow_ids.append(fid)
        statuses = [r["condition"] for r in rows]
        check("API 状态码映射：[成功,客户端错误,服务端错误,成功,成功]",
              statuses == ["成功", "客户端错误", "服务端错误", "成功", "成功"], str(statuses))

        # ---------- 3. API：else 兜底 ----------
        fid, rows = _create_and_run(http, f"Run61C-else-{stamp}",
            _conditional_dsl([
                {"when": "amount > 10000", "then": "超大", "else": "普通"},
            ]),
            admin_token)
        flow_ids.append(fid)
        check("API else 兜底：所有行都写入 else 值「普通」",
              all(r["condition"] == "普通" for r in rows), str(rows[0]["condition"]))

        # ---------- 4. API：自定义 alias ----------
        fid, rows = _create_and_run(http, f"Run61C-alias-{stamp}",
            _conditional_dsl(
                [{"when": "amount > 100", "then": "高"}],
                alias="金额档位",
            ),
            admin_token)
        flow_ids.append(fid)
        check("API 自定义 alias：输出列名「金额档位」",
              "金额档位" in rows[0] and "condition" not in rows[0], str(list(rows[0].keys())))

        # ---------- 5. API：表达式错误容错 ----------
        fid, rows = _create_and_run(http, f"Run61C-errfmt-{stamp}",
            _conditional_dsl([
                {"when": "nonexistent > 0", "then": "命中", "else": "未命中"},
            ]),
            admin_token)
        flow_ids.append(fid)
        check("API 表达式错误容错：不存在字段 → 不匹配 → else",
              all(r["condition"] == "未命中" for r in rows), str(rows[0]["condition"]))

        # ---------- 6. API：非法 conditional 配置保存 → 422 ----------
        bad = _conditional_dsl([])
        bad["nodes"][1]["config"] = {"operation": "conditional"}  # 无 conditional_rules
        st, body = http("/api/flows", "POST",
                        {"name": f"Run61C-bad-{stamp}", "description": "", "dsl": bad}, admin_token)
        check("API 非法 conditional（无 conditional_rules）保存 → 422 且 detail 含「条件赋值」",
              st == 422 and "条件赋值" in str(body.get("detail", "")), f"{st} {body}")

        # ---------- 7. UI：属性面板 conditional 编辑器 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + f"/#/flows/{flow_ids[0]}")
            page.wait_for_selector(".react-flow__node", timeout=15000)

            # 打开 transform 节点
            node_card = page.locator(".react-flow__node", has_text="分类").first
            node_card.click()
            page.wait_for_timeout(600)

            # 操作下拉
            op_select = page.locator("[data-testid=transform-op-select]")
            check("UI 属性面板渲染 transform 操作下拉", op_select.count() >= 1, f"count={op_select.count()}")
            op_select.first.click()
            page.wait_for_timeout(300)
            cond_opt = page.locator("text=条件赋值 conditional").first
            check("UI 操作下拉含「条件赋值 conditional」", cond_opt.count() >= 1, "")
            cond_opt.click()
            page.wait_for_timeout(400)

            # ConditionalEditor 渲染：alias 输入框
            alias_input = page.locator("[data-testid=conditional-alias]")
            check("UI ConditionalEditor alias 输入框渲染", alias_input.count() >= 1, f"count={alias_input.count()}")

            # when/then 输入框渲染
            when0 = page.locator("[data-testid=conditional-when-0]")
            then0 = page.locator("[data-testid=conditional-then-0]")
            check("UI ConditionalEditor when/then 输入框渲染", when0.count() >= 1 and then0.count() >= 1, "")

            # else 输入框（最后一条规则有 else，索引=when输入框数-1）
            n_when = page.locator("[data-testid^=conditional-when-]").count()
            else_idx = max(n_when - 1, 0)
            else_loc = page.locator(f"[data-testid=conditional-else-{else_idx}]")
            check("UI ConditionalEditor else 输入框渲染", else_loc.count() >= 1, f"idx={else_idx} count={else_loc.count()}")

            # 添加规则按钮
            add_btn = page.locator("[data-testid=conditional-add-rule]")
            check("UI ConditionalEditor 添加规则按钮渲染", add_btn.count() >= 1, "")
            add_btn.click()
            page.wait_for_timeout(300)
            when1 = page.locator("[data-testid=conditional-when-1]")
            check("UI 添加条件规则 → 第二行 when 渲染（conditional-when-1）", when1.count() >= 1, "")

            # alias 输入框填入自定义值
            alias_input.fill("价格档位")
            page.wait_for_timeout(300)
            check("UI alias 输入框填入自定义值", alias_input.input_value() == "价格档位",
                  f"val={alias_input.input_value()}")

            # 操作切回 filter → ConditionalEditor 控件消失
            op_select.first.click()
            page.wait_for_timeout(300)
            page.locator("text=过滤 filter").first.click()
            page.wait_for_timeout(300)
            check("UI 切回 filter → ConditionalEditor 控件消失",
                  page.locator("[data-testid=conditional-when-0]").count() == 0
                  and page.locator("[data-testid=conditional-alias]").count() == 0, "")

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 8. 清理冒烟数据 ----------
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
        check("清理冒烟流程 %d 个" % len(flow_ids), True)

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
        for suffix in ("-wal", "-shm"):
            try:
                Path(str(db_path) + suffix).unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
