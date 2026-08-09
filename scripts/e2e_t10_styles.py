#!/usr/bin/env python3
"""T10 样式审计：不依赖视觉模型，直接断言关键元素的计算样式（圆角/徽章色/状态点/操作列 hover）。"""
import json
import sys

from playwright.sync_api import sync_playwright

from e2e_common import BASE, api, check, summary


def main():
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    _, me = api("/api/auth/me", token=token)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(BASE + "/#/login")
        page.evaluate(
            """([t, m]) => { localStorage.setItem('datasail_token', t); localStorage.setItem('datasail_me', m) }""",
            [token, json.dumps(me)],
        )

        # ---- 数据源页 ----
        page.goto(BASE + "/#/datasources")
        page.wait_for_selector(".card:has-text('订单库')", timeout=10000)
        page.wait_for_timeout(500)
        r = page.evaluate(
            """() => {
              const card = [...document.querySelectorAll('.card')].find(c => c.textContent.includes('订单库'))
              const badge = card.querySelector('.badge')
              const dot = badge.querySelector('span[style]')
              const status = card.querySelector('.card > div:first-child > span:first-child')
              return {
                cardRadius: getComputedStyle(card).borderRadius,
                badgeText: badge.textContent.trim(),
                badgeDotBg: dot ? dot.style.background : null,
                badgeBg: getComputedStyle(badge).backgroundColor,
                statusTitle: status ? status.getAttribute('title') : null,
                statusColor: status ? getComputedStyle(status).backgroundColor : null,
              }
            }"""
        )
        check("卡片圆角 14px", r["cardRadius"] == "14px", str(r))
        check("类型徽章带色点", r["badgeDotBg"] in ("rgb(59, 130, 246)", "#3b82f6") and r["badgeText"] == "MySQL", str(r))
        check("状态点默认灰（未测试）", r["statusColor"] == "rgb(58, 58, 65)", str(r))
        # 测试连接失败 → 红点
        page.locator(".card:has-text('本地档案库') button:has-text('测试连接')").click()
        page.wait_for_selector("text=数据源 #", timeout=8000)
        page.wait_for_timeout(500)
        red = page.evaluate(
            """() => {
              const card = [...document.querySelectorAll('.card')].find(c => c.textContent.includes('本地档案库'))
              const status = card.querySelector('.card > div:first-child > span:first-child')
              return { title: status.getAttribute('title'), color: getComputedStyle(status).backgroundColor }
            }"""
        )
        check("测试失败 → 红状态点", red["title"] == "连接失败" and red["color"] == "rgb(239, 68, 68)", str(red))

        # ---- API Key 页 ----
        page.goto(BASE + "/#/apikeys")
        page.wait_for_selector("tr:has-text('报表中心')", timeout=10000)
        page.wait_for_timeout(500)
        r2 = page.evaluate(
            """() => {
              const row = [...document.querySelectorAll('tr')].find(r => r.textContent.includes('对账机器人'))
              const amber = [...row.querySelectorAll('.badge')].find(b => b.textContent.includes('天后过期'))
              const row2 = [...document.querySelectorAll('tr')].find(r => r.textContent.includes('旧版埋点采集'))
              const redB = [...row2.querySelectorAll('.badge')].find(b => b.textContent.includes('已过期'))
              const ops = row.querySelector('td:last-child > div')
              return {
                amberText: amber ? amber.textContent.trim() : null,
                amberBg: amber ? getComputedStyle(amber).backgroundColor : null,
                redText: redB ? redB.textContent.trim() : null,
                redBg: redB ? getComputedStyle(redB).backgroundColor : null,
                opsOpacityBefore: ops ? getComputedStyle(ops).opacity : null,
                maskPrefix: row2.querySelector('td:nth-child(2) span') ? row2.querySelector('td:nth-child(2) span').textContent : null,
                tblRadius: getComputedStyle(document.querySelector('.card.overflow-x-auto') || document.querySelector('.card')).borderRadius,
              }
            }"""
        )
        check("7 天内过期 → 黄徽章", "天后过期" in (r2["amberText"] or "") and r2["amberBg"] != "rgba(0, 0, 0, 0)", str(r2))
        check("已过期 → 红徽章", r2["redText"] == "已过期" and r2["redBg"] != "rgba(0, 0, 0, 0)", str(r2))
        check("Key 前缀脱敏显示", (r2["maskPrefix"] or "").endswith("…"), str(r2))
        check("操作列默认隐藏（opacity 0）", r2["opsOpacityBefore"] == "0", str(r2))
        page.hover("tr:has-text('对账机器人')")
        page.wait_for_timeout(300)
        ops_after = page.evaluate(
            """() => {
              const row = [...document.querySelectorAll('tr')].find(r => r.textContent.includes('对账机器人'))
              return getComputedStyle(row.querySelector('td:last-child > div')).opacity
            }"""
        )
        check("操作列 hover 显示（opacity 1）", ops_after == "1", str(ops_after))
        page.mouse.move(0, 0)  # 移开鼠标，避免悬停态随导航残留

        # ---- 用户页 ----
        page.goto(BASE + "/#/users")
        page.wait_for_selector("tr:has-text('e2e-t10')", timeout=10000)
        page.wait_for_timeout(500)
        r3 = page.evaluate(
            """() => {
              const row = [...document.querySelectorAll('tr')].find(r => r.textContent.includes('e2e-t10'))
              const roleBtn = row.querySelector('td:nth-child(3) button')
              const sw = row.querySelector('[role=switch]')
              const ops = row.querySelector('td:last-child > div')
              return {
                roleText: roleBtn ? roleBtn.textContent.trim() : null,
                roleDisabled: roleBtn ? roleBtn.disabled : null,
                switchChecked: sw ? sw.getAttribute('aria-checked') : null,
                opsOpacity: ops ? getComputedStyle(ops).opacity : null,
              }
            }"""
        )
        check("角色徽章（普通用户）", r3["roleText"] == "普通用户", str(r3))
        check("状态为 T2 Toggle 且启用", r3["switchChecked"] == "true", str(r3))
        check("操作列默认隐藏", r3["opsOpacity"] == "0", str(r3))
        # 管理员行：Toggle 禁用态 + 我徽章
        r4 = page.evaluate(
            """() => {
              const row = [...document.querySelectorAll('tr')].find(r => r.textContent.includes('admin'))
              const swWrap = row.querySelector('td:nth-child(4) > span > span:first-child')
              const meBadge = row.querySelector('.badge')
              return {
                pointerEvents: swWrap ? getComputedStyle(swWrap).pointerEvents : null,
                opacity: swWrap ? getComputedStyle(swWrap).opacity : null,
                meBadge: meBadge ? meBadge.textContent.trim() : null,
              }
            }"""
        )
        check("自己行 Toggle 禁用（pointer-events none）", r4["pointerEvents"] == "none", str(r4))
        check("自己行显示「我」徽章", r4["meBadge"] == "我", str(r4))

        browser.close()
    raise SystemExit(summary("T10 style audit"))


if __name__ == "__main__":
    main()
