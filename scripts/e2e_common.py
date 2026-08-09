"""E2E 冒烟脚本公共库（A6 结构优化：run7~16 重复模板提取）。

提供：BASE/API/SHOTS 常量、check() 断言记录、api() 后端 JSON 调用、
summary() 汇总退出、login() 登录。

用法：
    from playwright.sync_api import sync_playwright
    from e2e_common import BASE, API, SHOTS, check, api, summary

    # 脚本末尾（有失败时退出码 1）：
    sys.exit(summary("Run N E2E"))

地址解析顺序：命令行参数 > 环境变量 E2E_BASE / E2E_API / E2E_SHOTS > 默认
（http://localhost:5173 / http://127.0.0.1:8000 / docs/screenshots）。
"""
import json
import os
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("E2E_BASE", "http://localhost:5173")
API = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("E2E_API", "http://127.0.0.1:8000")
SHOTS = os.environ.get("E2E_SHOTS", "/Users/litz/codespace/DataSail/docs/screenshots")

# (名称, 是否通过) 记录，脚本末尾用 summary() 汇总
results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, extra: str = "") -> None:
    """记录一条断言结果并打印（ok: / FAIL:）。"""
    results.append((name, bool(ok)))
    print(("  ok: " if ok else "  FAIL: ") + name + (f"  {extra}" if extra else ""))


def api(path: str, method: str = "GET", body=None, token: str | None = None):
    """请求后端 JSON API，返回 (status, json)。"""
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def summary(title: str = "E2E") -> int:
    """打印汇总并返回退出码（有失败返回 1）。"""
    failed = [n for n, ok in results if not ok]
    print(f"\n{title}: {len(results) - len(failed)}/{len(results)} 通过")
    if failed:
        print("失败项:", failed)
        return 1
    return 0


def login(page, username: str = "admin", password: str = "admin123") -> None:
    """登录页走一遍表单并等待进入流程列表。"""
    page.goto(BASE + "/#/login")
    page.wait_for_selector("input[type=password]", timeout=10000)
    page.fill("input:not([type=password])", username)
    page.fill("input[type=password]", password)
    page.click("button:has-text('登录')")
    page.wait_for_timeout(700)
