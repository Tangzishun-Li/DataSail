#!/usr/bin/env python3
"""Run29-E API Key 来源 IP 白名单 E2E 冒烟（配置 → 调用放行/403 → 调用记录落库 → UI 表单）。

覆盖（对照验收清单，断言 ≥15）：
0) 自管模式（无参数）：清理端口 5300/8050 残留 → 全新隔离库 + 全新后端 +
   vite dev（5300/8050）→ O4 首登改密适配（admin123→admin123 清
   must_change_password）；外部模式（传 base/api/db）直接跑（INTEG 驱动用）；
1) API 造数：外部 sqlite 库 + 数据源 + 流程 + 发布 v1；
2) API 校验（覆盖验收主线）：
   - 建 Key 不限 IP（allow_ips=[]）→ 本机（127.0.0.1 直连）调用 200；
   - PATCH 加白名单 127.0.0.1 → 本机调用仍 200；
   - PATCH 配置 10.9.9.9 → 本机调用 403（detail=来源 IP 不在白名单）；
   - 403 调用记录落库：/api/apikeys/{id}/runs 首行 status=error +
     error=「来源 IP 不在白名单」+ run_id 响应头一致；/usage failed=1；
   - PATCH 清除白名单（[]）→ 本机调用恢复 200；
   - 非法 CIDR PATCH → 422 且原配置不受影响；XFF 首 IP 语义（10.0.0.0/8 反代链）；
   - 开放端口 /usage 聚合与明细一致（成功/失败计数）；
3) UI：ApiKeysPage 表单含 run29e-allow-ips-input（placeholder 提示格式）；
   UI 创建带白名单 Key → 列表行「限 1 个网段」徽章 + title 悬停明细
   （run29e-allow-ips-{id}）；行内「编辑」→ 表单预填白名单 → 改值保存 →
   徽章明细更新；0 JS error；
4) 清理：删除 Key/流程/数据源/临时库/预览配置/端口。

用法（自管）: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
  scripts/e2e_run29e_key_ip.py
用法（外部）: 同上 + base_url api_url meta_db（驱动脚本起好服务后调用）
"""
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

# 脚本所在仓库根（worktree 自测时 = 本 worktree；INTEG 合并到 main 后 = 主树）：
# 后端必须从脚本同源的树启动，否则会加载无本卡端点的旧代码。
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = f"{ROOT}/.venv/bin/python3" if os.path.exists(f"{ROOT}/.venv/bin/python3") else "/Users/litz/codespace/DataSail/.venv/bin/python3"
SELF_MANAGE = len(sys.argv) < 2  # 无参数 → 自管（起服务/清端口/建库）

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"
META_DB = sys.argv[3] if len(sys.argv) > 3 else ""

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", xff: str | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if xff:
        req.add_header("X-Forwarded-For", xff)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {}), {k.lower(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null"), {k.lower(): v for k, v in e.headers.items()}
        except Exception:
            return e.code, {}, {k.lower(): v for k, v in e.headers.items()}


def api2(path: str, method: str = "GET", body: dict | None = None, token: str = "", xff: str | None = None):
    """兼容旧式二元返回（code, body）。"""
    code, body, _ = api(path, method, body, token, xff)
    return code, body


def wait_http(url: str, want: str = "200", tries: int = 180) -> str:
    for _ in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                if str(r.status) == want:
                    return str(r.status)
        except Exception:
            pass
        time.sleep(1)
    return "timeout"


def kill_port(port: int):
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10).stdout.strip()
        for pid in out.splitlines():
            os.kill(int(pid), signal.SIGKILL)
    except Exception:
        pass


def o4_adapt(token: str) -> tuple[bool, dict]:
    """O4 首登改密适配：admin123→admin123 清 must_change_password（不吊销 token）。"""
    code, body, _ = api("/api/me/password", "POST",
                        {"old_password": "admin123", "new_password": "admin123"}, token=token)
    return code == 200, body


def main():
    stamp = str(int(time.time()))[-6:]
    names = {"A": f"Run29E白名单A{stamp}", "B": f"Run29E不限B{stamp}"}
    ids: dict[str, int] = {}
    raw: dict[str, str] = {}
    ext_db = f"/tmp/datasail_run29e_ext_{stamp}.db"
    meta_db = META_DB or f"/tmp/datasail_run29e_{stamp}.db"
    dev_cfg = f"{ROOT}/frontend/d29e-dev.config.ts"
    procs: list[subprocess.Popen] = []
    ds_id = flow_id = None
    token = ""

    try:
        # ============ 0. 自管：起全新后端(5300) + vite dev(8050)，O4 适配 ============
        if SELF_MANAGE:
            print(f"== 自管模式：meta_db={meta_db} ==")
            for port in (5300, 8050):
                kill_port(port)
            time.sleep(1)
            with open(dev_cfg, "w") as f:
                f.write("import { defineConfig } from 'vite'\n"
                        "export default defineConfig({\n"
                        "  cacheDir: '.vite-cache-d29e',\n"
                        "  server: { port: 8050, host: '127.0.0.1', strictPort: true,\n"
                        "    proxy: { '/api': { target: 'http://127.0.0.1:5300', changeOrigin: true },\n"
                        "             '/share': { target: 'http://127.0.0.1:5300', changeOrigin: true } } },\n"
                        "})\n")
            env = dict(os.environ)
            env["DATASAIL_DATABASE_URL"] = f"sqlite:///{meta_db}"
            env["DATASAIL_JWT_SECRET"] = f"run29e-secret-{stamp}-0123456789abcdef"
            env.pop("PYTHONPATH", None)
            procs.append(subprocess.Popen(
                [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
                cwd=f"{ROOT}/backend", env=env,
                stdout=open("/tmp/d29e-backend.log", "w"), stderr=subprocess.STDOUT))
            procs.append(subprocess.Popen(
                [f"{ROOT}/frontend/node_modules/.bin/vite", "dev", "--config", "d29e-dev.config.ts"],
                cwd=f"{ROOT}/frontend",
                env={**os.environ, "VITE_PROXY_TARGET": "http://127.0.0.1:5300"},
                stdout=open("/tmp/d29e-frontend.log", "w"), stderr=subprocess.STDOUT))
            b = wait_http("http://127.0.0.1:5300/api/health")
            f = wait_http("http://127.0.0.1:8050/")
            check("自管：后端 5300 就绪", b == "200", f"b={b}")
            check("自管：前端 8050 就绪", f == "200", f"f={f}")
            if b != "200" or f != "200":
                print("  终止：服务未就绪，见 /tmp/d29e-backend.log /tmp/d29e-frontend.log")
                sys.exit(1)

        # ============ 1. 登录 + O4 适配 + 造数 ============
        code, login, _ = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        check("API：admin 登录", code == 200 and bool(token), f"code={code}")
        if SELF_MANAGE:
            ok, body = o4_adapt(token)
            check("O4：首登改密适配（admin123→admin123）", ok, f"code={body}")
        else:
            o4_adapt(token)

        conn = sqlite3.connect(ext_db)
        conn.executescript(
            "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);"
            "INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');"
            "INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');"
        )
        conn.commit()
        conn.close()

        _, ds = api2("/api/datasources", "POST",
                     {"name": f"Run29E源{stamp}", "db_type": "sqlite", "options": {"path": ext_db}}, token=token)
        ds_id = ds.get("id")
        dsl = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "查客户",
                 "config": {"datasource_id": ds_id, "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}'",
                            "params": {"city": "input.city"}}},
                {"id": "n2", "type": "output", "label": "输出",
                 "config": {"mapping": {"count": {"type": "count", "node": "n1"}}}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        _, f = api2("/api/flows", "POST", {"name": f"Run29E流程{stamp}", "dsl": dsl}, token=token)
        flow_id = f.get("id")
        st_pub, _ = api2(f"/api/flows/{flow_id}/publish", "POST", token=token)
        check("造数：数据源+流程+发布 v1", bool(ds_id) and bool(flow_id) and st_pub == 200,
              f"ds={ds_id} flow={flow_id} pub={st_pub}")
        if not (ds_id and flow_id and st_pub == 200):
            print("  终止：造数失败")
            sys.exit(1)

        # Key A：不限 IP；Key B：绑定流程（UI 编辑用，先不限）
        code, r, _ = api("/api/apikeys", "POST",
                         {"name": names["A"], "flow_id": flow_id, "allow_ips": []}, token=token)
        check("API：创建 Key A（allow_ips=[] 不限）", code in (200, 201), f"code={code}")
        ids["A"] = int(r.get("id") or 0)
        raw["A"] = r.get("key", "")
        code, r, _ = api("/api/apikeys", "POST", {"name": names["B"], "flow_id": flow_id}, token=token)
        check("API：创建 Key B（缺省不限）", code in (200, 201), f"code={code}")
        ids["B"] = int(r.get("id") or 0)
        raw["B"] = r.get("key", "")
        if not all(ids.values()):
            print("  终止：Key 创建失败")
            sys.exit(1)

        # ============ 2. API 校验（验收主线） ============
        # 环境守卫：并发 kanban worker 可能接管 5300/8050（同机多卡并行约定）。
        # 若 Key 已不在本人后端库中 → 端口被抢占，退出码 2（环境冲突，可重试）。
        code, keys_now, _ = api("/api/apikeys", token=token)
        if not (code == 200 and any(k.get("id") == ids["A"] for k in keys_now)):
            print(f"  环境冲突：端口被并发 worker 接管（Key A 消失 code={code}），本轮放弃重试语义")
            sys.exit(2)

        # ① 不限 IP → 本机直连调用 200
        code, body, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": "Beijing"}, token=raw["A"])
        check("API：不限 IP → 本机调用 200", code == 200, f"status={code}")

        # ② PATCH 加白名单 127.0.0.1 → 本机调用仍 200
        code, body, _ = api(f"/api/apikeys/{ids['A']}", "PATCH", {"allow_ips": ["127.0.0.1"]}, token=token)
        check("API：PATCH 加白名单 127.0.0.1", code == 200 and body.get("allow_ips") == ["127.0.0.1"],
              f"code={code} allow={body.get('allow_ips')}")
        code, _, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": "Beijing"}, token=raw["A"])
        check("API：白名单含 127.0.0.1 → 本机调用 200", code == 200, f"status={code}")

        # ③ PATCH 配置 10.9.9.9 → 本机调用 403 + detail
        code, body, headers = api(f"/api/apikeys/{ids['A']}", "PATCH", {"allow_ips": ["10.9.9.9"]}, token=token)
        check("API：PATCH 配置 10.9.9.9", code == 200 and body.get("allow_ips") == ["10.9.9.9"],
              f"code={code} allow={body.get('allow_ips')}")
        code, body, headers = api(f"/api/open/{flow_id}/v1", "POST", {"city": "Beijing"}, token=raw["A"])
        check("API：白名单 10.9.9.9 → 本机调用 403", code == 403, f"status={code}")
        check("API：403 detail=「来源 IP 不在白名单」", body.get("detail") == "来源 IP 不在白名单", str(body))
        run_id_403 = headers.get("x-datasail-run-id")
        check("API：403 响应头回显 run_id", bool(run_id_403), run_id_403 or "")

        # ④ 调用记录落库：runs 首行 error + 文案；usage failed=1
        code, runs, _ = api(f"/api/apikeys/{ids['A']}/runs?limit=5", token=token)
        check("API：runs 明细 200 且含 403 记录", code == 200 and runs.get("total", 0) >= 2, f"total={runs.get('total')}")
        first = runs["items"][0]
        check("API：首行 status=error + error=「来源 IP 不在白名单」",
              first["status"] == "error" and first["error"] == "来源 IP 不在白名单",
              f"{first['status']} {first['error']}")
        check("API：403 记录 run_id 与响应头一致", str(first["run_id"]) == run_id_403,
              f"{first['run_id']} vs {run_id_403}")
        code, usage, _ = api("/api/apikeys/usage", token=token)
        u = next(x for x in usage if x["api_key_id"] == ids["A"])
        check("API：/usage 聚合（success=2 failed=1）", u["success"] == 2 and u["failed"] == 1,
              f"s={u['success']} f={u['failed']}")

        # ⑤ 清除白名单 → 恢复 200
        code, body, _ = api(f"/api/apikeys/{ids['A']}", "PATCH", {"allow_ips": []}, token=token)
        check("API：PATCH 清除白名单（[]）", code == 200 and body.get("allow_ips") == [], f"code={code}")
        code, _, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": "Beijing"}, token=raw["A"])
        check("API：清除白名单 → 本机调用恢复 200", code == 200, f"status={code}")

        # ⑥ 非法 CIDR 422 + 原配置不受影响；XFF 首 IP 语义（反代形态）
        code, _, _ = api(f"/api/apikeys/{ids['A']}", "PATCH", {"allow_ips": ["10.0.0.0/33"]}, token=token)
        check("API：非法 CIDR PATCH → 422", code == 422, f"status={code}")
        code, body, _ = api(f"/api/apikeys/{ids['A']}", "PATCH", {"allow_ips": ["10.0.0.0/8"]}, token=token)
        check("API：PATCH 10.0.0.0/8 网段", code == 200, f"status={code}")
        code, _, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": "Beijing"}, token=raw["A"], xff="10.9.9.9")
        check("API：XFF 10.9.9.9 ∈ 10.0.0.0/8 → 200", code == 200, f"status={code}")
        code, _, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": "Beijing"}, token=raw["A"], xff="1.2.3.4, 10.0.0.5")
        check("API：XFF 首个 IP 1.2.3.4 不在白名单 → 403", code == 403, f"status={code}")

        # ============ 3. UI：表单输入 + 列表徽章 + 编辑预填/保存 ============
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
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
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/apikeys")
            page.wait_for_selector("[data-testid=run29e-allow-ips-input]", timeout=10000)
            check("UI：登录 + 表单含 run29e-allow-ips-input", True)
            ph = page.locator("[data-testid=run29e-allow-ips-input]").get_attribute("placeholder")
            check("UI：placeholder 提示格式（CIDR/逗号/留空不限）",
                  "CIDR" in ph and "逗号" in ph and "留空" in ph, ph or "")

            # UI 创建带白名单 Key（Key C：10.9.9.9）
            page.locator("input[placeholder='Key 名称（必填）']").fill(f"Run29E界面C{stamp}")
            page.fill("[data-testid=run29e-allow-ips-input]", "10.9.9.9")
            page.click("button:has-text('创建 Key')")
            # 列表刷新渲染新行（先等行出现，避免 count() 读到刷新前快照）
            c_row = page.locator(f"tr:has-text('Run29E界面C{stamp}')")
            c_row.first.wait_for(timeout=10000)
            c_badge = c_row.locator("[data-testid^=run29e-allow-ips-]")
            check("UI：新 Key 行「限 1 个网段」徽章", c_badge.count() == 1 and "限 1 个网段" in c_badge.first.inner_text(),
                  c_badge.first.inner_text() if c_badge.count() else "no badge")
            c_title = c_badge.first.get_attribute("title") or ""
            check("UI：徽章 title 悬停含白名单明细", "白名单：10.9.9.9" in c_title, c_title)

            # Key A（当前白名单 10.0.0.0/8）：行徽章 + 编辑预填 + 改值保存
            a_row = page.locator(f"tr:has-text('{names['A']}')")
            a_badge = a_row.locator("[data-testid^=run29e-allow-ips-]")
            check("UI：Key A 行「限 1 个网段」", a_badge.count() == 1 and "限 1 个网段" in a_badge.first.inner_text())
            a_row.locator("button:has-text('编辑')").click()
            page.wait_for_selector("[data-testid=run29e-allow-ips-input]", timeout=10000)
            edit_val = page.locator("[data-testid=run29e-allow-ips-input]").input_value()
            check("UI：编辑表单预填当前白名单", "10.0.0.0/8" in edit_val, edit_val)
            page.fill("[data-testid=run29e-allow-ips-input]", "192.168.1.5")
            page.click("button:has-text('保存修改')")
            page.wait_for_timeout(600)
            a_badge = page.locator(f"tr:has-text('{names['A']}')").locator("[data-testid^=run29e-allow-ips-]")
            a_title = a_badge.first.get_attribute("title") or ""
            check("UI：编辑保存后徽章明细更新", a_badge.count() == 1 and "192.168.1.5" in a_title, a_title)

            # 后端验证：编辑后的白名单生效（192.168.1.5 → 放行；127.0.0.1 → 403）
            code, _, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": "Beijing"}, token=raw["A"], xff="192.168.1.5")
            check("API：UI 编辑后 192.168.1.5 放行", code == 200, f"status={code}")
            code, _, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": "Beijing"}, token=raw["A"], xff="127.0.0.1")
            check("API：UI 编辑后 127.0.0.1 → 403", code == 403, f"status={code}")

            check("全程 0 JS error", len(js_errors) == 0, "; ".join(js_errors[:3]))
            check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        # ============ 4. 清理 ============
        try:
            if token:
                for t in ("A", "B"):
                    code, _, _ = api(f"/api/apikeys/{ids[t]}", "DELETE", token=token)
                    check(f"清理 Key「{t}」", code in (200, 204), f"code={code}")
                # 清理 UI 创建的 Key C（名称定位）
                code, keys_now, _ = api("/api/apikeys", token=token)
                for k in keys_now or []:
                    if k.get("name", "").startswith("Run29E界面C"):
                        api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
                        check("清理 UI 创建 Key", True)
                if flow_id:
                    code, _, _ = api(f"/api/flows/{flow_id}", "DELETE", token=token)
                    check("清理临时流程", code in (200, 204), f"code={code}")
                if ds_id:
                    code, _, _ = api(f"/api/datasources/{ds_id}", "DELETE", token=token)
                    check("清理临时数据源", code in (200, 204), f"code={code}")
        except Exception as e:
            print(f"  清理警告：{e}")
        for path in (ext_db, meta_db if SELF_MANAGE else None, dev_cfg if SELF_MANAGE else None):
            if path and os.path.exists(path):
                try:
                    os.remove(path)
                except Exception:
                    pass
        for proc in procs:
            try:
                proc.terminate()
            except Exception:
                pass
        if SELF_MANAGE:
            time.sleep(1)
            for port in (5300, 8050):
                kill_port(port)

    print(f"\n===== Run29-E API Key 来源 IP 白名单冒烟: {len(passed)} passed, {len(failed)} failed =====")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
