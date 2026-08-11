#!/usr/bin/env python3
"""Run22-D E2E 冒烟：用户管理表头点击循环排序（升序→降序→取消，纯前端）。

覆盖（验收清单）：
1) 造多用户（6 个，中文名拼音序可断言 + 混合角色/状态/最近登录空值）→ 用户列表出现；
2) 各列排序：ID（数值）/用户名（中文 localeCompare zh-CN 拼音序）/角色（普通用户→管理员）/
   状态（已禁用→启用）/最近登录（有值→空值恒最后）/创建时间（ISO 串比即时间序）；
3) 方向循环：同列 升序→降序→取消（取消后还原初始序，▲/▼ 指示与 aria-label 可断言）；
4) 空值恒排最后：最近登录列 6 人中仅 1 人有值，升/降序空值都垫底；
5) 排序与搜索共存（搜索过滤后仍可排序、清空还原）；排序后行内「重置密码」按钮仍可用（互不干扰）；
6) 全程 0 JS error；结束清理（直连隔离库删测试用户 + 审计行）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run22_d_user_sort.py [base_url] [api_url] [meta_db]
前置: 本分支后端(8027) + 前端(5187) 已启动（独立库 /tmp/datasail_run22d.db）。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5187"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8027"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run22d.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "run22-d-user-sort")
PASSWORD = "pass123456"

# 测试用户：创建序（id 序）故意与拼音序错开；陈<李<刘<王<张<赵（zh-CN pinyin）
# 角色：赵六/李四 管理员，其余普通；状态：陈七 禁用；最近登录：仅 张三 登录过（其余 null）
# 创建序: 王五(2) 张三(3) 赵六(4) 陈七(5) 刘八(6) 李四(7)  —— admin 占 id=1
CREATION = ["王五", "张三", "赵六", "陈七", "刘八", "李四"]
PYINYIN_ASC = ["陈七", "李四", "刘八", "王五", "张三", "赵六"]
PYINYIN_DESC = list(reversed(PYINYIN_ASC))
ROLE_ASC = ["王五", "张三", "陈七", "刘八", "赵六", "李四"]  # 普通用户在前（组内稳定序），管理员在后
ROLE_DESC = ["赵六", "李四", "王五", "张三", "陈七", "刘八"]  # 管理员在前（组内稳定序，非整体反转）
STATUS_ASC = ["陈七", "王五", "张三", "赵六", "刘八", "李四"]  # 已禁用在前
STATUS_DESC = ["王五", "张三", "赵六", "刘八", "李四", "陈七"]
LASTLOGIN_ASC = ["张三", "王五", "赵六", "陈七", "刘八", "李四"]  # 有值在前，空值垫底
LASTLOGIN_DESC = LASTLOGIN_ASC  # 空值恒排最后 → 降序仍有值(张三)在最前
ADMINS = {"赵六", "李四"}
DISABLED = {"陈七"}
LOGIN_ONCE = "张三"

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
        with urllib.request.urlopen(req, data=data, timeout=120) as r:
            raw = r.read() or b"null"
            return r.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        raw = e.read() or b"null"
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw[:200].decode("utf-8", "replace")}


def db_clean_users():
    """直连隔离库删测试用户 + 其审计行（用户管理无删除 API，沿用 runW2 模式）。"""
    if not os.path.exists(META_DB):
        return
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        conn.execute(
            "DELETE FROM audit_logs WHERE user_id IN (SELECT id FROM users WHERE username IN (%s))"
            % ",".join("?" * len(CREATION)),
            CREATION,
        )
        conn.execute(
            "DELETE FROM users WHERE username IN (%s)" % ",".join("?" * len(CREATION)),
            CREATION,
        )
        conn.commit()
    except sqlite3.Error as e:
        check("清理测试用户", False, str(e))
    finally:
        conn.close()


def seed() -> str:
    """建 6 个测试用户（含角色/状态差异），登录一次张三打 last_login。返回 admin token。"""
    db_clean_users()
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    for name in CREATION:
        st, _ = api(
            "/api/users",
            "POST",
            {"username": name, "password": PASSWORD, "is_admin": name in ADMINS},
            token,
        )
        check(f"创建用户 {name}", st == 201, f"status={st}")
        time.sleep(1.1)  # 错开 created_at（秒级精度），保证创建时间排序可断言
    _, users = api("/api/users", token=token)
    for u in users:
        if u["username"] == "陈七":
            st, _ = api(f"/api/users/{u['id']}", "PATCH", {"is_active": False}, token)
            check("禁用 陈七", st == 200, f"status={st}")
    st, _ = api("/api/auth/login", "POST", {"username": LOGIN_ONCE, "password": PASSWORD})
    check("张三登录一次（打 last_login）", st == 200, f"status={st}")
    return token


def cleanup(token: str):
    _, users = api("/api/users", token=token)
    ids = [u["id"] for u in users if u["username"] in CREATION]
    if os.path.exists(META_DB):
        conn = sqlite3.connect(META_DB, timeout=10)
        try:
            if ids:
                conn.execute(
                    "DELETE FROM audit_logs WHERE user_id IN (%s)" % ",".join("?" * len(ids)),
                    ids,
                )
            conn.execute(
                "DELETE FROM users WHERE username IN (%s)" % ",".join("?" * len(CREATION)),
                CREATION,
            )
            conn.commit()
            left = conn.execute(
                "SELECT COUNT(*) FROM users WHERE username IN (%s)"
                % ",".join("?" * len(CREATION)),
                CREATION,
            ).fetchone()[0]
            check("清理测试用户", left == 0, f"left={left}")
        except sqlite3.Error as e:
            check("清理测试用户", False, str(e))
        finally:
            conn.close()
    else:
        check("清理测试用户", False, f"meta db 不存在: {META_DB}")


def usernames(page) -> list[str]:
    """表格每行第 2 列（用户名）按当前显示顺序取出；过滤掉 admin 自身。"""
    out = []
    for tr in page.locator("table.tbl tbody tr").all():
        cells = tr.locator("td").all()
        if len(cells) >= 2:
            name = cells[1].inner_text().strip()
            if name in CREATION:
                out.append(name)
    return out


def main():
    token = seed()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=30000)

            os.makedirs(SHOTS, exist_ok=True)
            page.goto(BASE + "/#/users")
            page.wait_for_selector("table.tbl tbody tr", timeout=30000)
            page.wait_for_timeout(800)

            # ===== 1) 表头：6 列可排序按钮 + 操作列无按钮 =====
            head_btn = lambda: page.locator("table.tbl thead button[aria-label^='按']")
            ind = lambda label: page.locator(f'table.tbl thead span[aria-label="排序指示：{label}"]')
            check("表头 6 列可排序按钮", head_btn().count() == 6, f"buttons={head_btn().count()}")
            check("操作列表头无排序按钮", page.locator("table.tbl thead th", has_text="操作").locator("button").count() == 0)
            check("列表显示 6 个测试用户", len(usernames(page)) == 6, f"n={len(usernames(page))}")

            def expect(name_: str, want: list[str]):
                got = usernames(page)
                check(name_, got == want, " | ".join(got))

            expect("初始序=创建序（id 升序）", CREATION)

            # ===== 2) 用户名列：升序→降序→取消 循环（中文拼音序） =====
            ubtn = head_btn().filter(has_text="用户名").first
            ubtn.click()
            page.wait_for_timeout(300)
            check("用户名升序指示 ▲", ind("按用户名升序").count() == 1)
            expect("用户名升序=拼音序（陈<李<刘<王<张<赵）", PYINYIN_ASC)
            ubtn.click()
            page.wait_for_timeout(300)
            check("用户名降序指示 ▼", ind("按用户名降序").count() == 1)
            expect("用户名降序=拼音逆序", PYINYIN_DESC)
            ubtn.click()
            page.wait_for_timeout(300)
            check("再点取消（无排序指示）", ind("按用户名升序").count() == 0 and ind("按用户名降序").count() == 0)
            expect("取消后还原创建序", CREATION)

            # ===== 3) ID 列：数值排序 =====
            ibtn = head_btn().filter(has_text="ID").first
            ibtn.click()
            page.wait_for_timeout(300)
            expect("ID 升序=创建序", CREATION)
            ibtn.click()
            page.wait_for_timeout(300)
            expect("ID 降序=创建逆序", list(reversed(CREATION)))
            ibtn.click()
            page.wait_for_timeout(300)

            # ===== 4) 角色列：普通用户→管理员（0/1 数值比） =====
            rbtn = head_btn().filter(has_text="角色").first
            rbtn.click()
            page.wait_for_timeout(300)
            check("角色升序指示 ▲", ind("按角色升序").count() == 1)
            expect("角色升序=普通用户在前", ROLE_ASC)
            rbtn.click()
            page.wait_for_timeout(300)
            expect("角色降序=管理员在前", ROLE_DESC)
            rbtn.click()
            page.wait_for_timeout(300)

            # ===== 5) 状态列：已禁用→启用 =====
            sbtn = head_btn().filter(has_text="状态").first
            sbtn.click()
            page.wait_for_timeout(300)
            expect("状态升序=已禁用(陈七)在前", STATUS_ASC)
            sbtn.click()
            page.wait_for_timeout(300)
            expect("状态降序=已禁用(陈七)最后", STATUS_DESC)
            sbtn.click()
            page.wait_for_timeout(300)

            # ===== 6) 最近登录列：空值恒排最后（升/降序都垫底） =====
            lbtn = head_btn().filter(has_text="最近登录").first
            lbtn.click()
            page.wait_for_timeout(300)
            expect("最近登录升序=有值(张三)在前、空值垫底", LASTLOGIN_ASC)
            check("最近登录升序空值行显示 从未登录", page.locator("table.tbl tbody tr", has_text="李四").inner_text().find("从未登录") >= 0)
            lbtn.click()
            page.wait_for_timeout(300)
            check("最近登录降序指示 ▼", ind("按最近登录降序").count() == 1)
            expect("最近登录降序空值仍垫底（张三仍最前）", LASTLOGIN_DESC)
            lbtn.click()
            page.wait_for_timeout(300)

            # ===== 7) 创建时间列：ISO 串比即时间序 =====
            cbtn = head_btn().filter(has_text="创建时间").first
            cbtn.click()
            page.wait_for_timeout(300)
            expect("创建时间升序=最旧在前（创建序）", CREATION)
            cbtn.click()
            page.wait_for_timeout(300)
            expect("创建时间降序=最新在前", list(reversed(CREATION)))
            cbtn.click()
            page.wait_for_timeout(300)
            expect("全部取消后还原创建序", CREATION)

            # ===== 8) 排序与搜索共存 + 操作列不干扰 =====
            page.locator("input[aria-label='搜索用户名 / 昵称']").fill("赵")
            page.wait_for_timeout(400)
            got = usernames(page)
            check("搜索「赵」过滤出赵六", got == ["赵六"], " | ".join(got))
            page.locator("input[aria-label='搜索用户名 / 昵称']").fill("")
            page.wait_for_timeout(400)
            expect("清空搜索还原全量", CREATION)

            # 排序态下点行内重置密码 → 弹窗正常（互不干扰）
            ubtn.click()
            page.wait_for_timeout(300)
            page.locator("table.tbl tbody tr", has_text="张三").hover()
            page.locator("table.tbl tbody tr", has_text="张三").get_by_text("重置密码").click()
            modal = page.locator("[role=dialog], .modal, .ds-modal").last
            modal.wait_for(state="visible", timeout=5000)
            check("排序态下重置密码弹窗打开（张三）", "张三" in modal.inner_text())
            page.screenshot(path=os.path.join(SHOTS, "users-sorted-reset.png"))
            modal.get_by_text("取消").first.click()
            modal.wait_for(state="hidden", timeout=5000)
            page.wait_for_timeout(300)
            ubtn.click()  # asc→desc
            page.wait_for_timeout(300)
            ubtn.click()  # desc→取消
            page.wait_for_timeout(300)
            check("重置弹窗关闭后排序可继续循环（取消还原创建序）", usernames(page) == CREATION)

            check("全程 0 JS error", not js_errors and not page_errors, f"console={len(js_errors)} page={len(page_errors)}")
            if js_errors:
                print("  JS errors:", js_errors[:5])
    finally:
        cleanup(token)

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()


