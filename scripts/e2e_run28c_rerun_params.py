#!/usr/bin/env python3
"""Run28-C E2E 冒烟：监控页行内重跑改参数（弹窗 JSON 编辑 → 覆盖入参快照重跑）

覆盖（验收标准逐条）：
1) 造数：1 个参数透传流程——先以失败 DSL（start 参数 name/count → script 1/0 → output）
   试运行落 1 条失败运行（入参快照 {"name":"张三","count":3}）；再保存成功 DSL 并发布 v1；
2) 失败行「重跑」→ 弹窗「重跑 #id」：JSON textarea 预填该行入参快照（张三/3）；
   未修改 → 按钮文案「重跑（原参数）」，点击不传 params 走 X1 原逻辑 →
   新运行 params 与输出均与原文一致（复用原快照语义）；
3) 再开弹窗改参数（name=李四, count=5）→ 按钮文案变「重跑（新参数）」→
   新运行行数/内容反映新参数：params 落库 {"name":"李四","count":5}、输出 name=李四 count=5、row_count=1；
4) 非法 JSON（语法错误）→ 红字「✕ 参数 JSON：…」+ 确认按钮禁用；取消关闭弹窗；
5) 全程 0 JS error；结束清理（删流程级联删运行，无残留）。

用法:
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run28c_rerun_params.py [base_url] [api_url] [meta_db]
前置: 全新隔离库后端 + vite preview（端口 5300/8050，由 run28c_smoke.sh 驱动）已启动，
      O4 首登改密标志已清除（驱动层处理）。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run28c.db"

PREFIX = "Run28C重跑参数冒烟"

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
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def _dsl(fail: bool) -> dict:
    """参数透传 DSL：start 声明 name(string 必填)/count(integer 默认 1)；
    fail=True 时插入 script 1/0 必败节点。输出节点 fields 空（参数记录直达输出）。"""
    nodes = [
        {
            "id": "n1",
            "type": "start",
            "label": "开始",
            "config": {
                "params": [
                    {"name": "name", "type": "string", "required": True},
                    {"name": "count", "type": "integer", "required": False, "default": 1},
                ]
            },
        },
    ]
    edges = []
    if fail:
        nodes += [
            {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "n3", "type": "script", "label": "脚本", "config": {"expressions": [{"as": "boom", "expr": "1/0"}]}},
            {"id": "n4", "type": "output", "label": "输出", "config": {"fields": []}},
        ]
        edges = [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
            {"id": "e3", "source": "n3", "target": "n4"},
        ]
    else:
        nodes += [{"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}}]
        edges = [{"id": "e1", "source": "n1", "target": "n2"}]
    return {"nodes": nodes, "edges": edges}


def count_runs(flow_id: int) -> int:
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        return conn.execute("SELECT COUNT(*) FROM flow_runs WHERE flow_id = ?", (flow_id,)).fetchone()[0]
    finally:
        conn.close()


def main():
    if not os.path.exists(META_DB):
        print(f"  FAIL 元数据库不存在: {META_DB}")
        raise SystemExit(1)
    stamp = str(int(time.time()))
    flow_name = f"{PREFIX}-{stamp}"
    flow_id = None
    token = ""
    try:
        _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login["access_token"]
        check("admin 登录", bool(token))

        # 清理历史残留（上次中断的运行）：软删 + permanent 彻底删除，级联清运行
        _, flows = api("/api/flows", token=token)
        _, trash = api("/api/flows?trash=1", token=token)
        for f in list(flows) + list(trash):
            if PREFIX in f["name"]:
                api(f"/api/flows/{f['id']}", "DELETE", token=token)
                api(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)

        # ============ 1. 造数：失败运行（张三/3）+ 发布成功 DSL v1 ============
        _, created = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": _dsl(fail=True)}, token)
        flow_id = created["id"]
        check("创建参数透传流程（失败 DSL）", bool(flow_id), f"flow_id={flow_id}")

        st, dbg = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {"name": "张三", "count": 3}}, token)
        assert st == 200, dbg
        assert dbg.get("error"), "试运行应失败"
        check("失败试运行落 1 条 error 运行（参数快照 张三/3）", True, dbg.get("error", "")[:40])

        st, _ = api(f"/api/flows/{flow_id}", "PUT", {"name": flow_name, "description": "", "dsl": _dsl(fail=False)}, token)
        assert st == 200
        st, pub = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
        assert st == 200, pub
        check("保存成功 DSL 并发布 v1", pub.get("version") == "v1", pub.get("version", ""))

        _, runs = api(f"/api/runs?flow_id={flow_id}", token=token)
        failed_run = next((r for r in runs["items"] if r["status"] == "error"), None)
        assert failed_run, "应有 1 条失败运行"
        failed_id = failed_run["id"]
        check("失败运行 id 取到", bool(failed_id), f"run_id={failed_id}")

        # ============ 2. UI：不改参数重跑（X1 原快照语义一致） ============
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login", timeout=120000)
            page.wait_for_selector("input[type=password]", timeout=60000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button:has-text('登录')")
            page.wait_for_function("location.hash === '#/dashboard'", timeout=240000)
            page.wait_for_timeout(800)

            page.goto(BASE + "/#/monitor", timeout=120000)
            page.wait_for_selector("h1:has-text('运行监控')", timeout=90000)
            row_btn = page.locator(f"[data-testid=run28c-rerun-btn-{failed_id}]")
            row_btn.wait_for(timeout=30000)
            check("失败行出现「重跑」按钮（run28c- 前缀）", row_btn.is_visible())

            # 打开弹窗：预填该行入参快照
            row_btn.click()
            page.wait_for_selector("[data-testid=run28c-params-input]", timeout=15000)
            page.wait_for_function(
                "() => { const t = document.querySelector('[data-testid=run28c-params-input]');"
                " return t && t.value.includes('张三') && t.value.includes('3'); }",
                timeout=15000,
            )
            check("弹窗「重跑 #id」打开且 JSON 预填原快照（张三/3）", True)
            confirm_btn = page.locator("[data-testid=run28c-confirm]")
            check("未修改时确认按钮文案「重跑（原参数）」", "重跑（原参数）" in confirm_btn.inner_text())
            check("未修改提示「将复用原入参快照」", page.locator("[data-testid=run28c-params-ok]").inner_text().count("复用原入参快照") > 0)

            # 拦截 rerun 请求延迟 0.8s，确定性断言弹窗按钮 loading 态
            page.route(
                "**/api/runs/*/rerun",
                lambda route: (time.sleep(0.8), route.continue_())[1],
            )
            confirm_btn.click()
            page.wait_for_function(
                "() => { const b = document.querySelector('[data-testid=run28c-confirm]');"
                " return b && b.innerText.includes('重跑中'); }",
                timeout=5000,
            )
            check("确认后按钮进入 loading（重跑中…）", True)
            page.unroute("**/api/runs/*/rerun")
            page.wait_for_function(
                "() => document.body.innerText.includes('重跑成功') || document.body.innerText.includes('重跑完成')",
                timeout=20000,
            )
            check("toast「重跑成功/完成：新运行 #N」", True)
            check("重跑后弹窗自动关闭", page.locator("[data-testid=run28c-params-input]").count() == 0)
            page.wait_for_timeout(1500)

            # API 校验：原参数重跑与 X1 语义一致（params 复用快照）
            _, runs2 = api(f"/api/runs?flow_id={flow_id}", token=token)
            rerun1 = next((r for r in runs2["items"] if r["source"] == "rerun"), None)
            check("不改参数重跑产生新运行（source=rerun）", rerun1 is not None)
            if rerun1:
                check("新运行 status=ok", rerun1["status"] == "ok", rerun1["status"])
                _, d1 = api(f"/api/runs/{rerun1['id']}", token=token)
                check("新运行 params 与原快照一致（张三/3，X1 语义）",
                      d1["params"] == {"name": "张三", "count": 3}, str(d1["params"]))
                rec = d1["output_preview"]["records"][0]
                check("输出内容反映原参数（name=张三 count=3）",
                      rec.get("name") == "张三" and rec.get("count") == 3, str(rec))

            # ============ 3. UI：改参数重跑（李四/5） ============
            row_btn2 = page.locator(f"[data-testid=run28c-rerun-btn-{failed_id}]")
            row_btn2.click()
            page.wait_for_selector("[data-testid=run28c-params-input]", timeout=15000)
            page.wait_for_function(
                "() => { const t = document.querySelector('[data-testid=run28c-params-input]');"
                " return t && t.value.includes('张三'); }",
                timeout=15000,
            )
            page.locator("[data-testid=run28c-params-input]").fill(
                '{\n  "name": "李四",\n  "count": 5\n}'
            )
            page.wait_for_function(
                "() => { const b = document.querySelector('[data-testid=run28c-confirm]');"
                " return b && b.innerText.includes('重跑（新参数）'); }",
                timeout=5000,
            )
            check("改参数后按钮文案变「重跑（新参数）」", True)
            check("修改后提示「将以新参数执行」", page.locator("[data-testid=run28c-params-ok]").inner_text().count("将以新参数执行") > 0)
            page.locator("[data-testid=run28c-confirm]").click()
            page.wait_for_function(
                "() => document.body.innerText.includes('重跑成功') || document.body.innerText.includes('重跑完成')",
                timeout=20000,
            )
            page.wait_for_timeout(1500)

            # API 校验：新运行行数/内容反映新参数
            _, runs3 = api(f"/api/runs?flow_id={flow_id}", token=token)
            reruns = [r for r in runs3["items"] if r["source"] == "rerun"]
            check("两条重跑记录（原参数 + 新参数）", len(reruns) == 2, f"count={len(reruns)}")
            rerun2 = max(reruns, key=lambda r: r["id"])
            check("新参数重跑新运行 status=ok / row_count=1",
                  rerun2["status"] == "ok" and rerun2["row_count"] == 1,
                  f"status={rerun2['status']} rows={rerun2['row_count']}")
            _, d2 = api(f"/api/runs/{rerun2['id']}", token=token)
            check("新运行 params 落库为新参数（李四/5）", d2["params"] == {"name": "李四", "count": 5}, str(d2["params"]))
            rec2 = d2["output_preview"]["records"][0]
            check("输出内容反映新参数（name=李四 count=5）",
                  rec2.get("name") == "李四" and rec2.get("count") == 5, str(rec2))

            # ============ 4. UI：非法 JSON → 红字 + 禁用确认 ============
            row_btn3 = page.locator(f"[data-testid=run28c-rerun-btn-{failed_id}]")
            row_btn3.click()
            page.wait_for_selector("[data-testid=run28c-params-input]", timeout=15000)
            page.locator("[data-testid=run28c-params-input]").fill('{"name": 李四}')
            page.wait_for_selector("[data-testid=run28c-params-error]", timeout=5000)
            check("非法 JSON 红字「✕ 参数 JSON：…」", "参数 JSON" in page.locator("[data-testid=run28c-params-error]").inner_text())
            check("非法 JSON 确认按钮禁用", page.locator("[data-testid=run28c-confirm]").is_disabled())
            page.locator("[data-testid=run28c-cancel]").click()
            check("取消关闭弹窗", page.locator("[data-testid=run28c-params-input]").count() == 0)

            check("0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0, str(js_errors + page_errors)[:200])
            browser.close()

        # ============ 5. 清理：删流程级联删运行 ============
        api(f"/api/flows/{flow_id}", "DELETE", token=token)
        api(f"/api/flows/{flow_id}/permanent", "DELETE", token=token)
        left = count_runs(flow_id)
        check("清理：流程删除后无残留运行记录", left == 0, f"left={left}")

        print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
        if failed:
            print("失败项:", failed)
            raise SystemExit(1)
    finally:
        if flow_id and token:
            api(f"/api/flows/{flow_id}", "DELETE", token=token)
            api(f"/api/flows/{flow_id}/permanent", "DELETE", token=token)


if __name__ == "__main__":
    main()
