#!/usr/bin/env python3
"""N4 触发接口回显 run_id 冒烟：发布流程 → 生成 webhook → curl 触发 → 断言响应含 run_id → 监控页存在同 id 运行

覆盖（验收标准）：
1) API Key 触发（POST /api/open/{flow_id}/v1）响应 meta 含 run_id + recorded=true，
   且与 /api/runs 列表最新一条 source=open 记录一致；
2) Webhook 公开触发（POST /api/webhook/{token}）响应顶层含 run_id + recorded=true，
   且与 /api/runs 最新一条 source=webhook 记录一致；
3) Webhook 失败路径（未发布流程版本不可触发场景不构造，改：错误参数 → 引擎失败 400）
   响应头 X-DataSail-Run-Id 与落库 error 记录一致；
4) MonitorPage 页面文本出现本次触发的 run id（同 id 运行真实可见）；
5) 全程 0 JS error；结束清理（删除临时流程 + 停后端）。

用法（自起自停，无需预启动）:
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run22_n4_runid.py
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BACKEND_PORT = 8019  # 避让并行卡占用的 8000-8027 段
FRONTEND_PORT = 5189  # 避让并行卡占用的 5173-5203 段
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

BASE = f"http://127.0.0.1:{FRONTEND_PORT}"
API = f"http://127.0.0.1:{BACKEND_PORT}"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def hdr(headers: dict, name: str) -> str | None:
    """urllib 的 HTTPMessage 转 dict 后 key 是标题化形式（X-Datasail-…），按小写匹配。"""
    low = name.lower()
    return next((v for k, v in headers.items() if k.lower() == low), None)


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", raw: bool = False):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw_body = r.read()
            if raw:
                return r.status, raw_body, dict(r.headers)
            return r.status, (json.loads(raw_body) if raw_body else {}), dict(r.headers)
    except urllib.error.HTTPError as e:
        try:
            return e.code, (e.read() if raw else json.loads(e.read() or b"null")), dict(e.headers)
        except Exception:
            return e.code, (b"" if raw else {}), dict(e.headers)


def main():
    stamp = str(int(time.time()))
    flow_name = f"N4runid冒烟-{stamp}"
    tmpdir = tempfile.mkdtemp(prefix="datasail_n4_")
    db_path = os.path.join(tmpdir, "meta.db")

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["DATASAIL_JWT_SECRET"] = "smoke-secret"
    # vite dev proxy 默认打 localhost:8000，这里指到独立后端（前端 API 直连，绕开 proxy）
    env["VITE_API_BASE"] = API

    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--port", str(BACKEND_PORT)],
        cwd=os.path.join(WORKTREE, "backend"),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    frontend = subprocess.Popen(
        ["node_modules/.bin/vite", "--host", "127.0.0.1", "--port", str(FRONTEND_PORT), "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )

    try:
        # 等后端就绪
        for _ in range(60):
            try:
                s, _, _ = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
                if s == 200:
                    break
            except Exception:
                pass
            time.sleep(0.5)
        else:
            print("FAIL 后端未就绪")
            sys.exit(1)
        # 等前端就绪 + 预热 vite（独立缓存目录下冷启动需预构建依赖，
        # 轮询直到根路径与主模块响应快——避免 Playwright goto 撞上预构建窗口）
        for _ in range(240):
            try:
                with urllib.request.urlopen(BASE + "/", timeout=3) as r:
                    ok_root = r.status == 200
                with urllib.request.urlopen(BASE + "/src/main.tsx", timeout=5) as r:
                    ok_mod = r.status == 200
                if ok_root and ok_mod:
                    break
            except Exception:
                pass
            time.sleep(0.5)
        else:
            print("FAIL 前端未就绪")
            sys.exit(1)
        time.sleep(2)  # 预构建收尾

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # ============ 0. 登录 ============
            page.goto(BASE + "/#/login", timeout=60000, wait_until="domcontentloaded")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            token = page.evaluate("localStorage.getItem('datasail_token') || ''")
            check("admin 登录成功", bool(token) and "/#/dashboard" in page.url)

            # ============ 1. 新建流程（constant → output） ============
            page.goto(BASE + "/#/flows", timeout=60000, wait_until="domcontentloaded")
            page.wait_for_selector("text=新建流程", timeout=10000)
            page.click("button:has-text('新建流程')")
            page.wait_for_selector("input[placeholder*='流程名称']", timeout=5000)
            page.locator("input[placeholder*='流程名称']").fill(flow_name)
            page.click("button:has-text('创建并打开')")
            page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)
            page.wait_for_timeout(800)
            # 点节点库加节点：常量 + 输出（编辑器画布可能为空）
            page.click('[data-node-type="constant"]')
            page.wait_for_timeout(300)
            page.click('[data-node-type="output"]')
            page.wait_for_timeout(800)
            # 常量节点填入数据
            const_node = page.locator(".react-flow__node", has_text="常量").first
            const_node.click()
            page.wait_for_timeout(400)
            # 通过 API 确认流程创建成功（画布连线交给 API 端补，UI 点连不可靠）
            s, flows, _ = api("/api/flows", token=token)
            my_flow = next((f for f in flows if f["name"] == flow_name), None)
            check("流程创建成功", s == 200 and my_flow is not None)

            # ============ 2. 用 API 铺 DSL（constant 数据 + output）并发布 ============
            dsl = {
                "nodes": [
                    {
                        "id": "n1",
                        "type": "constant",
                        "label": "常量",
                        "config": {
                            "fields": ["a", "b"],
                            "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}],
                        },
                    },
                    {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
                ],
                "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
            }
            flow_id = my_flow["id"]
            s, _, _ = api(f"/api/flows/{flow_id}", "PUT", {"name": flow_name, "dsl": dsl}, token=token)
            check("DSL 落库", s == 200, f"status={s}")
            s, _, _ = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
            check("发布 v1", s == 200, f"status={s}")

            # ============ 3. 生成 Webhook + 创建 API Key ============
            s, wh, _ = api(f"/api/flows/{flow_id}/webhook", "POST", token=token)
            check("生成 webhook", s == 200 and "token" in wh, f"status={s}")
            webhook_path = wh["url"]  # 相对路径；api() 会拼 API 前缀，传绝对 URL 会双前缀 → 502

            s, key_row, _ = api(
                "/api/apikeys",
                "POST",
                # 不绑 flow_id：后文失败路径要用同一把 Key 调坏流程（绑定了会被 403 挡在引擎外）
                {"name": "N4冒烟key", "rate_limit_per_minute": 60},
                token=token,
            )
            check("创建 API Key", s in (200, 201) and key_row.get("key", "").startswith("ds_"), f"status={s}")
            raw_key = key_row["key"]

            # ============ 4. Webhook 触发 → 响应含 run_id ============
            s, body, headers = api(webhook_path, "POST", {})
            check("webhook 触发 200", s == 200, f"status={s}")
            wh_run_id = body.get("run_id")
            check("webhook 响应含 run_id", isinstance(wh_run_id, int) and wh_run_id > 0, f"run_id={wh_run_id}")
            check("webhook 响应 recorded=true", body.get("recorded") is True)

            # ============ 5. API Key 触发 → meta 含 run_id ============
            s, body, headers = api(
                f"/api/open/{flow_id}/v1",
                "POST",
                {},
                token=raw_key,
            )
            check("open 触发 200", s == 200, f"status={s}")
            open_run_id = body.get("meta", {}).get("run_id")
            check("open meta 含 run_id", isinstance(open_run_id, int) and open_run_id > 0, f"run_id={open_run_id}")
            check("open meta recorded=true", body.get("meta", {}).get("recorded") is True)
            check("open 旧字段保持", body["result"]["count"] == 2 and body["meta"]["duration_ms"] >= 0)

            # ============ 6. 失败路径：open 错误参数 → 400 + 响应头 run_id ============
            # constant 流程无参数约束，改用不存在的数据源流程 → 引擎 error
            bad_dsl = {
                "nodes": [
                    {
                        "id": "n1",
                        "type": "sql_source",
                        "label": "查",
                        "config": {"datasource_id": 9999, "sql": "SELECT 1", "params": {}},
                    },
                    {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
                ],
                "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
            }
            s, bad_flow, _ = api("/api/flows", "POST", {"name": "N4坏流", "dsl": bad_dsl}, token=token)
            bad_id = bad_flow["id"]
            api(f"/api/flows/{bad_id}/publish", "POST", token=token)
            s, body, headers = api(f"/api/open/{bad_id}/v1", "POST", {}, token=raw_key)
            check("open 失败路径 400", s == 400, f"status={s}")
            err_run_id = hdr(headers, "X-DataSail-Run-Id")
            check("失败响应头带 run_id", bool(err_run_id) and int(err_run_id) > 0, f"header={err_run_id}")
            check("失败 body 形状不变", isinstance(body.get("detail"), str) and body["detail"])

            # ============ 7. runs 列表核对：run_id == 最新一条 ============
            s, runs, _ = api("/api/runs?source=webhook&limit=1", token=token)
            check("webhook run_id == 列表最新", s == 200 and runs["items"][0]["id"] == wh_run_id)
            s, runs, _ = api(f"/api/runs?source=open&flow_id={flow_id}&limit=1", token=token)
            check("open run_id == 列表最新", s == 200 and runs["items"][0]["id"] == open_run_id)
            s, runs, _ = api(f"/api/runs?source=open&status=error&flow_id={bad_id}&limit=1", token=token)
            check("失败 run_id == error 记录", s == 200 and runs["items"][0]["id"] == int(err_run_id))

            # ============ 8. MonitorPage：同 id 运行真实可见 ============
            page.goto(BASE + "/#/monitor", timeout=60000, wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            page_text = page.locator("body").inner_text()
            check("监控页出现 webhook 运行 id", str(wh_run_id) in page_text, f"#{wh_run_id}")
            check("监控页出现 open 运行 id", str(open_run_id) in page_text, f"#{open_run_id}")

            # ============ 9. 清理 ============
            api(f"/api/flows/{flow_id}", "DELETE", token=token)
            api(f"/api/flows/{bad_id}", "DELETE", token=token)
            page.wait_for_timeout(500)
            check("无 JS 错误", not js_errors and not page_errors, f"js={len(js_errors)} page={len(page_errors)}")
            browser.close()

    finally:
        for proc in (frontend, backend):
            try:
                os.killpg(os.getpgid(proc.pid), 15)  # SIGTERM 整个进程组
            except Exception:
                proc.terminate()
        time.sleep(1)
        for proc in (frontend, backend):
            try:
                os.killpg(os.getpgid(proc.pid), 9)  # 兜底 SIGKILL
            except Exception:
                proc.kill()
        # 残留 sqlite 文件随 tmpdir 自动清理（tmp 目录系统回收）

    print(f"\n===== N4 run_id 冒烟: {len(passed)} passed / {len(failed)} failed =====")
    if failed:
        print("失败项:", failed)
        sys.exit(1)
    print("全部通过 ✅")


if __name__ == "__main__":
    main()
