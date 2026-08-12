#!/usr/bin/env python3
"""Run38-E E2E 冒烟：当前流程存为模板（我的模板库——保存/删除/一键新建，与内置模板分栏）。

自管模式（端口 5308/8058 自起自清，避开并行卡 5300-5307/8050-8057）：全新隔离库 + 后端 +
vite dev 前端（VITE_API_BASE 直连后端）+ O4 首登改密适配。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run38e_templates.py

覆盖（验收逐条）：
1) 编辑器 RibbonBar「文件」页签新增「存为模板」按钮（title=把当前流程保存为我的模板）；
2) 点击弹 Modal：模板名称默认=流程名 / 描述默认=流程描述 → 保存 → toast「已保存到我的模板」；
3) localStorage 持久化：ds_my_templates_v1 结构（name/category=我的模板/demo=false/requires 从
   sql_source 收集=orders/field_notes/dsl 深拷贝 2 节点），reload 后仍在；
4) 流程列表「从模板新建」→ picker 分类追「我的模板」（内置后）→ 卡片出现（名/描述/依赖表）；
5) 选中新建 → 新流程节点数一致（2）；删除模板（两次点击确认）→ 分类空态提示「还没有我的模板…」；
6) 空态 reload 持久（localStorage 删除生效）；
7) 全程 0 JS error；结束清理（清 localStorage + 删测试流程 + 停服删库）。
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
BASE = "http://127.0.0.1:8058"
API = "http://127.0.0.1:5308"
PORTS = (5308, 8058)

PASSWORD = "admin123"
JWT_SECRET = "run38e-secret-0123456789abcdef"
PREFIX = "Run38E模板冒烟"
TPL_NAME = "Run38E月度对账模板"
NEW_FLOW_NAME = "Run38E模板新建冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 60):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
            raw = r.read()
            try:
                return r.status, json.loads(raw)
            except (json.JSONDecodeError, UnicodeDecodeError):
                return r.status, {"_raw_bytes": len(raw)}
    except urllib.error.HTTPError as e:
        raw = e.read() or b"null"
        try:
            return e.code, json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return e.code, {"_raw": raw[:200].decode("utf-8", "replace")}


def _port_busy(port: int) -> bool:
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
        return bool(out.stdout.strip())
    except Exception:
        return False


def _kill_port(port: int):
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
        for pid in out.stdout.split():
            try:
                os.killpg(int(pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                try:
                    os.kill(int(pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
    except Exception:
        pass


def _port_free(port: int, timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _port_busy(port):
            return True
        time.sleep(0.5)
    return False


def _start_servers(db_path: Path) -> list[subprocess.Popen]:
    for port in PORTS:
        if _port_busy(port):
            print(f"  FAIL 端口 {port} 被占用，拒绝启动")
            sys.exit(2)
    time.sleep(1)
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["DATASAIL_JWT_SECRET"] = JWT_SECRET
    b_log = open(f"/tmp/run38e-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5308", "--log-level", "warning"],
        cwd=ROOT / "backend", env=env, stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = API
    f_log = open(f"/tmp/run38e-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8058", "--strictPort"],
        cwd=ROOT / "frontend", env=fenv, stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出：{open(f'/tmp/run38e-backend-{os.getpid()}.log').read()[-800:]}")
    return [backend, frontend]


def _wait_ready(timeout: int = 150) -> bool:
    for _ in range(timeout):
        try:
            with urllib.request.urlopen(API + "/api/health", timeout=3) as r:
                b_ok = r.status == 200
        except Exception:
            b_ok = False
        try:
            with urllib.request.urlopen(BASE + "/", timeout=3) as r:
                f_ok = r.status == 200
        except Exception:
            f_ok = False
        if b_ok and f_ok:
            return True
        time.sleep(1)
    return False


def _stop_servers(procs: list[subprocess.Popen]):
    for p in procs:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except Exception:
            pass
    time.sleep(2)
    for p in procs:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except Exception:
            pass
    for port in PORTS:
        _kill_port(port)
        _port_free(port)


def main() -> int:
    if _port_busy(PORTS[0]) or _port_busy(PORTS[1]):
        print(f"  FAIL 端口 {PORTS} 被占用，退出码 2")
        return 2
    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run38e_{stamp}.db")
    procs: list[subprocess.Popen] = []
    token = ""
    flow_ids: list[int] = []

    try:
        procs = _start_servers(db_path)
        if not _wait_ready():
            print("  FAIL 服务就绪超时")
            return 1

        # ---------- 0) O4 首登改密适配 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
        token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, r2 = http("/api/me/password", "POST", {"old_password": PASSWORD, "new_password": PASSWORD}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2.get("ok") is True, str(r2))
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
            token = login2.get("access_token", "")
        assert token, "登录失败"

        # ---------- 1) API 预置：sqlite 数据源 + 2 节点流程（sql_source→output，SQL 依赖 orders 表） ----------
        st, ds = http("/api/datasources", "POST",
                      {"name": f"{PREFIX}数据源", "db_type": "sqlite", "options": {"path": "/tmp/run38e_orders.db"}}, token)
        check("API 建 sqlite 数据源", st == 201 and ds.get("id"), str(st))
        dsl = {
            "nodes": [
                {
                    "id": "n1", "type": "sql_source", "label": "订单明细", "position": {"x": 40, "y": 120},
                    "config": {"datasource_id": ds.get("id"), "sql": "SELECT id, amount FROM orders WHERE month = '{{month}}'", "params": {}},
                },
                {"id": "n2", "type": "output", "label": "输出", "position": {"x": 240, "y": 120}, "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, f = http("/api/flows", "POST", {"name": PREFIX, "description": "月度对账沉淀示例", "dsl": dsl}, token)
        check("API 建流程（2 节点）", st == 201 and f.get("id"), str(st))
        flow_id = f["id"]
        flow_ids.append(flow_id)

        # ---------- 2) UI 冒烟 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on(
                "console",
                lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None,
            )
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 登录
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill(PASSWORD)
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)

            # 2a) 编辑器：文件页签 → 存为模板 → Modal 默认值 → 保存 → toast + localStorage 结构
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_selector(".react-flow__node", timeout=15000)
            check("编辑器画布 2 节点", page.locator(".react-flow__node").count() == 2,
                  str(page.locator(".react-flow__node").count()))
            page.click("[data-testid=ribbon-tab-file]")
            page.wait_for_selector("[data-testid=ribbon-save-template]", timeout=5000)
            btn = page.locator("[data-testid=ribbon-save-template]")
            check("存为模板按钮 title=把当前流程保存为我的模板", btn.get_attribute("title") == "把当前流程保存为我的模板",
                  btn.get_attribute("title") or "")
            btn.click()
            page.wait_for_selector("[data-testid=save-template-name]", timeout=5000)
            check("存为模板 Modal 名称默认=流程名", page.locator("[data-testid=save-template-name]").input_value() == PREFIX,
                  page.locator("[data-testid=save-template-name]").input_value())
            check("存为模板 Modal 描述默认=流程描述", page.locator("[data-testid=save-template-desc]").input_value() == "月度对账沉淀示例",
                  page.locator("[data-testid=save-template-desc]").input_value())
            page.fill("[data-testid=save-template-name]", TPL_NAME)
            page.fill("[data-testid=save-template-desc]", "把月度对账流程沉淀为模板")
            page.click("[data-testid=save-template-confirm]")
            page.wait_for_selector("text=已保存到我的模板", timeout=5000)
            check("保存后 toast「已保存到我的模板」", True)

            raw = page.evaluate("() => localStorage.getItem('ds_my_templates_v1')")
            my_list = json.loads(raw) if raw else []
            ok_struct = (
                len(my_list) == 1
                and my_list[0]["name"] == TPL_NAME
                and my_list[0]["description"] == "把月度对账流程沉淀为模板"
                and my_list[0]["category"] == "我的模板"
                and my_list[0]["demo"] is False
                and my_list[0]["requires"] == ["orders"]
                and my_list[0]["field_notes"] == {}
                and len(my_list[0]["dsl"]["nodes"]) == 2
                and my_list[0]["key"].startswith("my-template-")
            )
            check("localStorage 模板结构（key 前缀/名称/分类/demo/requires=orders/field_notes/dsl 2 节点）", ok_struct,
                  json.dumps(my_list, ensure_ascii=False)[:200] if not ok_struct else "")

            # 2b) reload 持久化：模板仍在（编辑器打开再回列表验证 picker）
            page.reload()
            page.wait_for_selector(".react-flow__node", timeout=15000)
            raw2 = page.evaluate("() => localStorage.getItem('ds_my_templates_v1')")
            check("reload 后 localStorage 模板仍在（持久化）",
                  bool(raw2) and json.loads(raw2)[0]["name"] == TPL_NAME)

            # 2c) 流程列表「从模板新建」→ picker「我的模板」分类 → 卡片
            page.goto(BASE + "/#/flows")
            page.wait_for_selector("text=从模板新建", timeout=10000)
            page.click("text=从模板新建")  # 工具栏按钮（打开 C3 picker）
            page.wait_for_selector("[data-testid=tpl-cat-我的模板]", timeout=5000)
            cat_btn = page.locator("[data-testid=tpl-cat-我的模板]")
            cat_btn.click()
            page.wait_for_selector("[data-testid^=my-template-card-]", timeout=5000)
            card = page.locator("[data-testid^=my-template-card-]").first
            card_text = card.inner_text()
            check("「我的模板」分类出现该模板（名称/描述/依赖表 orders）",
                  TPL_NAME in card_text and "把月度对账流程沉淀为模板" in card_text and "orders" in card_text, card_text[:120])
            # 卡片选中 → 底部详情出现（默认即选中首个我的模板）
            page.wait_for_selector(f"text={TPL_NAME}", timeout=5000)
            check("选中我的模板后底部详情显示", True)

            # 2d) 选中新建 → 新流程节点数一致（2）；sqlite 数据源存在 → 勾「暂不绑定」跳过
            page.fill("[data-testid=tpl-flow-name]", NEW_FLOW_NAME)
            page.check("label:has-text('暂不绑定数据源')")
            page.click("[data-testid=tpl-create-btn]")
            page.wait_for_selector(".react-flow__node", timeout=15000)
            page.wait_for_timeout(600)
            check("从我的模板新建：新流程节点数一致（2）", page.locator(".react-flow__node").count() == 2,
                  str(page.locator(".react-flow__node").count()))

            # 2e) 回列表删除模板 → 空态提示；reload 后空态仍在（删除持久化）
            page.goto(BASE + "/#/flows")
            page.wait_for_selector("text=从模板新建", timeout=10000)
            page.click("text=从模板新建")
            page.wait_for_selector("[data-testid=tpl-cat-我的模板]", timeout=5000)
            page.click("[data-testid=tpl-cat-我的模板]")
            page.wait_for_selector("[data-testid^=my-template-del-]", timeout=5000)
            del_btn = page.locator("[data-testid^=my-template-del-]").first
            del_btn.click()  # 第一次：变「确认删除」
            page.wait_for_timeout(300)
            check("删除按钮二次确认态（确认删除）", "确认删除" in del_btn.inner_text(), del_btn.inner_text())
            del_btn.click()  # 第二次：真删
            page.wait_for_selector("[data-testid=my-template-empty]", timeout=5000)
            empty_text = page.locator("[data-testid=my-template-empty]").inner_text()
            check("删除后分类空态提示「还没有我的模板…」", "还没有我的模板" in empty_text and "存为模板" in empty_text, empty_text[:80])
            raw3 = page.evaluate("() => localStorage.getItem('ds_my_templates_v1')")
            check("删除后 localStorage 无模板", raw3 in (None, "", "[]"), str(raw3)[:60])

            page.reload()
            page.wait_for_selector("text=从模板新建", timeout=10000)
            page.click("text=从模板新建")
            page.wait_for_selector("[data-testid=tpl-cat-我的模板]", timeout=5000)
            page.click("[data-testid=tpl-cat-我的模板]")
            page.wait_for_selector("[data-testid=my-template-empty]", timeout=5000)
            check("reload 后空态仍在（删除持久化）", True)
            # 关闭 picker（Esc 或取消），避免残留遮罩影响后续
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)

            # 2f) 清理 UI 侧 localStorage
            page.evaluate("() => localStorage.clear()")

            browser.close()

        check("全程 0 JS 错误（console）", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 页面异常（pageerror）", len(page_errors) == 0, "; ".join(page_errors[:3]))
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check(f"主流程异常: {exc}", False)
    finally:
        _stop_servers(procs)
        for f in (db_path, db_path.with_suffix(".db-wal"), db_path.with_suffix(".db-shm")):
            try:
                f.unlink()
            except OSError:
                pass
        try:
            if token:
                for fid in flow_ids:
                    http(f"/api/flows/{fid}", "DELETE", token=token)
        except Exception:
            pass

    total = len(passed) + len(failed)
    print(f"SMOKE_RESULT: {len(passed)}/{total} passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
