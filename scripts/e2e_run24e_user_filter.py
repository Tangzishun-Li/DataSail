#!/usr/bin/env python3
"""Run24-E E2E 冒烟：用户列表角色/状态筛选（Segmented 维度筛选 + 与搜索 AND 叠加 + 空态清除 + 批量联动）。

覆盖（验收标准逐条）：
1) 造数：4 个测试用户（筛甲 管理员·启用 / 筛乙 管理员·停用 / 筛丙 普通·启用 / 筛丁 普通·停用）
   + admin（管理员·启用）→ 列表 5 行；
2) 角色筛选：管理员 → 3 行（admin/甲/乙），普通用户 → 2 行（丙/丁）；
3) 状态筛选：启用 → 3 行（admin/甲/丙），停用 → 2 行（乙/丁）；
4) 与搜索 AND 叠加：管理员 + 关键词「甲」→ 仅 1 行（筛甲）；
5) 空态联动：筛空（如管理员+关键词「不存在」）→「没有匹配的用户」+「清除搜索和筛选」按钮 → 点击恢复全量 5 行；
6) 批量联动：状态=停用（2 行）→ 全选本页 → 工具栏「已选 2 项」+ 当前筛选范围内 2 个用户 → 批量启用 →
   toast「已批量启用 2 个用户」→ 停用视图筛空出现空态 → 清除 → 5 行且乙/丁恢复启用（API 复核 is_active）；
7) 全程 0 JS error；结束清理（直连隔离库删测试用户 + 审计行）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run24e_user_filter.py [base_url] [api_url] [meta_db]
前置: 本分支后端(5300) + 前端(8050) 已启动（独立库 /tmp/datasail_run24e.db）。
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
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run24e.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "run24e-user-filter")
PASSWORD = "pass123456"

# 测试用户矩阵：2 管理员 × 2 普通 × 启停各半
ADMIN_ACTIVE = "筛甲"
ADMIN_DISABLED = "筛乙"
USER_ACTIVE = "筛丙"
USER_DISABLED = "筛丁"
CREATION = [ADMIN_ACTIVE, ADMIN_DISABLED, USER_ACTIVE, USER_DISABLED]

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


def db_clean():
    """直连隔离库删测试用户 + 相关审计行（用户管理无删除 API，沿用 runW2/run22D/run23D 模式）。"""
    if not os.path.exists(META_DB):
        return
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        conn.execute(
            "DELETE FROM audit_logs WHERE action IN ('batch_disable','batch_enable') AND resource_type='user'"
        )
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


def seed() -> tuple[str, dict]:
    """建 4 个测试用户（后经 batch-disable 置停用），返回 (admin_token, {用户名: id})。"""
    db_clean()
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    assert login.get("access_token"), f"登录失败: {login}"
    token = login["access_token"]
    ids: dict = {}
    for name in CREATION:
        st, body = api("/api/users", "POST", {"username": name, "password": PASSWORD, "is_admin": False}, token)
        check(f"创建用户 {name}", st == 201, f"status={st}")
        ids[name] = body["id"]
    # 置角色：甲乙为管理员
    for name in (ADMIN_ACTIVE, ADMIN_DISABLED):
        st, _ = api(f"/api/users/{ids[name]}", "PATCH", {"is_admin": True}, token)
        check(f"置管理员 {name}", st == 200, f"status={st}")
    # 置状态：乙丁停用（复用 Run23-D 批量禁用 API）
    st, body = api("/api/users/batch-disable", "POST", {"ids": [ids[ADMIN_DISABLED], ids[USER_DISABLED]]}, token)
    check("批量禁用乙丁", st == 200 and body.get("updated") == 2, f"status={st} body={body}")
    return token, ids


def real_rows(page) -> list[str]:
    """表格真实数据行（排除空态行）。"""
    out = []
    for r in page.locator("table.tbl tbody tr").all_inner_texts():
        if "没有匹配的用户" in r or "暂无用户" in r:
            continue
        out.append(r)
    return out


def visible_names(page) -> list[str]:
    names = []
    for r in real_rows(page):
        for n in ["admin"] + CREATION:
            if n in r:
                names.append(n)
    return names


def cleanup(token: str):
    _, users = api("/api/users", token=token)
    ids = [u["id"] for u in users if u["username"] in CREATION]
    if os.path.exists(META_DB):
        conn = sqlite3.connect(META_DB, timeout=10)
        try:
            conn.execute(
                "DELETE FROM audit_logs WHERE action IN ('batch_disable','batch_enable') AND resource_type='user'"
            )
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
                "SELECT COUNT(*) FROM users WHERE username IN (%s)" % ",".join("?" * len(CREATION)),
                CREATION,
            ).fetchone()[0]
            check("清理测试用户", left == 0, f"left={left}")
        except sqlite3.Error as e:
            check("清理测试用户", False, str(e))
        finally:
            conn.close()
    else:
        check("清理测试用户", False, f"meta db 不存在: {META_DB}")


def main():
    token, ids = seed()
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

            role_all = page.locator('[data-testid="user-role-all"]')
            role_admin = page.locator('[data-testid="user-role-admin"]')
            role_user = page.locator('[data-testid="user-role-user"]')
            status_all = page.locator('[data-testid="user-status-all"]')
            status_active = page.locator('[data-testid="user-status-active"]')
            status_disabled = page.locator('[data-testid="user-status-disabled"]')
            search = page.locator('input[aria-label="搜索用户名 / 昵称"]')
            empty_filtered = page.locator('[data-testid="users-empty-filtered"]')
            btn_clear = page.locator('[data-testid="btn-clear-filter"]')
            toolbar = page.locator('[data-testid="batch-toolbar"]')
            btn_enable = page.locator('[data-testid="btn-batch-enable"]')
            all_check = page.locator('[data-testid="user-check-all"]')

            # ===== 1) 列表就绪：5 行（admin + 4 测试用户） =====
            check("用户列表显示 5 行", len(real_rows(page)) == 5, f"rows={len(real_rows(page))}")
            check("列表含 4 个测试用户", all(n in " ".join(real_rows(page)) for n in CREATION))

            # ===== 2) 角色筛选：管理员 3 行 / 普通用户 2 行 =====
            role_admin.click()
            page.wait_for_timeout(400)
            names = set(visible_names(page))
            check("角色=管理员 → 3 行", len(names) == 3, f"names={names}")
            check("管理员视图含 admin/甲/乙", names == {"admin", ADMIN_ACTIVE, ADMIN_DISABLED}, f"names={names}")
            page.screenshot(path=os.path.join(SHOTS, "role-admin.png"))
            role_user.click()
            page.wait_for_timeout(400)
            names = set(visible_names(page))
            check("角色=普通用户 → 2 行（丙/丁）", names == {USER_ACTIVE, USER_DISABLED}, f"names={names}")
            role_all.click()
            page.wait_for_timeout(400)

            # ===== 3) 状态筛选：启用 3 行 / 停用 2 行 =====
            status_active.click()
            page.wait_for_timeout(400)
            names = set(visible_names(page))
            check("状态=启用 → 3 行（admin/甲/丙）", names == {"admin", ADMIN_ACTIVE, USER_ACTIVE}, f"names={names}")
            page.screenshot(path=os.path.join(SHOTS, "status-active.png"))
            status_disabled.click()
            page.wait_for_timeout(400)
            names = set(visible_names(page))
            check("状态=停用 → 2 行（乙/丁）", names == {ADMIN_DISABLED, USER_DISABLED}, f"names={names}")
            status_all.click()
            page.wait_for_timeout(400)

            # ===== 4) 与搜索 AND 叠加：管理员 + 「甲」 → 仅筛甲 =====
            role_admin.click()
            search.fill("甲")
            page.wait_for_timeout(400)
            names = visible_names(page)
            check("管理员+搜索「甲」→ 仅筛甲 1 行", names == [ADMIN_ACTIVE], f"names={names}")
            page.screenshot(path=os.path.join(SHOTS, "admin-and-search.png"))

            # ===== 5) 空态联动：筛空 → 无匹配用户 + 清除按钮 → 恢复全量 =====
            search.fill("不存在的关键词xyz")
            page.wait_for_timeout(400)
            check("筛空 → 「没有匹配的用户」空态", empty_filtered.is_visible())
            check("空态含当前筛选说明", "管理员" in empty_filtered.inner_text() and "不存在的关键词xyz" in empty_filtered.inner_text())
            check("空态提供清除按钮", btn_clear.is_visible())
            page.screenshot(path=os.path.join(SHOTS, "empty-filtered.png"))
            btn_clear.click()
            page.wait_for_timeout(400)
            check("清除后恢复全量 5 行", len(real_rows(page)) == 5, f"rows={len(real_rows(page))}")
            check("清除后角色=全部", role_all.get_attribute("aria-pressed") == "true")
            check("清除后状态=全部", status_all.get_attribute("aria-pressed") == "true")
            check("清除后搜索框为空", search.input_value() == "")

            # ===== 6) 批量联动：停用视图全选 → 批量启用 → 视图筛空 → 清除恢复 =====
            status_disabled.click()
            page.wait_for_timeout(400)
            names = set(visible_names(page))
            check("停用视图 2 行（乙/丁）", names == {ADMIN_DISABLED, USER_DISABLED}, f"names={names}")
            all_check.click()
            page.wait_for_timeout(300)
            check("全选停用视图 → 已选 2 项", "已选" in toolbar.inner_text() and "2 项" in toolbar.inner_text(), toolbar.inner_text())
            check("工具栏显示筛选范围可操作数", "当前筛选范围内 2 个用户" in toolbar.inner_text(), toolbar.inner_text())
            btn_enable.click()
            page.wait_for_timeout(1200)
            check("toast 已批量启用 2 个用户", page.locator("text=已批量启用 2 个用户").count() > 0)
            check("停用视图筛空 → 空态出现", empty_filtered.is_visible())
            page.screenshot(path=os.path.join(SHOTS, "after-batch-enable-in-disabled-view.png"))
            _, users_now = api("/api/users", token=token)
            state = {u["username"]: u["is_active"] for u in users_now}
            check("API 复核乙丁 is_active=true", state[ADMIN_DISABLED] is True and state[USER_DISABLED] is True)
            btn_clear.click()
            page.wait_for_timeout(400)
            rows = real_rows(page)
            check("清除后 5 行", len(rows) == 5, f"rows={len(rows)}")
            check("乙丁状态列=启用", "已禁用" not in " ".join(rows))

            # ===== 7) 0 JS error =====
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
