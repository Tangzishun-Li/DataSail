#!/usr/bin/env python3
"""Run 20 E2E 冒烟：S1 设置页 — 个人资料 / 修改密码 / 偏好（设定优化）

覆盖：
1) 导航栏出现「设置」入口（齿轮），进入 /#/settings；
2) Tab1 个人资料：改昵称+邮箱 → 保存成功 toast → 顶栏 UserChip 即时显示新昵称；
3) Tab2 安全：改密 → 登出 → 新密码登录成功 → 旧密码登录失败 → 改回原密码（API 验证）；
4) Tab3 偏好：每页条数 10 / 画布缩放「适应画布」→ localStorage 持久化，刷新不丢；
5) 画布默认缩放档 50% 应用到流程编辑器（.react-flow__viewport scale=0.5）；
6) 流程列表分页：每页 10 条时出现「共 N 条 · 第 x / y 页」+ 上一页/下一页；
7) 全程 0 JS 错误；结束清理（删除临时流程、恢复偏好与密码）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_s1.py [base_url] [api_url]
前置: 本分支后端 + 前端已启动（vite dev --host 127.0.0.1）。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5179"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"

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
        return e.code, json.loads(e.read() or b"null")


def make_flow(token: str, name: str) -> int:
    _, f = api("/api/flows", "POST", {
        "name": name, "description": "",
        "dsl": {"nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ], "edges": [{"id": "e1", "source": "n1", "target": "n2"}]},
    }, token)
    return int(f.get("id") or 0)


def main():
    stamp = str(int(time.time()))
    nickname = f"S1冒烟昵称{stamp}"
    email = f"s1-{stamp}@test.local"
    new_pwd = f"newpass{stamp}"
    created_flows: list[int] = []
    token = ""

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        # 改密用例里「旧密码登录失败」是预期 401，浏览器网络层会记一条 resource 错误，属误报
        page.on(
            "console",
            lambda m: js_errors.append(m.text)
            if m.type == "error" and not ("Failed to load resource" in m.text and "401" in m.text)
            else None,
        )
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        pwd_responses: list[str] = []
        page.on("response", lambda r: pwd_responses.append(f"{r.status} {r.url}") if "/me/password" in r.url else None)

        try:
            # ============ 0. 登录 ============
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)
            page.wait_for_selector("text=新建流程", timeout=10000)
            check("admin 登录成功", "/#/flows" in page.url)

            token = page.evaluate("localStorage.getItem('datasail_token') || ''")
            check("拿到登录 token", bool(token))

            # ============ 1. 导航栏「设置」入口（齿轮，用户区附近） ============
            gear = page.locator("header a[title='设置']")
            check("导航栏出现「设置」入口（齿轮）", gear.count() == 1)
            gear.click()
            page.wait_for_url("**/#/settings", timeout=10000)
            page.wait_for_selector("text=个人资料", timeout=10000)
            check("进入设置页", "/#/settings" in page.url)

            # ============ 2. Tab1 个人资料：昵称/邮箱 + 顶栏即时刷新 ============
            nick_input = page.locator("input[placeholder*='显示在导航栏']")
            email_input = page.locator("input[type=email]")
            page.wait_for_function(
                "document.querySelector('input[type=email]') && !document.querySelector('input[type=email]').disabled"
            )
            nick_input.fill(nickname)
            email_input.fill(email)
            page.click("button:has-text('保存')")
            page.wait_for_selector("text=资料已保存", timeout=10000)
            check("个人资料保存成功 toast", True)

            page.goto(BASE + "/#/flows")
            page.wait_for_selector(f"text={nickname}", timeout=10000)
            chip = page.locator("header").get_by_text(nickname, exact=False)
            check("顶栏 UserChip 即时显示新昵称", chip.count() >= 1)

            # ============ 3. Tab2 安全：改密 → 登出 → 新旧密码验证 → 改回 ============
            page.goto(BASE + "/#/settings")
            page.wait_for_selector("text=个人资料", timeout=10000)
            page.get_by_role("button", name="安全", exact=True).click()
            page.wait_for_selector("input[placeholder='请输入当前密码']", timeout=10000)
            page.locator("input[placeholder='请输入当前密码']").fill("admin123")
            page.locator("input[placeholder='设置新密码']").fill(new_pwd)
            page.locator("input[placeholder='再次输入新密码']").fill(new_pwd)
            page.click("button:has-text('修改密码')")
            page.wait_for_selector("text=密码已修改", timeout=10000)
            check("改密成功 toast", True)

            # 登出
            page.click("header button:has-text('退出登录')")
            page.wait_for_url("**/#/login", timeout=10000)
            # 新密码登录成功
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill(new_pwd)
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)
            check("新密码登录成功", "/#/flows" in page.url)

            # 登出 → 旧密码失败
            page.click("header button:has-text('退出登录')")
            page.wait_for_url("**/#/login", timeout=10000)
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_selector("text=用户名或密码错误", timeout=10000)
            check("旧密码登录失败并提示", True)

            # 再登录（新密码）→ 改回 admin123，保证环境可复用
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill(new_pwd)
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)
            page.goto(BASE + "/#/settings")
            page.wait_for_selector("text=个人资料", timeout=10000)
            page.get_by_role("button", name="安全", exact=True).click()
            page.wait_for_selector("input[placeholder='请输入当前密码']", timeout=10000)
            page.locator("input[placeholder='请输入当前密码']").fill(new_pwd)
            page.locator("input[placeholder='设置新密码']").fill("admin123")
            page.locator("input[placeholder='再次输入新密码']").fill("admin123")
            page.click("button:has-text('修改密码')")
            page.wait_for_selector("text=密码已修改", timeout=10000)
            # 等请求落库后 API 验证（浏览器请求走 vite 代理，与脚本直连存在微小竞态）
            st = 0
            for _ in range(10):
                st, _ = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
                if st == 200:
                    break
                time.sleep(0.5)
            check("密码已改回 admin123（API 验证）", st == 200, f"status={st}")

            # ============ 4. Tab3 偏好：持久化 + 刷新不丢 ============
            page.get_by_role("button", name="偏好", exact=True).click()
            page.wait_for_selector("text=列表每页条数", timeout=10000)
            page.get_by_role("button", name="10 条", exact=True).click()
            page.get_by_role("button", name="适应画布", exact=True).click()
            time.sleep(0.3)
            ps = page.evaluate("localStorage.getItem('datasail:pref:page_size')")
            cz = page.evaluate("localStorage.getItem('datasail:pref:canvas_zoom')")
            check("偏好写入 localStorage", ps == "10" and cz == "fit", f"page_size={ps} zoom={cz}")

            page.reload(wait_until="load")
            page.wait_for_selector("text=个人资料", timeout=10000)
            page.get_by_role("button", name="偏好", exact=True).click()
            page.wait_for_selector("text=列表每页条数", timeout=10000)
            ps2 = page.evaluate("localStorage.getItem('datasail:pref:page_size')")
            cz2 = page.evaluate("localStorage.getItem('datasail:pref:canvas_zoom')")
            active10 = "accent" in (page.get_by_role("button", name="10 条", exact=True).get_attribute("class") or "")
            activeFit = "accent" in (page.get_by_role("button", name="适应画布", exact=True).get_attribute("class") or "")
            check("刷新后偏好不丢且选项高亮", ps2 == "10" and cz2 == "fit" and active10 and activeFit,
                  f"ps={ps2} cz={cz2} sel10={active10} selFit={activeFit}")

            # ============ 5. 画布默认缩放档 50% 应用到编辑器 ============
            page.evaluate("localStorage.setItem('datasail:pref:canvas_zoom', '50')")
            fid = make_flow(token, f"S1缩放-{stamp}")
            created_flows.append(fid)
            page.goto(BASE + f"/#/flows/{fid}")
            page.wait_for_selector(".react-flow__viewport", timeout=10000)
            ok_zoom = page.wait_for_function(
                """() => {
                    const el = document.querySelector('.react-flow__viewport');
                    if (!el) return false;
                    const m = getComputedStyle(el).transform;
                    const mm = m.match(/matrix\\(([^,]+)/);
                    return mm && Math.abs(parseFloat(mm[1]) - 0.5) < 0.01;
                }""",
                timeout=8000,
            )
            check("画布默认缩放 50% 生效（viewport scale=0.5）", bool(ok_zoom))
            page.evaluate("localStorage.setItem('datasail:pref:canvas_zoom', 'default')")

            # ============ 6. 流程列表分页（每页 10 条） ============
            page.evaluate("localStorage.setItem('datasail:pref:page_size', '10')")
            for i in range(11):
                created_flows.append(make_flow(token, f"S1分页-{stamp}-{i}"))
            page.goto(BASE + "/#/flows")
            page.wait_for_selector("button:has-text('下一页')", timeout=10000)
            pager = page.locator("text=共").first
            check("分页栏出现（共 N 条 · 第 1 / y 页）", "第 1 /" in (pager.inner_text() or ""), pager.inner_text())
            page.click("button:has-text('下一页')")
            page.wait_for_function(
                """() => [...document.querySelectorAll('div,span')].some(el =>
                    el.childElementCount === 0 && /第 2 \\/ 2 页/.test(el.textContent || ''))""",
                timeout=8000,
            )
            check("点击下一页 → 第 2 / 2 页", True)
            page.evaluate("localStorage.setItem('datasail:pref:page_size', '20')")

            # ============ 7. 全程 0 JS 错误 ============
            check("全程 0 JS 错误", not js_errors and not page_errors,
                  "; ".join((js_errors + page_errors)[:3]))
        finally:
            # 清理：删除临时流程（级联删版本/运行）
            for fid in created_flows:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            page.evaluate(
                "localStorage.setItem('datasail:pref:page_size','20'); localStorage.setItem('datasail:pref:canvas_zoom','default')"
            )
            browser.close()

    print(f"\n结果: {len(passed)} passed, {len(failed)} failed")
    if pwd_responses:
        print("改密请求: " + "; ".join(pwd_responses))
    if failed:
        print("失败项: " + "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
