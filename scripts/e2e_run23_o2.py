#!/usr/bin/env python3
"""O2 Webhook 投递记录前端冒烟：发布流程 → 生成 Webhook → 触发必然失败
（http_source 指向 127.0.0.1:9 死端口）→ 打开 WebhookDialog「投递记录」→
断言失败条目（红徽标 + HTTP 500 + 错误文案 + 第 4 次尝试 + 时间）→
刷新按钮可用 → 未触发过的 Webhook 显示空态文案 → 0 JS error → 清理。

覆盖（验收标准）：
1) 投递记录块出现「投递记录（最近 20 条）」标题 + 刷新按钮；
2) 失败触发后展示 4 条失败条目（I3 重试 1+3 次）：badge-red「失败」+ HTTP 500
   + 错误摘要（可点击展开）+ 第 N 次尝试 + fmtTime 时间非空；
3) 点「刷新」后条目仍在（后端持久化，非会话态）；
4) 无投递记录时显示「暂无投递记录，触发一次 Webhook 后可见」；
5) 全程 0 JS error；结束清理（删除冒烟流程，投递日志级联清理）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run23_o2.py [base_url] [api_url]
前置: 后端(8016, 独立 DATASAIL_DATABASE_URL) + 前端(5176, VITE_PROXY_TARGET 指向后端) 已启动。
"""
import json
import re
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5176"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8016"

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
    stamp = str(int(time.time()))[-6:]
    fail_name = f"O2冒烟-必失败-{stamp}"
    empty_name = f"O2冒烟-空态-{stamp}"
    fail_flow = empty_flow = None
    token = ""

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # ============ 0. 登录 ============
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            token = page.evaluate("localStorage.getItem('datasail_token') || ''")
            check("admin 登录成功并拿到 token", bool(token))

            # ============ 1. API 准备：必失败流程（http_source → 死端口）+ 空态流程 ============
            # 死端口说明：本机 Clash TUN 全量拦截，127.0.0.1:9/1/59999 会 3s 超时、
            # 6553/12345 快速返回 502——两种失败模式都必然失败。断言与后端实际返回
            # 对齐（数据驱动），不硬编码状态码/文案，保证在无 TUN 拦截的机器（连接拒绝）同样成立。
            fail_dsl = {
                "nodes": [
                    {
                        "id": "n1",
                        "type": "http_source",
                        "label": "死端口",
                        "config": {"url": "http://127.0.0.1:6553", "method": "GET", "timeout": 3},
                    },
                    {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
                ],
                "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
            }
            st, r = api("/api/flows", "POST", {"name": fail_name, "dsl": fail_dsl}, token)
            check("API 创建必失败流程", st == 201 and r.get("id"), f"status={st}")
            fail_flow = r["id"]

            st, _ = api(f"/api/flows/{fail_flow}/publish", "POST", {}, token)
            check("API 发布必失败流程", st == 200, f"status={st}")
            st, r = api(f"/api/flows/{fail_flow}/webhook", "POST", {}, token)
            check("API 生成必失败流程 Webhook", st == 200 and r.get("url"), f"status={st}")
            fail_url = r["url"]

            empty_dsl = {
                "nodes": [
                    {
                        "id": "n1",
                        "type": "constant",
                        "label": "常量",
                        "config": {"fields": ["a"], "rows": [{"a": 1}]},
                    },
                    {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
                ],
                "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
            }
            st, r = api("/api/flows", "POST", {"name": empty_name, "dsl": empty_dsl}, token)
            check("API 创建空态流程", st == 201 and r.get("id"), f"status={st}")
            empty_flow = r["id"]
            st, _ = api(f"/api/flows/{empty_flow}/publish", "POST", {}, token)
            check("API 发布空态流程", st == 200, f"status={st}")
            st, r = api(f"/api/flows/{empty_flow}/webhook", "POST", {}, token)
            check("API 生成空态流程 Webhook（不触发）", st == 200 and r.get("url"), f"status={st}")

            # ============ 2. 触发必失败 Webhook（I3 重试 1+3 次，退避 1s/5s/30s ≈ 36s） ============
            req = urllib.request.Request(API + fail_url, method="POST")
            req.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(req, data=b"{}", timeout=90) as resp:
                    check("必失败 Webhook 触发返回非 4xx/5xx", False, f"意外 200 status={resp.status}")
            except urllib.error.HTTPError as e:
                check("必失败 Webhook 触发返回 4xx/5xx", e.code >= 400, f"code={e.code}")
                raw = e.read()
                detail = json.loads(raw or b"{}").get("detail", "")
                check("触发响应 detail 非空（最后失败原因）", bool(detail), detail[:80])

            # API 侧验证 4 条失败投递日志（数据驱动：记录实际状态码/错误文案供 UI 断言复用）
            # Run26-B 起响应为 {items, total, offset, limit}，解包 items
            st, rows = api(f"/api/flows/{fail_flow}/webhook/deliveries", token=token)
            rows = rows.get("items", rows)
            check("deliveries 端点返回 4 条（1 初始 + 3 重试）", st == 200 and len(rows) == 4, f"n={len(rows)}")
            check("4 条全部 failed", all(d["status"] == "failed" for d in rows), str([d["status"] for d in rows]))
            check("attempts 为 1..4 且新→旧倒序", [d["attempts"] for d in rows] == [4, 3, 2, 1], str([d["attempts"] for d in rows]))
            check("response_status 均 >= 400", all((d["response_status"] or 0) >= 400 for d in rows), str([d["response_status"] for d in rows]))
            check("error 摘要非空（失败原因落库）", all(d["response_snippet"] for d in rows), rows[0]["response_snippet"][:60])
            check("created_at 非空（落库时间）", all(d.get("created_at") for d in rows))
            last_status = rows[0]["response_status"]
            last_snippet = rows[0]["response_snippet"]

            # ============ 3. UI：打开必失败流程 WebhookDialog → 投递记录 ============
            page.goto(BASE + f"/#/flows/{fail_flow}")
            page.wait_for_selector("button:has-text('Webhook')", timeout=15000)
            page.click("button:has-text('Webhook')")
            page.wait_for_selector("text=Webhook 触发运行", timeout=10000)
            modal = page.locator(".ds-modal-in")
            check("WebhookDialog 打开", True)

            # 等投递列表渲染完成（delivTotal 已 set，标题才带总数）再断言标题
            page.wait_for_selector(".ds-modal-in ul li", timeout=10000)
            section = modal.locator("text=/投递记录（共 \\d+ 条）/")
            check("投递记录块出现（标题带总数+刷新按钮）", section.count() == 1 and modal.locator("button:has-text('刷新')").count() == 1)

            # 4 条失败条目：红徽标 + 状态码 + 错误摘要 + 第 N 次尝试 + 时间
            page.wait_for_selector(".ds-modal-in .badge-red", timeout=10000)
            reds = modal.locator(".badge-red")
            check("失败条目 4 条（红徽标）", reds.count() == 4, f"n={reds.count()}")
            check(f"条目均带 HTTP {last_status} 标识", modal.locator(f"text=HTTP {last_status}").count() >= 4)
            check("存在「第 4 次尝试」", modal.locator("text=第 4 次尝试").count() == 1)
            check("错误摘要可见（与后端落库文案一致）", modal.locator(f"text={last_snippet}").count() >= 1, last_snippet[:60])
            first_item = modal.locator("ul li").first
            t = first_item.inner_text()
            check("首条（最新 attempt=4）含失败/HTTP/尝试/错误文案", "失败" in t and f"HTTP {last_status}" in t and "第 4 次尝试" in t and last_snippet in t, t[:120])
            check("条目时间显示为具体时间（fmtTime，非 — 占位）", bool(re.search(r"\d{1,4}[/-]\d{1,2}[/-]\d{1,4}", t)), t[-60:])

            # 错误摘要可展开（点开显示完整文案，▾ 收起态标识消失）
            snip = modal.locator("button", has_text=last_snippet[:20]).first
            before = snip.inner_text()
            snip.click()
            page.wait_for_timeout(200)
            after = modal.locator("button", has_text=last_snippet[:20]).first.inner_text()
            check("错误摘要可点击展开（▾ 收起态标识消失）", "▾" in before and "▾" not in after, f"before={before[-30:]} after={after[-30:]}")

            # 刷新按钮：数据持久
            modal.locator("button:has-text('刷新')").click()
            page.wait_for_timeout(800)
            check("点刷新后失败条目仍 4 条（持久化）", modal.locator(".badge-red").count() == 4)

            # ============ 4. UI：空态流程 → 暂无投递记录 ============
            page.goto(BASE + f"/#/flows/{empty_flow}")
            page.wait_for_selector("button:has-text('Webhook')", timeout=15000)
            page.click("button:has-text('Webhook')")
            page.wait_for_selector("text=Webhook 触发运行", timeout=10000)
            modal = page.locator(".ds-modal-in")
            empty_el = modal.locator("text=暂无投递记录，触发一次 Webhook 后可见")
            empty_el.wait_for(timeout=10000)
            check("空态文案「暂无投递记录，触发一次 Webhook 后可见」", empty_el.count() == 1)
            check("空态下无失败条目", modal.locator(".badge-red").count() == 0)

            # ============ 5. 0 JS error ============
            real = [e for e in js_errors + page_errors if "favicon" not in e.lower()]
            check("全程 0 JS error", len(real) == 0, "; ".join(real[:3]))
            browser.close()
    except Exception as exc:
        check(f"浏览器流程未崩溃（异常：{exc}）", False)
        raise
    finally:
        # ============ 6. 清理：删除冒烟流程（webhook/投递日志级联） ============
        deleted = 0
        for fid in (fail_flow, empty_flow):
            if fid:
                st, _ = api(f"/api/flows/{fid}", method="DELETE", token=token)
                if st in (200, 204):
                    deleted += 1
                else:
                    # 兜底：token 失效（如中途崩溃）时直接查库确认最终态
                    print(f"  ! 清理 {fid} 返回 {st}")
        check("冒烟流程清理完成（级联删除 webhook/投递日志）", deleted == 2, f"deleted={deleted}")

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
