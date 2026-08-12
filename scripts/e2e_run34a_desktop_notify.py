#!/usr/bin/env python3
"""Run34-A 桌面系统通知接通冒烟：动态 import notifyPrefs.ts 验证 fireDesktopNotification 三场景

覆盖（验收标准）：
1) 纯浏览器（无 __TAURI__ 注入）→ 返回 false，不抛错（既有降级路径）；
2) 模拟 Tauri 桌面端（window.__TAURI__.core.invoke 存在）→ 返回 true，
   invoke 收到 plugin:notification|notify 命令与 {title, body} 载荷（Run34-A 直调路径）；
3) invoke 调用失败（权限未授予等，mock reject）→ 仍返回 true、Promise 已被 .catch
   吞掉 → 无 unhandled rejection（页面 JS 错误计数不增）；
4) 全程 0 JS 错误。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run34a_desktop_notify.py [base_url]
前置: 前端 vite dev（--host 127.0.0.1:5173，v8 默认只绑 ::1 需显式 host）已启动；无需后端。
"""
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page.on("pageerror", lambda e: js_errors.append(str(e)))
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)

        page.goto(BASE + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(800)

        # 动态 import 源码模块（vite dev 支持任意 /src 模块 URL），取真实实现
        mod = page.evaluate("() => import('/src/lib/notifyPrefs.ts').then(m => m)")
        check("动态 import notifyPrefs.ts 成功", bool(mod) and "fireDesktopNotification" in mod)

        scenario_1 = page.evaluate(
            """async () => {
              const m = await import('/src/lib/notifyPrefs.ts');
              // 场景1：纯浏览器，无 __TAURI__ → 返回 false 且不抛错
              let threw = false, ret;
              try { ret = m.fireDesktopNotification({ id: '1', kind: 'schedule_failure', title: 't', body: 'b', created_at: '' }); }
              catch (e) { threw = true; ret = String(e); }
              return { threw, ret, hasTauri: !!window.__TAURI__ };
            }"""
        )
        check(
            "场景1 浏览器降级：返回 false 且不抛错",
            (not scenario_1["threw"]) and scenario_1["ret"] is False and not scenario_1["hasTauri"],
            f"ret={scenario_1['ret']} threw={scenario_1['threw']}",
        )

        scenario_2 = page.evaluate(
            """async () => {
              const calls = [];
              // 模拟 Tauri 桌面端注入：withGlobalTauri 注入的 core.invoke
              window.__TAURI__ = { core: { invoke: (cmd, args) => { calls.push({ cmd, args }); return Promise.resolve(); } } };
              const m = await import('/src/lib/notifyPrefs.ts');
              let threw = false, ret;
              try { ret = m.fireDesktopNotification({ id: '2', kind: 'key_expiring', title: 'Key 即将过期', body: '还有 7 天' }); }
              catch (e) { threw = true; ret = String(e); }
              await new Promise(r => setTimeout(r, 50));
              return { threw, ret, calls };
            }"""
        )
        ok2 = (
            (not scenario_2["threw"])
            and scenario_2["ret"] is True
            and len(scenario_2["calls"]) == 1
            and scenario_2["calls"][0]["cmd"] == "plugin:notification|notify"
            and scenario_2["calls"][0]["args"]["options"]["title"] == "API Key 预警"
            and scenario_2["calls"][0]["args"]["options"]["body"] == "还有 7 天"
        )
        check(
            "场景2 Tauri 直调：返回 true，invoke 收到 plugin:notification|notify + {title, body}",
            ok2,
            f"calls={scenario_2['calls']}",
        )

        scenario_3 = page.evaluate(
            """async () => {
              // 场景3：invoke 失败（权限未授予等）→ 静默降级：返回 true、rejection 已被 .catch 吞掉
              window.__TAURI__.core.invoke = () => Promise.reject(new Error('notification permission denied'));
              const m = await import('/src/lib/notifyPrefs.ts');
              let threw = false, ret;
              try { ret = m.fireDesktopNotification({ id: '3', kind: 'schedule_failure', title: 't', body: 'b' }); }
              catch (e) { threw = true; ret = String(e); }
              await new Promise(r => setTimeout(r, 100)); // 留出微任务时间，让 rejection 若未被捕获则触发 pageerror
              return { threw, ret };
            }"""
        )
        check(
            "场景3 invoke 失败：静默降级返回 true，rejection 已被吞掉",
            (not scenario_3["threw"]) and scenario_3["ret"] is True,
            f"ret={scenario_3['ret']}",
        )

        # 全程 JS 错误断言（场景3 若有 unhandled rejection 会在此暴露）
        page.wait_for_timeout(300)
        check("全程 0 JS 错误（含无 unhandled rejection）", len(js_errors) == 0, "; ".join(js_errors[:3]))

        browser.close()

    print(f"\n{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
