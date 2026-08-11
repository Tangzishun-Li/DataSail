#!/usr/bin/env python3
"""Run26-D E2E 冒烟：残留裸「加载中…」→ Skeleton/LoadError（全局加载态统一 D2 补齐）。

覆盖（验收标准逐条）：
1) AuditLogsPage 慢加载（route 延迟 /api/admin/audit-logs）时可见 TableSkeleton
   （data-testid="skeleton"），而非纯文字「加载中…」；数据到达后表格/空态正常。
2) SettingsPage「数据保留」区慢加载（延迟 /api/settings/retention）时可见 SkeletonBlock
   骨架（data-testid="skeleton"），而非纯文字；随后保留策略输入框出现。
3) FlowEditorPage 投递记录区慢加载（延迟 /api/flows/{id}/webhook/deliveries）时
   可见轻量 SkeletonBlock 骨架，而非纯文字「加载中…」；随后空态「暂无投递记录」出现。
4) FilesPage 预览弹窗慢加载（延迟 /api/files/{id}/preview）时可见 TableSkeleton，
   而非纯文字「加载中…」；随后预览表格出现。
5) 全程 0 JS error；结束清理隔离库种子数据（文件/流程/审计）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run26d_skeleton.py [base_url] [api_url] [meta_db]
前置: 本分支后端(5300) + 前端(8050) 已启动（独立库，driver 已清 O4 首登改密标志）。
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
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run26d.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "scripts", "docs", "screenshots", "run26d-skeleton")

PASSWORD = "admin123"
SEED_FILE = "冒烟数据.csv"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", raw: bytes | None = None, content_type: str = "application/json"):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", content_type)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, data=data, timeout=120) as r:
            rd = r.read() or b"null"
            try:
                return r.status, json.loads(rd)
            except json.JSONDecodeError:
                return r.status, {"_raw": rd[:200].decode("utf-8", "replace")}
    except urllib.error.HTTPError as e:
        rd = e.read() or b"null"
        try:
            return e.code, json.loads(rd)
        except json.JSONDecodeError:
            return e.code, {"_raw": rd[:200].decode("utf-8", "replace")}


def multipart_csv(filename: str) -> tuple[bytes, str]:
    """构造 multipart/form-data 上传 CSV 的 body 与 Content-Type。"""
    boundary = "----datasail-run26d"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: text/csv\r\n\r\n"
        "name,age,city\n李唐,30,深圳\n测试,25,广州\n"
        f"\r\n--{boundary}--\r\n"
    ).encode("utf-8")
    return body, f"multipart/form-data; boundary={boundary}"


def db_clean():
    """直连隔离库删种子数据（FK 安全顺序：文件 → 流程 → 审计）。"""
    if not os.path.exists(META_DB):
        return
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        conn.execute("DELETE FROM file_assets WHERE filename = ?", (SEED_FILE,))
        conn.execute("DELETE FROM flows WHERE name = ?", ("冒烟流程",))
        conn.execute("DELETE FROM webhook_deliveries")
        conn.execute(
            "DELETE FROM audit_logs WHERE (resource_type = 'file' AND resource_id NOT IN (SELECT id FROM file_assets))"
            " OR (resource_type = 'flow' AND resource_id NOT IN (SELECT id FROM flows))"
        )
        conn.commit()
    finally:
        conn.close()


def main():
    token = ""
    db_clean()
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
    assert login.get("access_token"), f"API 登录失败: {login}"
    token = login["access_token"]
    # O4 自愈：新建库默认 must_change_password=True（首登强制跳改密页）；脚本内自证清理，
    # 不依赖 driver 顺序（admin123→admin123 同样清标志，见 backend/app/routers/me.py）
    if login.get("must_change_password"):
        st, ch = api("/api/me/password", "POST", {"old_password": PASSWORD, "new_password": PASSWORD}, token)
        check("O4 首登改密标志已清除", st == 200, f"status={st}")
    else:
        check("O4 首登改密标志无需清除", True)

    # 造数：CSV 文件（FilesPage 预览用）+ 流程（发布后生成 Webhook，投递记录区用）
    raw, ct = multipart_csv(SEED_FILE)
    st, fbody = api("/api/files", "POST", token=token, raw=raw, content_type=ct)
    check("造数：上传 CSV 文件", st == 201, f"status={st} body={fbody.get('filename')}")
    file_id = fbody.get("id")
    dsl = {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []}
    st, flow = api("/api/flows", "POST", {"name": "冒烟流程", "dsl": dsl}, token)
    check("造数：创建流程", st == 201, f"status={st}")
    flow_id = flow.get("id")
    st, pub = api(f"/api/flows/{flow_id}/publish", "POST", {}, token)
    check("造数：发布流程", st == 200, f"status={st}")
    st, wh = api(f"/api/flows/{flow_id}/webhook", "POST", {}, token)
    check("造数：生成 Webhook", st == 200 and bool(wh.get("token")), f"status={st}")

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 慢加载模拟：在页面层给指定 API 路径加延迟（fetch 包装，异步 setTimeout 不阻塞
            # Playwright 事件循环——阻塞式 route handler 的 time.sleep 会卡死 sync 循环，
            # 导致断言时看不到骨架）。hash 路由 SPA 不重新加载文档，init script 全程生效。
            page.add_init_script("""
              window.__fetchDelays = {};
              const __origFetch = window.fetch.bind(window);
              window.fetch = (...args) => {
                const url = String(args[0]);
                for (const [path, ms] of Object.entries(window.__fetchDelays)) {
                  if (url.includes(path)) {
                    return new Promise((resolve) => setTimeout(() => resolve(__origFetch(...args)), ms));
                  }
                }
                return __origFetch(...args);
              };
            """)

            def delay_api(path: str, seconds: float):
                page.evaluate(f"window.__fetchDelays[{json.dumps(path)}] = {int(seconds * 1000)}")

            def clear_delays():
                page.evaluate("window.__fetchDelays = {}")

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill(PASSWORD)
            page.click("button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=30000)
            os.makedirs(SHOTS, exist_ok=True)

            # ===== 1) AuditLogsPage：慢加载 → TableSkeleton 而非纯文字 =====
            delay_api("/api/admin/audit-logs", 2.0)
            page.goto(BASE + "/#/audit-logs")
            sk = page.locator('[data-testid="skeleton"]')
            sk.wait_for(state="visible", timeout=10000)
            check("审计日志：慢加载出现 skeleton", True)
            check("审计日志：加载期无纯文字「加载中…」", page.get_by_text("加载中…", exact=True).count() == 0)
            page.screenshot(path=os.path.join(SHOTS, "1-audit-skeleton.png"))
            # 数据到达：表格行（登录/改密等审计事件）或空态
            try:
                page.locator("table.tbl tbody tr").first.wait_for(state="visible", timeout=15000)
                check("审计日志：加载完成显示表格行", True)
            except Exception:
                page.locator("text=暂无审计记录").wait_for(state="visible", timeout=8000)
                check("审计日志：加载完成显示空态", True)
            page.wait_for_timeout(500)
            check("审计日志：加载完成期亦无纯文字「加载中…」", page.get_by_text("加载中…", exact=True).count() == 0)

            # ===== 2) SettingsPage 数据保留：慢加载 → SkeletonBlock =====
            # 注意：retention 请求在页面挂载时即发起（与 tab 无关），延迟 6s 保证
            # 点击「数据保留」tab 时请求仍在途、骨架可见
            delay_api("/api/settings/retention", 6.0)
            page.goto(BASE + "/#/settings")
            # 顶栏/分组导航与分段控件都有「数据保留」，取第一个可见的
            page.locator("button", has_text="数据保留").first.wait_for(state="visible", timeout=10000)
            page.locator("button", has_text="数据保留").first.click()
            sk2 = page.locator('[data-testid="skeleton"]')
            try:
                sk2.wait_for(state="visible", timeout=10000)
                check("设置-数据保留：慢加载出现 skeleton", True)
            except Exception:
                page.screenshot(path=os.path.join(SHOTS, "2-retention-FAIL.png"))
                print("  DEBUG url:", page.url)
                print("  DEBUG skeleton count:", sk2.count())
                print("  DEBUG retention input count:", page.locator('[data-testid^="retention-"]').count())
                raise
            check("设置-数据保留：加载期无纯文字「加载中…」", page.get_by_text("加载中…", exact=True).count() == 0)
            page.screenshot(path=os.path.join(SHOTS, "2-retention-skeleton.png"))
            page.locator('[data-testid="retention-runs_retention_days"]').wait_for(state="visible", timeout=15000)
            check("设置-数据保留：加载完成显示保留策略输入框", True)

            # ===== 3) FlowEditorPage 投递记录：慢加载 → 轻量 SkeletonBlock =====
            clear_delays()
            delay_api(f"/api/flows/{flow_id}/webhook/deliveries", 2.0)
            page.goto(BASE + f"/#/flows/{flow_id}")
            # 打开 Webhook 弹窗（投递记录面板在其中；info 先加载、投递区随后开始加载）
            page.locator('button:has-text("Webhook")').first.wait_for(state="visible", timeout=20000)
            page.locator('button:has-text("Webhook")').first.click()
            panel = page.locator("div.rounded-md", has_text="投递记录")
            panel.first.wait_for(state="visible", timeout=20000)
            sk3 = panel.locator('[data-testid="skeleton"]')
            sk3.wait_for(state="visible", timeout=10000)
            check("流程编辑器-投递记录：慢加载出现 skeleton", True)
            page.screenshot(path=os.path.join(SHOTS, "3-deliveries-skeleton.png"))
            page.locator("text=暂无投递记录").wait_for(state="visible", timeout=15000)
            check("流程编辑器-投递记录：加载完成显示空态", True)

            # ===== 4) FilesPage 预览弹窗：慢加载 → TableSkeleton =====
            clear_delays()
            delay_api(f"/api/files/{file_id}/preview", 2.0)
            page.goto(BASE + "/#/files")
            page.locator('[data-testid="file-preview-btn"]').first.click()
            sk4 = page.locator('[role="dialog"] [data-testid="skeleton"]')
            sk4.wait_for(state="visible", timeout=10000)
            check("文件-预览弹窗：慢加载出现 skeleton", True)
            page.screenshot(path=os.path.join(SHOTS, "4-preview-skeleton.png"))
            page.locator('[role="dialog"] table.tbl tbody tr').first.wait_for(state="visible", timeout=15000)
            check("文件-预览弹窗：加载完成显示预览表格", True)

            page.wait_for_timeout(500)
            js = [m for m in js_errors if "favicon" not in m.lower()]
            check("全程 0 JS error", len(js) == 0 and len(page_errors) == 0, f"console={len(js)} pageerror={len(page_errors)}")
            if js:
                print("  JS errors:", js[:5])
            if page_errors:
                print("  Page errors:", page_errors[:5])
    finally:
        db_clean()

    print(f"\n===== e2e_run26d: {len(passed)} passed, {len(failed)} failed =====")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
