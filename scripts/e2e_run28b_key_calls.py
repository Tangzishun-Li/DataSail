#!/usr/bin/env python3
"""Run28-B API Key 调用明细下钻 E2E 冒烟（分页列表 + 详情抽屉 + 跳监控页）。

覆盖（对照验收清单，断言 ≥18）：
0) 自管模式（无参数）：清理端口 5300/8050 残留 → 全新隔离库 + 全新后端 +
   vite preview（5300/8050）→ O4 首登改密适配（admin123→admin123 清
   must_change_password）；外部模式（传 base/api/db）直接跑（INTEG 驱动用）；
1) API 造数：外部 sqlite 库 + 数据源 + 流程 + 发布 v1；Key A（绑流程）真实调用
   ×2、Key B ×1；直插 23 条 flow_runs（error ×1 + ok ×21 + rate_limited ×1，
   归属 Key A）；Key C 零调用；
2) API 校验 GET /api/apikeys/{key_id}/runs：
   - 默认 200 + total=25 + 字段全集 + flow_name join + 新→旧排序；
   - status 过滤（error → total=1）、limit/offset 分页（10/10/5/0）、越界空页；
   - 空 Key C：items=[] total=0；与 /usage 聚合一致（total/success/failed/rate_limited）；
   - 越权 404（普通用户查管理员 Key / 不存在 Key）、无 token 401；
3) UI：ApiKeysPage 行内「调用明细」按钮 → 抽屉：加载态 → 表格 20 行 +
   「共 25 次调用」+ 第 1 / 2 页；第一行「限流」徽章；下一页 → 5 行 + 错误行
   「失败」徽章 + 错误摘要截断（title 悬停全文）；上一页回 20 行；点击带流程的
   行 → 跳 /monitor?flow_id=&source=open；Key C 空态；0 JS error；
4) 清理：删除 Key/流程/数据源/临时库/预览配置/端口。

用法（自管）: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
  scripts/e2e_run28b_key_calls.py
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
from datetime import datetime, timedelta, timezone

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


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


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


def insert_run(db_path: str, api_key_id: int | None, status: str, *, flow_id=None,
               version="v1", duration_ms=0, error="", row_count=0) -> None:
    """直插一条 Key 归属的 flow_runs（UTC naive，busy_timeout 防后端写锁）。"""
    conn = sqlite3.connect(db_path, timeout=20)
    conn.execute("PRAGMA busy_timeout=15000")
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
    conn.execute(
        "INSERT INTO flow_runs (flow_id, version, api_key_id, schedule_id, source, status,"
        " cancel_requested, duration_ms, error, row_count, params_keys, params, output,"
        " node_outputs, node_durations, result_snapshot, request_params_masked,"
        " output_preview, created_at)"
        " VALUES (?, ?, ?, NULL, 'open', ?, 0, ?, ?, ?, '[]', NULL, NULL, NULL, NULL, NULL,"
        " NULL, NULL, ?)",
        (flow_id, version, api_key_id, status, duration_ms, error, row_count, ts),
    )
    conn.commit()
    conn.close()


def o4_adapt(token: str) -> tuple[bool, dict]:
    """O4 首登改密适配：admin123→admin123 清 must_change_password（不吊销 token）。"""
    code, body = api("/api/me/password", "POST",
                     {"old_password": "admin123", "new_password": "admin123"}, token=token)
    return code == 200, body


def main():
    stamp = str(int(time.time()))[-6:]
    names = {"A": f"Run28B明细A{stamp}", "B": f"Run28B明细B{stamp}", "C": f"Run28B空KeyC{stamp}"}
    ids: dict[str, int] = {}
    raw: dict[str, str] = {}
    ext_db = f"/tmp/datasail_run28b_ext_{stamp}.db"
    meta_db = META_DB or f"/tmp/datasail_run28b_{stamp}.db"
    preview_cfg = f"{ROOT}/frontend/d28b-preview.config.ts"
    procs: list[subprocess.Popen] = []
    ds_id = flow_id = None
    alice_tok = ""
    token = ""
    alice_id: int | None = None

    try:
        # ============ 0. 自管：起全新后端(5300) + 前端 preview(8050)，O4 适配 ============
        if SELF_MANAGE:
            print(f"== 自管模式：meta_db={meta_db} ==")
            for port in (5300, 8050):
                kill_port(port)
            time.sleep(1)
            with open(preview_cfg, "w") as f:
                f.write("import { defineConfig } from 'vite'\n"
                        "export default defineConfig({\n"
                        "  preview: { port: 8050, host: '127.0.0.1', strictPort: true,\n"
                        "    proxy: { '/api': { target: 'http://127.0.0.1:5300', changeOrigin: true },\n"
                        "             '/share': { target: 'http://127.0.0.1:5300', changeOrigin: true } } },\n"
                        "})\n")
            env = dict(os.environ)
            env["DATASAIL_DATABASE_URL"] = f"sqlite:///{meta_db}"
            env["DATASAIL_JWT_SECRET"] = f"run28b-secret-{stamp}-0123456789abcdef"
            env.pop("PYTHONPATH", None)
            procs.append(subprocess.Popen(
                [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
                cwd=f"{ROOT}/backend", env=env,
                stdout=open(f"/tmp/d28b-backend.log", "w"), stderr=subprocess.STDOUT))
            procs.append(subprocess.Popen(
                [f"{ROOT}/frontend/node_modules/.bin/vite", "preview", "--config", "d28b-preview.config.ts"],
                cwd=f"{ROOT}/frontend",
                env={**os.environ, "VITE_PROXY_TARGET": "http://127.0.0.1:5300"},
                stdout=open(f"/tmp/d28b-frontend.log", "w"), stderr=subprocess.STDOUT))
            b = wait_http("http://127.0.0.1:5300/api/health")
            f = wait_http("http://127.0.0.1:8050/")
            check("自管：后端 5300 就绪", b == "200", f"b={b}")
            check("自管：前端 8050 就绪", f == "200", f"f={f}")
            if b != "200" or f != "200":
                print("  终止：服务未就绪，见 /tmp/d28b-backend.log /tmp/d28b-frontend.log")
                sys.exit(1)

        # ============ 1. 登录 + O4 适配 + 造数 ============
        code, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        check("API：admin 登录", code == 200 and bool(token), f"code={code}")
        if SELF_MANAGE:
            ok, body = o4_adapt(token)
            check("O4：首登改密适配（admin123→admin123）", ok, f"code={body}")
        # 外部模式（INTEG 驱动已适配）：幂等再试一次，失败不阻塞（可能已非默认密码场景）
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

        _, ds = api("/api/datasources", "POST",
                    {"name": f"Run28B源{stamp}", "db_type": "sqlite", "options": {"path": ext_db}}, token=token)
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
        _, f = api("/api/flows", "POST", {"name": f"Run28B流程{stamp}", "dsl": dsl}, token=token)
        flow_id = f.get("id")
        st_pub, _ = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
        check("造数：数据源+流程+发布 v1", bool(ds_id) and bool(flow_id) and st_pub == 200,
              f"ds={ds_id} flow={flow_id} pub={st_pub}")
        if not (ds_id and flow_id and st_pub == 200):
            print("  终止：造数失败")
            sys.exit(1)

        for t in ("A", "B", "C"):
            code, r = api("/api/apikeys", "POST",
                          {"name": names[t], "flow_id": flow_id if t != "C" else None}, token=token)
            check(f"API：创建 Key「{t}」", code in (200, 201), f"code={code}")
            ids[t] = int(r.get("id") or 0)
            raw[t] = r.get("key", "")
        if not all(ids.values()):
            print("  终止：Key 创建失败")
            sys.exit(1)

        # 真实调用：Key A ×2 ok、Key B ×1 ok（flow_id 非空 → flow_name join 可验）
        for _ in range(2):
            code, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": "Beijing"}, token=raw["A"])
            check("Key A 真实调用开放端口 200", code == 200, f"status={code}")
        code, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": "Shanghai"}, token=raw["B"])
        check("Key B 真实调用开放端口 200", code == 200, f"status={code}")

        # 直插 23 条归属 Key A：error ×1（最早，第 2 页可见）→ ok ×21 → rate_limited ×1（最新，第 1 页首行）
        insert_run(meta_db, ids["A"], "error", duration_ms=45, error="DSL 执行失败：列 customers.age 不存在", row_count=0)
        for _ in range(21):
            insert_run(meta_db, ids["A"], "ok", duration_ms=88, row_count=2)
        insert_run(meta_db, ids["A"], "rate_limited", duration_ms=0, row_count=0)
        check("造数：直插 23 条 flow_runs（Key A 共 25 条）", True)

        # ============ 2. API 校验 ============
        # 环境守卫：并发 kanban worker 可能接管 5300/8050（同机多卡并行约定）。
        # 若 Key 已不在本人后端库中 → 端口被抢占，退出码 2（环境冲突，可重试），
        # 避免把环境冲突误报为功能失败。
        code, keys_now = api("/api/apikeys", token=token)
        if not (code == 200 and any(k.get("id") == ids["A"] for k in keys_now)):
            print(f"  环境冲突：端口被并发 worker 接管（Key A 消失 code={code}），本轮放弃重试语义")
            sys.exit(2)
        code, body = api(f"/api/apikeys/{ids['A']}/runs", token=token)
        check("API：GET /api/apikeys/{A}/runs 200", code == 200, f"code={code}")
        check("API：total=25 且默认返回全部", body.get("total") == 25 and len(body.get("items", [])) == 25,
              f"total={body.get('total')} len={len(body.get('items', []))}")
        it = body["items"][0]
        keys_need = {"run_id", "created_at", "flow_id", "flow_name", "version", "status",
                     "duration_ms", "row_count", "error"}
        check("API：字段全集（run_id/created_at/flow_id/flow_name/version/status/duration_ms/row_count/error）",
              set(it) == keys_need, str(sorted(set(it))))
        check("API：新→旧排序（id 降序）",
              [x["run_id"] for x in body["items"]] == sorted((x["run_id"] for x in body["items"]), reverse=True))
        check("API：最新一条为 rate_limited（首行「限流」）", it["status"] == "rate_limited", it["status"])
        real_rows = [x for x in body["items"] if x["flow_id"] == flow_id]
        check("API：真实调用行 flow_name join 正确", len(real_rows) == 2 and all(x["flow_name"] == f"Run28B流程{stamp}" for x in real_rows),
              f"rows={len(real_rows)}")
        err_row = next(x for x in body["items"] if x["status"] == "error")
        check("API：error 行错误原文 + 版本/耗时/行数", err_row["error"] == "DSL 执行失败：列 customers.age 不存在"
              and err_row["version"] == "v1" and err_row["duration_ms"] == 45 and err_row["row_count"] == 0)

        code, body = api(f"/api/apikeys/{ids['A']}/runs?status=error", token=token)
        check("API：status=error 过滤 → total=1", code == 200 and body["total"] == 1
              and all(x["status"] == "error" for x in body["items"]), f"total={body.get('total')}")

        _, p1 = api(f"/api/apikeys/{ids['A']}/runs?limit=10&offset=0", token=token)
        _, p2 = api(f"/api/apikeys/{ids['A']}/runs?limit=10&offset=10", token=token)
        _, p3 = api(f"/api/apikeys/{ids['A']}/runs?limit=10&offset=20", token=token)
        _, p4 = api(f"/api/apikeys/{ids['A']}/runs?limit=10&offset=30", token=token)
        ids1 = {x["run_id"] for x in p1["items"]}
        ids2 = {x["run_id"] for x in p2["items"]}
        check("API：分页 limit=10 → 10 条 total=25", len(p1["items"]) == 10 and p1["total"] == 25)
        check("API：offset=10 → 10 条且与首页无重叠", len(p2["items"]) == 10 and not (ids1 & ids2))
        check("API：offset=20 → 5 条", len(p3["items"]) == 5 and p3["total"] == 25)
        check("API：offset=30 越界空页", p4["items"] == [] and p4["total"] == 25)

        code, c = api(f"/api/apikeys/{ids['C']}/runs", token=token)
        check("API：空 Key C → 200 items=[] total=0", code == 200 and c["items"] == [] and c["total"] == 0)

        code, usage = api("/api/apikeys/usage", token=token)
        u = next(x for x in usage if x["api_key_id"] == ids["A"])
        check("API：与 /usage 聚合一致（total=25 success=23 failed=1 rate_limited=1）",
              u["total"] == 25 and u["success"] == 23 and u["failed"] == 1 and u["rate_limited"] == 1,
              f"t={u['total']} s={u['success']} f={u['failed']} r={u['rate_limited']}")

        # 越权隔离：普通用户 alice（管理员创建）查管理员 Key → 404；不存在 Key → 404；无 token → 401
        code, r = api("/api/users", "POST", {"username": f"run28b_alice{stamp}", "password": "pass123456", "is_admin": False}, token=token)
        check("API：创建普通用户 alice", code == 201, f"code={code}")
        alice_id = int(r.get("id") or 0)
        _, lg = api("/api/auth/login", "POST", {"username": f"run28b_alice{stamp}", "password": "pass123456"})
        alice_tok = lg.get("access_token", "")
        code, _ = api(f"/api/apikeys/{ids['A']}/runs", token=alice_tok)
        check("API：普通用户查他人 Key → 404", code == 404, f"code={code}")
        code, _ = api("/api/apikeys/999999/runs", token=token)
        check("API：不存在 Key → 404", code == 404, f"code={code}")
        code, _ = api(f"/api/apikeys/{ids['A']}/runs")
        check("API：无 token → 401", code == 401, f"code={code}")

        # ============ 3. UI：抽屉分页 / 状态徽标 / 错误截断 / 跳监控页 ============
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
            page.wait_for_selector(f"[data-testid=run28b-runs-btn-{ids['A']}]", timeout=10000)
            check("UI：登录 + 行内「调用明细」按钮可见", True)

            # Key A：打开抽屉 → 加载态 → 表格 20 行 / 共 25 次调用 / 第 1 / 2 页
            page.click(f"[data-testid=run28b-runs-btn-{ids['A']}]")
            page.wait_for_selector("[data-testid=run28b-runs-drawer]", timeout=10000)
            page.wait_for_selector("[data-testid=run28b-runs-table]", timeout=10000)
            rows = page.locator("[data-testid=run28b-runs-table] tbody tr")
            check("UI：抽屉出现且表格渲染", True)
            check("UI：第 1 页 20 行", rows.count() == 20, f"rows={rows.count()}")
            check("UI：「共 25 次调用」", "共 25 次调用" in page.locator("[data-testid=run28b-runs-total]").inner_text())
            check("UI：第 1 / 2 页", "第 1 / 2 页" in page.locator("[data-testid=run28b-runs-drawer]").inner_text())
            first_row = rows.first.inner_text()
            check("UI：首行「限流」徽章", "限流" in first_row, first_row.replace("\n", " | ")[:60])
            next_btn = page.locator("[data-testid=run28b-runs-next]")
            check("UI：下一页可用", next_btn.is_enabled())
            check("UI：上一页禁用（第 1 页）", not page.locator("[data-testid=run28b-runs-prev]").is_enabled())

            # 第 2 页：5 行（含 error 行 → 失败徽章 + 错误摘要截断 + title 全文）
            next_btn.click()
            page.wait_for_selector("[data-testid=run28b-runs-table] tbody tr:nth-child(5)", timeout=10000)
            page.wait_for_timeout(300)
            check("UI：第 2 页 5 行", rows.count() == 5, f"rows={rows.count()}")
            check("UI：第 2 / 2 页", "第 2 / 2 页" in page.locator("[data-testid=run28b-runs-drawer]").inner_text())
            check("UI：下一页禁用（末页）", not next_btn.is_enabled())
            err_run_id = err_row["run_id"]
            err_ui = page.locator(f"[data-testid=run28b-run-row-{err_run_id}]")
            check("UI：error 行在第 2 页可见", err_ui.count() == 1)
            check("UI：error 行「失败」徽章", "失败" in err_ui.inner_text(), err_ui.inner_text().replace("\n", " | ")[:60])
            err_cell = err_ui.locator("td").nth(6)
            check("UI：错误摘要截断（CSS truncate）", "truncate" in (err_cell.get_attribute("class") or ""))
            check("UI：title 悬停 = 错误全文", err_cell.get_attribute("title") == "DSL 执行失败：列 customers.age 不存在",
                  err_cell.get_attribute("title") or "")

            # 点击真实调用行（flow_id 非空）→ 跳监控页 ?flow_id=&source=open
            real_run_id = real_rows[0]["run_id"]
            real_ui = page.locator(f"[data-testid=run28b-run-row-{real_run_id}]")
            check("UI：真实调用行在第 2 页", real_ui.count() == 1)
            real_ui.click()
            page.wait_for_url(f"**/#/monitor?flow_id={flow_id}&source=open", timeout=10000)
            # wait_for_url 在 hashchange 即返回，React 可能尚未完成页面切换——等监控页
            # 真正渲染（h1 出现）再离开，避免与后续 goto 竞态导致旧页面 Modal 残留
            page.wait_for_selector("h1:has-text('运行监控')", timeout=10000)
            check("UI：点击行跳监控页（?flow_id=&source=open）", True, page.url)

            # 回到 apikeys：Key C 空态 + Key B 单条
            page.goto(BASE + "/#/apikeys")
            page.wait_for_selector(f"[data-testid=run28b-runs-btn-{ids['C']}]", timeout=10000)
            page.click(f"[data-testid=run28b-runs-btn-{ids['C']}]")
            page.wait_for_selector("[data-testid=run28b-runs-empty]", timeout=10000)
            check("UI：Key C 空态「暂无调用记录」", "暂无调用记录" in page.locator("[data-testid=run28b-runs-empty]").inner_text())
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=run28b-runs-drawer]", state="detached", timeout=10000)
            page.click(f"[data-testid=run28b-runs-btn-{ids['B']}]")
            page.wait_for_selector("[data-testid=run28b-runs-table]", timeout=10000)
            check("UI：Key B 共 1 次调用", "共 1 次调用" in page.locator("[data-testid=run28b-runs-total]").inner_text())
            check("UI：Key B 单行「成功」徽章", "成功" in page.locator("[data-testid=run28b-runs-table] tbody tr").first.inner_text())

            check("全程 0 JS error", len(js_errors) == 0, "; ".join(js_errors[:3]))
            check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        # ============ 4. 清理 ============
        try:
            if token:
                for t in ("A", "B", "C"):
                    code, _ = api(f"/api/apikeys/{ids[t]}", "DELETE", token=token)
                    check(f"清理 Key「{t}」", code in (200, 204), f"code={code}")
                if flow_id:
                    code, _ = api(f"/api/flows/{flow_id}", "DELETE", token=token)
                    check("清理临时流程", code in (200, 204), f"code={code}")
                if ds_id:
                    code, _ = api(f"/api/datasources/{ds_id}", "DELETE", token=token)
                    check("清理临时数据源", code in (200, 204), f"code={code}")
                if alice_id:
                    # 用户无 DELETE 端点（管理页用 PATCH 启停）→ 禁用即完成清理语义
                    code, _ = api(f"/api/users/{alice_id}", "PATCH", {"is_active": False}, token=token)
                    check("清理临时用户 alice（禁用）", code == 200, f"code={code}")
        except Exception as e:
            print(f"  清理警告：{e}")
        for path in (ext_db, meta_db if SELF_MANAGE else None, preview_cfg if SELF_MANAGE else None):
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

    print(f"\n===== Run28-B API Key 调用明细下钻冒烟: {len(passed)} passed, {len(failed)} failed =====")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
