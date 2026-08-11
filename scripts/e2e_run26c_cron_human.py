#!/usr/bin/env python3
"""Run26-C E2E 冒烟：cron 人类可读描述（列表列 + 表单实时预览，零新依赖 describeCron）

覆盖：
1) API 预置：发布流程 v1 + 建 2 个调度（cron=`0 9 * * 1-5` 与 `0 0 1 */3 *`）；
2) 列表：cron 列 code-chip 原文旁出现灰色中文描述（每周一至周五 09:00 / 每 3 个月 1 日 00:00），
   描述 span 的 title 悬浮原文；原文 chip 仍在；
3) 表单：新建弹窗内逐项填入 6 种表达式（固定/步长/范围/枚举/月步长/每日），
   ✓ 旁实时出现中文描述；非法（61 9 * * *）与空值不渲染描述（校验红字由 Run20-D 负责，不重复报错）；
4) 全程 0 JS error；结束清理（删流程，调度随级联删除）。

用法:
  python3 scripts/e2e_run26c_cron_human.py [base_url] [api_url] [meta_db]
前置: 独立隔离库后端 + 前端 preview（--host 127.0.0.1）已启动；meta_db 必须为实际隔离库路径。
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run26c.db"

passed: list[str] = []
failed: list[str] = []
js_errors: list[str] = []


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


def seed():
    """登录 + 清理旧残留 + 建流程发布 v1 + 建 2 个调度。返回 (token, flow_id, sched_ids)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"Run26C描述冒烟-{stamp}"
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("Run26C描述冒烟"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量",
             "config": {"rows": [{"id": 1, "name": "张三", "city": "杭州"}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
    flow_id = f["id"]
    st, pub = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    assert st == 200 and pub["version"] == "v1", pub
    sched_ids = []
    for name, cron in [
        ("Cron描述冒烟-每周", "0 9 * * 1-5"),
        ("Cron描述冒烟-季度", "0 0 1 */3 *"),
    ]:
        st, s = api("/api/schedules", "POST",
                    {"name": name, "flow_id": flow_id, "version": "v1", "cron": cron,
                     "params": {}, "enabled": True}, token)
        assert st == 201, s
        sched_ids.append(s["id"])
    return token, flow_id, sched_ids


def main():
    if not os.path.exists(META_DB):
        print(f"  FAIL 元数据库不存在: {META_DB}")
        raise SystemExit(1)
    token, flow_id, sched_ids = seed()
    check("预置：流程发布 v1 + 2 个调度", True, f"flow_id={flow_id}")

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(120000)
        page.on("pageerror", lambda e: js_errors.append(str(e)))

        # 登录
        page.goto(BASE + "/#/login", wait_until="domcontentloaded")
        page.wait_for_load_state("networkidle", timeout=60000)
        page.locator('input:not([type="password"])').first.fill("admin")
        page.locator('input[type="password"]').fill("admin123")
        page.locator('button[type="submit"]').click()
        page.wait_for_url("**/#/dashboard", timeout=60000)

        # 1) 调度列表：cron 列原文 chip 旁出现中文描述
        page.goto(BASE + "/#/schedules", wait_until="domcontentloaded")
        page.wait_for_load_state("networkidle", timeout=60000)
        page.wait_for_selector("text=Cron描述冒烟-每周", timeout=60000)
        page.wait_for_timeout(1500)

        row_weekly = page.locator("tr", has_text="Cron描述冒烟-每周")
        row_quarter = page.locator("tr", has_text="Cron描述冒烟-季度")
        desc_weekly = row_weekly.locator('[data-testid="schedule-cron-human"]')
        desc_quarter = row_quarter.locator('[data-testid="schedule-cron-human"]')

        check("列表：每周行出现「每周一至周五 09:00」", "每周一至周五 09:00" in (desc_weekly.text_content() or ""))
        check("列表：季度行出现「每 3 个月 1 日 00:00」", "每 3 个月 1 日 00:00" in (desc_quarter.text_content() or ""))
        check("列表：原文 code-chip 仍在（0 9 * * 1-5）",
              row_weekly.locator("code", has_text="0 9 * * 1-5").count() == 1)
        check("列表：描述 span title 悬浮原文",
              desc_weekly.get_attribute("title") == "0 9 * * 1-5",
              desc_weekly.get_attribute("title") or "")

        # 2) 表单：新建弹窗内 cron 实时中文描述（6 种表达式格式）
        page.locator("button", has_text="+ 新建定时任务").click()
        page.wait_for_selector('[data-testid="schedule-cron-input"]', timeout=60000)
        cron_input = page.locator('[data-testid="schedule-cron-input"]')
        desc_el = page.locator('[data-testid="schedule-cron-desc"]')

        cases = [
            ("0 9 * * *", "每天 09:00"),          # 固定值
            ("*/5 * * * *", "每 5 分钟"),          # 步长
            ("0 9 * * 1-5", "每周一至周五 09:00"),  # 范围
            ("30 8 1 * *", "每月 1 日 08:30"),      # 固定值（月日）
            ("0 0 1 */3 *", "每 3 个月 1 日 00:00"),  # 月步长
            ("0 9 * * 1,3,5", "每周一、三、五 09:00"),  # 枚举
        ]
        for expr, want in cases:
            cron_input.fill(expr)
            page.wait_for_selector('[data-testid="schedule-cron-desc"]', timeout=30000)
            txt = desc_el.text_content() or ""
            check(f"表单：{expr} → 「{want}」", want in txt, txt)

        # 3) 非法 / 空值：描述不渲染（Run20-D 红字负责报错，不重复）
        cron_input.fill("61 9 * * *")
        page.wait_for_selector('text=✕', timeout=30000)
        check("表单：非法 cron 描述不显示", desc_el.count() == 0)
        cron_input.fill("")
        check("表单：空 cron 描述不显示", desc_el.count() == 0)

        # 关闭弹窗
        page.keyboard.press("Escape")
        browser.close()

    # 清理：调度硬删（DELETE /api/schedules/{id}），流程软删（H6：DELETE /api/flows/{id} 仅移回收站，不级联）
    for sid in sched_ids:
        api(f"/api/schedules/{sid}", "DELETE", token=token)
    st, scheds = api("/api/schedules", token=token)
    check("清理：调度已删除", all(x["id"] not in sched_ids for x in scheds))
    api(f"/api/flows/{flow_id}", "DELETE", token=token)
    check("0 JS error", len(js_errors) == 0, "; ".join(js_errors[:3]))

    print(f"\nRun26-C 冒烟: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("FAILED:", "; ".join(failed))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
