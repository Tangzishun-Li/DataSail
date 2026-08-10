#!/usr/bin/env python3
"""N3 流程列表最近运行列冒烟：好流程绿徽标 / 坏流程红徽标 / 无运行 — / 点击跳 MonitorPage 过滤 flow_id

覆盖（验收标准逐条）：
1) API：/api/flows 每条流程带 last_run_id/status/at——新流程 null；跑一次后 status/时间正确；
2) 页面：好流程卡片「最近运行 成功 · 刚刚/分钟前」+ 绿色圆点；坏流程「失败」+ 红色圆点；
3) 无运行流程卡片「最近运行 —」；
4) 点击最近运行徽标 → /monitor?flow_id=N，页面出现「正在查看流程 #N」聚焦条；
5) 归档流程行同样显示最近运行（有数据则显示）；
6) 全程 0 JS 错误；结束清理（删除冒烟流程，运行记录随流程级联删除）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runN3_flows_last_run.py [base_url] [api_url]
前置: 后端(独立库) + 前端 vite dev(--host 127.0.0.1) 已启动。
"""
import json
import re
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"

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


def main():
    stamp = str(int(time.time()))
    ok_name = f"N3冒烟好-{stamp}"
    bad_name = f"N3冒烟坏-{stamp}"
    idle_name = f"N3冒烟闲-{stamp}"
    created_ids: list = []

    # ============ 0. API 预置：好流程（成功运行）/ 坏流程（失败运行）/ 闲流程（无运行） ============
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    check("预置：admin 登录拿 token", bool(token))

    ok_dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    bad_dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
            {
                "id": "n2",
                "type": "transform",
                "label": "坏转换",
                "config": {"operation": "compute", "expressions": [{"as": "x", "expr": "1/0"}]},
            },
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    s1, ok_flow = api("/api/flows", "POST", {"name": ok_name, "dsl": ok_dsl}, token)
    s2, bad_flow = api("/api/flows", "POST", {"name": bad_name, "dsl": bad_dsl}, token)
    s3, idle_flow = api("/api/flows", "POST", {"name": idle_name, "dsl": ok_dsl}, token)
    check("预置：创建好/坏/闲三个冒烟流程", s1 == 201 and s2 == 201 and s3 == 201, f"{s1}/{s2}/{s3}")
    ok_id, bad_id, idle_id = ok_flow.get("id"), bad_flow.get("id"), idle_flow.get("id")
    created_ids = [ok_id, bad_id, idle_id]

    s4, _ = api(f"/api/flows/{ok_id}/debug-run", "POST", {"params": {}}, token)
    s5, _ = api(f"/api/flows/{bad_id}/debug-run", "POST", {"params": {}}, token)
    check("预置：好流程试运行 200", s4 == 200, f"http {s4}")
    # 失败运行：引擎错误 → 400 响应，但运行历史已记录 status=error（后端既有行为，便于排查）
    check("预置：坏流程试运行 400 且已记录 error 运行", s5 == 400, f"http {s5}")

    # ============ 1. API 校验：flows list 聚合 last_run_* ============
    _, items = api("/api/flows", token=token)
    by_id = {f.get("id"): f for f in items}
    ok_item, bad_item, idle_item = by_id.get(ok_id, {}), by_id.get(bad_id, {}), by_id.get(idle_id, {})
    check("API：好流程 last_run_status=ok", ok_item.get("last_run_status") == "ok", str(ok_item.get("last_run_status")))
    check("API：好流程 last_run_at 非空", bool(ok_item.get("last_run_at")), str(ok_item.get("last_run_at")))
    check("API：好流程 last_run_id 非空", bool(ok_item.get("last_run_id")), str(ok_item.get("last_run_id")))
    check("API：坏流程 last_run_status=error", bad_item.get("last_run_status") == "error", str(bad_item.get("last_run_status")))
    check("API：闲流程 last_run_* 全为 null",
          idle_item.get("last_run_id") is None and idle_item.get("last_run_status") is None and idle_item.get("last_run_at") is None,
          str(idle_item.get("last_run_at")))

    # ============ 2. 页面：流程列表最近运行列 ============
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        # 直接注入登录态（token + me 缓存）跳过登录 UI：add_init_script 在页面脚本前以
        # 语句形式执行（传箭头函数字符串不会自调用，localStorage 不会写入）。
        # me 缓存缺省会触发 Layout 重定向 /login，因此两者一起注入。
        me = {"id": 1, "username": "admin", "nickname": None, "email": None, "is_admin": True}
        ctx.add_init_script(
            f"localStorage.setItem('datasail_token', '{token}');"
            f"localStorage.setItem('datasail_me', JSON.stringify({json.dumps(me, ensure_ascii=False)}));"
        )
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # 传输层兜底：机器高负载时浏览器 fetch 会撞上前端 15s 超时（后端其实在慢慢响应）。
        # 拦截同源 /api、/share 请求，用 urllib（30s 超时）转发到同一后端拿真实数据后 fulfill，
        # 页面渲染与交互全部走真实数据；/api/events(SSE) 不拦截（EventSource 正常连接即可）。
        def route_handler(route):
            req = route.request
            url = req.url
            if (url.startswith(BASE + "/api") or url.startswith(BASE + "/share")) and "/api/events" not in url:
                path = url[len(BASE):]  # 保留 query（如 /api/flows?archived=true）
                body = req.post_data
                try:
                    status, data = api(path, req.method, json.loads(body) if body else None, token)
                    route.fulfill(
                        status=status,
                        content_type="application/json",
                        body=json.dumps(data, ensure_ascii=False) if data not in (None, "") else "{}",
                    )
                except Exception as exc:  # noqa: BLE001
                    route.fulfill(status=502, content_type="application/json", body=json.dumps({"detail": str(exc)}))
            else:
                route.continue_()

        page.route("**/*", route_handler)

        page.goto(BASE + "/#/flows", wait_until="domcontentloaded", timeout=120000)
        page.wait_for_selector(".card.card-hover", timeout=120000)

        ok_card = page.locator(".card.card-hover", has_text=ok_name).first
        bad_card = page.locator(".card.card-hover", has_text=bad_name).first
        idle_card = page.locator(".card.card-hover", has_text=idle_name).first

        ok_text = ok_card.inner_text()
        check("卡片：好流程显示「最近运行」行", "最近运行" in ok_text)
        m = re.search(r"最近运行\s*成功 · (刚刚|\d+ 分钟前|\d+ 小时前)", ok_text)
        check("卡片：好流程「成功 + 相对时间」", bool(m), m.group(0) if m else ok_text[:120].replace("\n", "|"))
        green_dot = ok_card.locator('[class*="bg-[var(--ok)]"]')
        check("卡片：好流程状态徽标绿色圆点", green_dot.count() >= 1)

        bad_text = bad_card.inner_text()
        m = re.search(r"最近运行\s*失败 · (刚刚|\d+ 分钟前|\d+ 小时前)", bad_text)
        check("卡片：坏流程「失败 + 相对时间」", bool(m), m.group(0) if m else bad_text[:120].replace("\n", "|"))
        red_dot = bad_card.locator('[class*="bg-[var(--danger)]"]')
        check("卡片：坏流程状态徽标红色圆点", red_dot.count() >= 1)

        idle_text = idle_card.inner_text()
        check("卡片：闲流程「最近运行 —」", "最近运行" in idle_text and "—" in idle_text, idle_text[:120].replace("\n", "|"))
        check("卡片：闲流程无状态圆点", idle_card.locator('[class*="bg-[var(--ok)]"], [class*="bg-[var(--danger)]"]').count() == 0)

        # ============ 3. 点击最近运行徽标 → /monitor?flow_id=N ============
        last_run_btn = ok_card.locator("button", has_text="最近运行").first
        check("卡片：最近运行为可点击按钮", last_run_btn.count() == 1)
        last_run_btn.click()
        page.wait_for_url(f"**/#/monitor?flow_id={ok_id}", timeout=60000)
        check("点击徽标跳转 /monitor 且 URL 带 flow_id", f"#/monitor?flow_id={ok_id}" in page.url, page.url)
        page.wait_for_selector(f"text=正在查看流程 #{ok_id}", timeout=60000)
        check("MonitorPage 出现聚焦条「正在查看流程 #id」", True)

        # ============ 4. 归档流程行同样显示最近运行 ============
        s6, _ = api(f"/api/flows/{ok_id}", "PATCH", {"archived": True}, token)
        check("预置：好流程归档", s6 == 200, f"http {s6}")
        page.goto(BASE + "/#/flows", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector(".card.card-hover", timeout=60000)
        # 归档是页面内 Segmented 切换（非 URL 参数）：点击「归档」分段
        page.locator("button[aria-pressed]", has_text="归档").first.click()
        page.wait_for_timeout(800)
        arch_card = page.locator(".card.card-hover", has_text=ok_name).first
        arch_text = arch_card.inner_text()
        m = re.search(r"最近运行\s*成功 · (刚刚|\d+ 分钟前|\d+ 小时前)", arch_text)
        check("归档视图：流程行仍显示最近运行", bool(m), arch_text[:120].replace("\n", "|"))

        page.wait_for_timeout(300)
        check("全程 0 console error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))

        browser.close()

    # ============ 5. 清理：删除冒烟流程（运行记录随流程级联删除） ============
    for fid in created_ids:
        api(f"/api/flows/{fid}", "DELETE", token=token)
    _, items_after = api("/api/flows", token=token)
    leftover = [f for f in items_after if f.get("id") in created_ids]
    check("清理：冒烟流程已删除", not leftover, f"残留 {len(leftover)}")

    print(f"\n结果：{len(passed)} 通过 / {len(failed)} 失败")
    if failed:
        print("失败项：", "；".join(failed))
        sys.exit(1)
    print("N3 流程列表最近运行列冒烟全部通过 ✓")


if __name__ == "__main__":
    main()
