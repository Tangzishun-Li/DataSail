#!/usr/bin/env python3
# Run T10 截图 + 交互冒烟：数据源 / API Key / 用户管理（三页现代化）
# 前置：后端 :8000 + 前端 vite（VITE_PROXY_TARGET=http://127.0.0.1:8000）已运行（含最新代码）
# 用法：
#   E2E_BASE=http://127.0.0.1:5175 E2E_API=http://127.0.0.1:8000 \
#   E2E_SHOTS=/Users/litz/codespace/DataSail/.worktrees/t_48a15323/docs/screenshots \
#   /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_t10_shots.py
import json
import os
import sys
from datetime import datetime, timedelta

from playwright.sync_api import sync_playwright

from e2e_common import BASE, SHOTS, api, check, summary

SHOT_DIR = f"{SHOTS}/t10-admin"


def seed(token: str):
    """首次运行播种演示数据（数据源三种类型 / Key 三种过期态 / 一个普通用户）。"""
    _, dss = api("/api/datasources", token=token)
    if len(dss) == 0:
        api("/api/datasources", "POST", {"name": "订单库（生产）", "db_type": "mysql", "host": "10.0.0.8", "port": 3306, "database": "orders", "username": "reader", "password": "secret", "options": {}}, token)
        api("/api/datasources", "POST", {"name": "用户中心", "db_type": "postgresql", "host": "10.0.0.9", "port": 5432, "database": "ucenter", "username": "app", "password": "secret", "options": {}}, token)
        api("/api/datasources", "POST", {"name": "本地档案库", "db_type": "sqlite", "host": "", "port": 0, "database": "/data/archive.db", "username": "", "password": "", "options": {"path": "/data/archive.db"}}, token)
    _, keys = api("/api/apikeys", token=token)
    if len(keys) == 0:
        api("/api/apikeys", "POST", {"name": "报表中心（长期）", "flow_id": None, "rate_limit_per_minute": 120, "expires_at": None}, token)
        soon = (datetime.utcnow() + timedelta(days=3)).isoformat() + "Z"
        api("/api/apikeys", "POST", {"name": "对账机器人", "flow_id": None, "rate_limit_per_minute": 60, "expires_at": soon}, token)
        past = (datetime.utcnow() - timedelta(days=1)).isoformat() + "Z"
        api("/api/apikeys", "POST", {"name": "旧版埋点采集", "flow_id": None, "rate_limit_per_minute": 30, "expires_at": past}, token)
    _, users = api("/api/users", token=token)
    if not any(u["username"] == "e2e-t10" for u in users):
        api("/api/users", "POST", {"username": "e2e-t10", "password": "e2e123456", "is_admin": False}, token)


def main():
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    _, me = api("/api/auth/me", token=token)
    seed(token)
    os.makedirs(SHOT_DIR, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(BASE + "/#/login")
        page.evaluate(
            """([t, m]) => { localStorage.setItem('datasail_token', t); localStorage.setItem('datasail_me', m) }""",
            [token, json.dumps(me)],
        )

        # ============ 1. 数据源页：类型徽章 + 状态点 + 测试连接失败红点 ============
        page.goto(BASE + "/#/datasources")
        page.wait_for_selector(".card:has-text('订单库')", timeout=10000)
        page.wait_for_timeout(700)
        page.screenshot(path=f"{SHOT_DIR}/01-datasources.png")
        # 测试连接（本地无外部数据库，预期失败 → 红状态点 + 错误 toast）
        card = page.locator(".card:has-text('本地档案库')")
        card.locator("button:has-text('测试连接')").click()
        page.wait_for_selector("text=数据源 #", timeout=8000)
        page.wait_for_timeout(3300)  # 等 toast 消失，红点保留
        page.screenshot(path=f"{SHOT_DIR}/01-datasources.png")
        check("数据源页截图（含失败状态点）", True)

        # ============ 2. API Key 页：脱敏前缀 + 复制反馈 + 过期徽章 + 启停 ============
        page.goto(BASE + "/#/apikeys")
        page.wait_for_selector("tr:has-text('报表中心')", timeout=10000)
        page.wait_for_timeout(700)
        page.hover("tr:has-text('对账机器人')")  # 露出操作列（hover 显示）
        page.wait_for_timeout(350)
        page.screenshot(path=f"{SHOT_DIR}/02-apikeys.png")
        # 行内复制前缀 → toast + 勾选反馈
        page.locator("tr:has-text('报表中心') button[title='复制前缀']").click()
        page.wait_for_selector("text=已复制前缀", timeout=5000)
        check("复制前缀 toast", True)
        page.wait_for_timeout(1400)
        # 启停 badge（button.badge 保留，e2e 依赖）
        page.locator("tr:has-text('报表中心') button.badge").click()
        page.wait_for_selector("text=已禁用 Key", timeout=8000)
        page.locator("tr:has-text('报表中心') button.badge").click()
        page.wait_for_selector("text=已启用 Key", timeout=8000)
        check("Key 启停切换", True)

        # ============ 3. 用户页：角色徽章 + Toggle 开关 + 禁用确认 ============
        page.goto(BASE + "/#/users")
        page.wait_for_selector("tr:has-text('e2e-t10')", timeout=10000)
        page.wait_for_timeout(700)
        page.hover("tr:has-text('e2e-t10')")  # 露出「重置密码」操作
        page.wait_for_timeout(350)
        page.screenshot(path=f"{SHOT_DIR}/03-users.png")
        # Toggle → 禁用确认弹窗 → 取消
        page.locator("tr:has-text('e2e-t10') [role=switch]").click()
        page.wait_for_selector(".ds-modal-in:has-text('禁用用户')", timeout=5000)
        check("禁用确认弹窗出现", True)
        page.click(".ds-modal-in button:has-text('取消')")
        # 角色徽章切换（切过去再切回来，保持数据原样）
        page.locator("tr:has-text('e2e-t10') button:has-text('普通用户')").click()
        page.wait_for_selector("text=已设为", timeout=8000)
        page.locator("tr:has-text('e2e-t10') button:has-text('管理员')").click()
        page.wait_for_selector("text=已取消", timeout=8000)
        check("角色徽章切换", True)

        browser.close()

    print(f"截图目录：{SHOT_DIR}")
    raise SystemExit(summary("T10 shots"))


if __name__ == "__main__":
    main()
