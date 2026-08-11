#!/usr/bin/env python3
"""Run23-D E2E 冒烟：用户列表批量启停（checkbox 多选 + 全选本页 + 批量工具栏 + 防自锁置灰）。

覆盖（验收标准逐条）：
1) 造数：3 个测试用户（批量甲/乙/丙）+ admin → 用户列表出现 4 行；
2) 勾选：点行 checkbox → 工具条「已选 1 项」；再勾一个 →「已选 2 项」；
3) 全选本页：表头 checkbox →「已选 4 项」（含 admin 自己）；
4) 防自锁：选中含自己 → 批量禁用按钮 disabled，title 说明「不能禁用自己」；
   取消全选 → 工具条消失；
5) 批量禁用：单选甲乙 → 确认弹窗「禁用 2 个」→ 确认 → toast「已批量禁用 2 个用户」→
   状态列「已禁用」+ 工具条消失；API 复核 is_active=false；被禁用账号登录被拒 403；
6) 批量启用：单选甲 → toast「已批量启用」→ 状态列恢复「启用」；API 复核 is_active=true；
7) 审计日志：GET /api/admin/audit-logs?action=batch_disable 条目 detail.ids 含甲乙、
   batch_enable 条目含甲；
8) 全程 0 JS error；结束清理（直连隔离库删测试用户 + 审计行）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run23_d_user_batch.py [base_url] [api_url] [meta_db]
前置: 本分支后端(8037) + 前端(5197) 已启动（独立库 /tmp/datasail_run23d.db）。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5197"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8037"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run23d.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "run23-d-user-batch")
PASSWORD = "pass123456"

# 测试用户（隔离库，清理时直连库删除）
CREATION = ["批量甲", "批量乙", "批量丙"]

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


def _purge_batch_audit(conn: sqlite3.Connection):
    """清掉本冒烟在隔离库产生的批量审计行（操作者是 admin，user_id 过滤不到，按 action 精确清）。"""
    conn.execute(
        "DELETE FROM audit_logs WHERE action IN ('batch_disable','batch_enable') AND resource_type='user'"
    )


def db_clean_users():
    """直连隔离库删测试用户 + 其审计行（用户管理无删除 API，沿用 runW2/run22D 模式）。"""
    if not os.path.exists(META_DB):
        return
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        _purge_batch_audit(conn)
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
    """建 3 个测试用户，返回 (admin_token, {用户名: 用户对象})。"""
    db_clean_users()
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    assert login.get("access_token"), f"登录失败: {login}"
    token = login["access_token"]
    users: dict = {}
    for name in CREATION:
        st, body = api("/api/users", "POST", {"username": name, "password": PASSWORD, "is_admin": False}, token)
        check(f"创建用户 {name}", st == 201, f"status={st}")
        users[name] = body
    return token, users


def cleanup(token: str):
    _, users = api("/api/users", token=token)
    ids = [u["id"] for u in users if u["username"] in CREATION]
    if os.path.exists(META_DB):
        conn = sqlite3.connect(META_DB, timeout=10)
        try:
            _purge_batch_audit(conn)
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


def main():
    token, users = seed()
    a_id, b_id, c_id = users["批量甲"]["id"], users["批量乙"]["id"], users["批量丙"]["id"]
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

            toolbar = page.locator('[data-testid="batch-toolbar"]')
            btn_disable = page.locator('[data-testid="btn-batch-disable"]')
            btn_enable = page.locator('[data-testid="btn-batch-enable"]')
            all_check = page.locator('[data-testid="user-check-all"]')

            # ===== 1) 列表就绪：4 行（admin + 3 测试用户） =====
            row_names = page.locator("table.tbl tbody tr").all_inner_texts()
            check("用户列表显示 4 行", len(row_names) == 4, f"rows={len(row_names)}")
            check("列表含 3 个测试用户", all(n in " ".join(row_names) for n in CREATION))

            # ===== 2) 勾选：工具条出现，计数递增 =====
            page.locator(f'[data-testid="user-check-{a_id}"]').click()
            page.wait_for_timeout(300)
            check("勾选甲后工具条出现", toolbar.is_visible())
            check("已选 1 项", "已选" in toolbar.inner_text() and "1" in toolbar.inner_text(), toolbar.inner_text())
            page.locator(f'[data-testid="user-check-{b_id}"]').click()
            page.wait_for_timeout(300)
            check("再勾选乙 → 已选 2 项", "已选 2 项" in toolbar.inner_text(), toolbar.inner_text())
            page.screenshot(path=os.path.join(SHOTS, "select-two.png"))

            # ===== 3) 全选本页（含 admin 自己）→ 防自锁置灰 =====
            all_check.click()
            page.wait_for_timeout(300)
            check("全选本页 → 已选 4 项", "已选 4 项" in toolbar.inner_text(), toolbar.inner_text())
            check("含自己 → 批量禁用按钮禁用", btn_disable.is_disabled())
            check("禁用按钮 title 说明防自锁", "不能禁用自己" in (btn_disable.get_attribute("title") or ""))
            page.screenshot(path=os.path.join(SHOTS, "all-selected-self-grey.png"))

            # ===== 4) 取消全选 → 工具条消失 =====
            all_check.click()
            page.wait_for_timeout(300)
            check("取消全选 → 工具条消失", toolbar.count() == 0)

            # ===== 5) 单选甲乙 → 批量禁用（确认弹窗 → toast → 状态列变化） =====
            page.locator(f'[data-testid="user-check-{a_id}"]').click()
            page.locator(f'[data-testid="user-check-{b_id}"]').click()
            page.wait_for_timeout(300)
            check("单选甲乙 → 禁用按钮可用", toolbar.is_visible() and not btn_disable.is_disabled())
            btn_disable.click()
            modal = page.locator("[role=dialog], .modal, .ds-modal").last
            modal.wait_for(state="visible", timeout=5000)
            check("批量禁用确认弹窗文案", "禁用 2 个" in modal.inner_text(), modal.inner_text())
            modal.get_by_text("禁用 2 个").first.click()
            page.wait_for_timeout(1200)
            page.screenshot(path=os.path.join(SHOTS, "after-batch-disable.png"))
            check("toast 已批量禁用 2 个用户", page.locator("text=已批量禁用 2 个用户").count() > 0)
            check("禁用后工具条消失", toolbar.count() == 0)
            row_a = page.locator("table.tbl tbody tr", has_text="批量甲").inner_text()
            row_b = page.locator("table.tbl tbody tr", has_text="批量乙").inner_text()
            check("甲状态列=已禁用", "已禁用" in row_a)
            check("乙状态列=已禁用", "已禁用" in row_b)
            check("admin 行仍启用", "已禁用" not in page.locator("table.tbl tbody tr", has_text="admin").inner_text())

            # API 复核 + 禁用账号登录被拒
            _, users_now = api("/api/users", token=token)
            state = {u["username"]: u["is_active"] for u in users_now}
            check("API 复核甲乙 is_active=false", state["批量甲"] is False and state["批量乙"] is False)
            check("API 复核 admin 仍启用", state["admin"] is True)
            st, _ = api("/api/auth/login", "POST", {"username": "批量乙", "password": PASSWORD})
            check("被禁用账号登录被拒（403 账号已禁用）", st == 403, f"status={st}")

            # ===== 6) 单选甲 → 批量启用 =====
            page.locator(f'[data-testid="user-check-{a_id}"]').click()
            page.wait_for_timeout(300)
            btn_enable.click()
            page.wait_for_timeout(1200)
            check("toast 已批量启用 1 个用户", page.locator("text=已批量启用 1 个用户").count() > 0)
            check("甲状态列恢复=启用", "启用" in page.locator("table.tbl tbody tr", has_text="批量甲").inner_text())
            _, users_now = api("/api/users", token=token)
            state = {u["username"]: u["is_active"] for u in users_now}
            check("API 复核甲 is_active=true", state["批量甲"] is True)
            check("乙仍为禁用", state["批量乙"] is False)
            page.screenshot(path=os.path.join(SHOTS, "after-batch-enable.png"))

            # ===== 7) 审计日志可查 =====
            _, audit_d = api("/api/admin/audit-logs?action=batch_disable&resource=user", token=token)
            _, audit_e = api("/api/admin/audit-logs?action=batch_enable&resource=user", token=token)
            check("审计 batch_disable 条目落库", len(audit_d["items"]) == 1, f"n={len(audit_d['items'])}")
            d_ids = set(audit_d["items"][0]["detail"].get("ids", [])) if audit_d["items"] else set()
            check("审计 detail.ids 含甲乙", d_ids == {a_id, b_id}, f"ids={sorted(d_ids)}")
            check("审计 batch_enable 条目落库", len(audit_e["items"]) == 1, f"n={len(audit_e['items'])}")
            e_ids = set(audit_e["items"][0]["detail"].get("ids", [])) if audit_e["items"] else set()
            check("启用审计 detail.ids 含甲", e_ids == {a_id}, f"ids={sorted(e_ids)}")

            # ===== 8) 0 JS error =====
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
