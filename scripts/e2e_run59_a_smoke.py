#!/usr/bin/env python3
"""Run59-A 冒烟：pivot（行转列）/ unpivot（列转行）transform 操作全链路。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5390/8140，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run59-A 验收，≥15 断言）：
1) API pivot：mock 数据源（4 行 dept_0..3 × month_0..3）→ pivot(sum) debug-run，
   宽表 4 行 × 4 动态列，每行恰 1 个非零单元格（对角线），schema 含动态列；
2) API unpivot：mock（2 行 id/q1/q2）→ unpivot debug-run，长表 4 行
   （2 行 × 2 值列），列 = id/variable/value，variable 值域 {q1,q2}；
3) API 非法配置：pivot 缺 pivot_field / unpivot 缺 value_fields 保存流程 → 422 带 detail；
4) UI 操作下拉：选中 transform 节点 → 属性面板操作下拉含「行转列 pivot」「列转行 unpivot」；
5) UI pivot 面板：切换 op=pivot → 分组/聚合/字段面板渲染（testid pivot-group-by / pivot-agg），
   缺字段时前端错误提示（pivot-error）；
6) UI unpivot 面板：切换 op=unpivot → 保留字段/键列名/值列名渲染（unpivot-id-fields /
   unpivot-key-name / unpivot-value-name），缺展开字段时前端错误提示（unpivot-error）；
7) 全程 0 JS error / 0 pageerror；结束清理（进程 + 临时库含 wal/shm + 预览配置，复核端口空闲）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run59_a_smoke.py
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E59A_API_PORT", "5390"))
WEB_PORT = int(os.environ.get("E2E59A_WEB_PORT", "8140"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run59A pivot/unpivot 冒烟"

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
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def _ports_free() -> bool:
    for port in PORTS:
        r = subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True)
        if r.stdout.strip():
            return False
    return True


_our_pgids: list[int] = []


def _kill_ports():
    for pgid in _our_pgids:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pgid, sig)
            except (ProcessLookupError, PermissionError):
                pass
    time.sleep(1)
    for port in PORTS:
        subprocess.run(f"lsof -ti tcp:{port} | xargs kill -9 2>/dev/null", shell=True)


def _wait_ready(timeout: int = 120) -> bool:
    for _ in range(timeout):
        try:
            with urllib.request.urlopen(API + "/api/health", timeout=2) as r:
                b_ok = r.status == 200
            with urllib.request.urlopen(BASE + "/", timeout=2) as r:
                f_ok = r.status == 200
            if b_ok and f_ok:
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def _mock_dsl(nodes: list[dict]) -> dict:
    """mock sql_source + transforms + output 的标准流程骨架。"""
    edges = []
    for i in range(len(nodes) - 1):
        edges.append({"id": f"e{i}", "source": nodes[i]["id"], "target": nodes[i + 1]["id"]})
    return {"nodes": nodes, "edges": edges}


def _src_node(nid: str, columns: list[dict], rows: int) -> dict:
    return {
        "id": nid,
        "type": "sql_source",
        "label": "示例",
        "config": {
            "datasource_id": None,
            "mock_rows": rows,
            "mock_columns": columns,
            "sql": "SELECT 1",
            "params": {},
        },
    }


def _create_flow(client_http, token: str, name: str, dsl: dict) -> tuple[int, int | None]:
    st, body = client_http(
        "/api/flows", "POST", {"name": name, "description": "", "dsl": dsl}, token
    )
    return st, (body.get("id") if isinstance(body, dict) else None)


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run59a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d59a-preview.config.ts"
    admin_token = ""

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()
        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            f"    port: {WEB_PORT},\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "    proxy: {\n"
            f"      '/api': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
            "    },\n"
            "  },\n"
            "})\n",
            encoding="utf-8",
        )
        if not (ROOT / "frontend" / "dist" / "index.html").exists():
            print("dist 缺失，先 vite build …")
            r = subprocess.run(
                ["node", "node_modules/vite/bin/vite.js", "build"],
                cwd=ROOT / "frontend",
                capture_output=True,
                text=True,
            )
            assert r.returncode == 0, r.stderr[-2000:]

        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["DATASAIL_DATABASE_URL"] = f"sqlite:///{db_path}"
        env["DATASAIL_JWT_SECRET"] = f"run59a-{stamp}-secret-0123456789abcdef"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
            cwd=ROOT / "backend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        _our_pgids.append(backend_proc.pid)
        frontend_proc = subprocess.Popen(
            ["npx", "vite", "preview", "--config", preview_cfg.name],
            cwd=ROOT / "frontend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        _our_pgids.append(frontend_proc.pid)
        check("自管服务就绪（后端 %d + 前端 %d）" % (API_PORT, WEB_PORT), _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配 + 登录 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200)
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"
        check("admin 登录成功", bool(admin_token))

        created_ids: list[int] = []

        # ---------- 2. API pivot：mock 4 行 → debug-run 宽表对角 ----------
        pivot_dsl = _mock_dsl([
            _src_node(
                "n1",
                [
                    {"name": "dept", "type": "string"},
                    {"name": "month", "type": "string"},
                    {"name": "amount", "type": "number"},
                ],
                4,
            ),
            {
                "id": "n2", "type": "transform", "label": "透视",
                "config": {"operation": "pivot", "group_by": ["dept"], "pivot_field": "month", "value_field": "amount", "agg": "sum"},
            },
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ])
        st, fid = _create_flow(http, admin_token, "pivot-flow", pivot_dsl)
        check("API 建 pivot 流程 201", st == 201, f"st={st}")
        if st == 201 and fid:
            created_ids.append(fid)
            resp = http(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, admin_token)
            st_run, body = resp
            check("API pivot debug-run 200", st_run == 200, f"st={st_run}")
            if st_run == 200:
                out = body["outputs"]["n3"]["records"]
                rows_ok = len(out) == 4 and {r["dept"] for r in out} == {f"dept_{i}" for i in range(4)}
                cols = [k for k in out[0].keys() if k != "dept"]
                cols_ok = set(cols) == {f"month_{i}" for i in range(4)}
                diag_ok = all(sum(1 for c in cols if r[c] != 0) == 1 for r in out)
                check("API pivot 宽表 4 行 × 4 动态列", rows_ok and cols_ok, str(cols))
                check("API pivot 每行恰 1 个非零单元格（对角）", diag_ok, str([{c: r[c] for c in cols if r[c]} for r in out]))
                # schema 推断：node_outputs[n2] 的 schema 含 group_by + 动态列
                sch = [c["name"] for c in body["node_outputs"]["n2"]["schema"]]
                check("API pivot schema 推断 = dept + 动态列", sch == ["dept", *cols], str(sch))

        # ---------- 3. API unpivot：mock 2 行 × 2 值列 → 长表 4 行 ----------
        unpivot_dsl = _mock_dsl([
            _src_node(
                "n1",
                [
                    {"name": "id", "type": "number"},
                    {"name": "q1", "type": "number"},
                    {"name": "q2", "type": "number"},
                ],
                2,
            ),
            {
                "id": "n2", "type": "transform", "label": "逆透视",
                "config": {"operation": "unpivot", "id_fields": ["id"], "value_fields": ["q1", "q2"]},
            },
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ])
        st, fid = _create_flow(http, admin_token, "unpivot-flow", unpivot_dsl)
        check("API 建 unpivot 流程 201", st == 201, f"st={st}")
        if st == 201 and fid:
            created_ids.append(fid)
            st_run, body = http(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, admin_token)
            check("API unpivot debug-run 200", st_run == 200, f"st={st_run}")
            if st_run == 200:
                out = body["outputs"]["n3"]["records"]
                rows_ok = len(out) == 4
                cols = [c["name"] for c in body["node_outputs"]["n2"]["schema"]]
                cols_ok = cols == ["id", "variable", "value"]
                vars_ok = {r["variable"] for r in out} == {"q1", "q2"}
                check("API unpivot 长表 4 行（2×2）", rows_ok, f"rows={len(out)}")
                check("API unpivot 列 = id/variable/value", cols_ok, str(cols))
                check("API unpivot variable 值域 {q1,q2}", vars_ok, str({r["variable"] for r in out}))

        # ---------- 4. API 非法配置 422 ----------
        bad_pivot = _mock_dsl([
            _src_node("n1", [{"name": "dept", "type": "string"}, {"name": "month", "type": "string"}], 2),
            {"id": "n2", "type": "transform", "config": {"operation": "pivot", "group_by": ["dept"]}},
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ])
        st, body = http("/api/flows", "POST", {"name": "bad-pivot", "description": "", "dsl": bad_pivot}, admin_token)
        check("API pivot 缺字段保存 422（detail 含 pivot）", st == 422 and "pivot" in str(body.get("detail", "")), f"st={st} detail={str(body.get('detail', ''))[:60]}")

        bad_unpivot = _mock_dsl([
            _src_node("n1", [{"name": "id", "type": "number"}, {"name": "q1", "type": "number"}], 2),
            {"id": "n2", "type": "transform", "config": {"operation": "unpivot", "id_fields": ["id"]}},
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ])
        st, body = http("/api/flows", "POST", {"name": "bad-unpivot", "description": "", "dsl": bad_unpivot}, admin_token)
        check("API unpivot 缺字段保存 422（detail 含 unpivot）", st == 422 and "unpivot" in str(body.get("detail", "")), f"st={st} detail={str(body.get('detail', ''))[:60]}")

        # ---------- 5-6. UI：操作下拉 + pivot/unpivot 属性面板 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        ui_fid: int | None = None
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)

            # 造一个带 transform 节点的流程供 UI 编辑
            ui_dsl = _mock_dsl([
                _src_node(
                    "n1",
                    [
                        {"name": "dept", "type": "string"},
                        {"name": "month", "type": "string"},
                        {"name": "amount", "type": "number"},
                    ],
                    4,
                ),
                {"id": "n2", "type": "transform", "label": "数据转换", "config": {"operation": "filter", "rules": [{"expr": "amount > 0"}]}},
                {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
            ])
            st, body = http("/api/flows", "POST", {"name": "ui-pivot", "description": "", "dsl": ui_dsl}, admin_token)
            assert st == 201, body
            ui_fid = body["id"]
            if isinstance(ui_fid, int):
                created_ids.append(ui_fid)

            page.goto(BASE + f"/#/flows/{ui_fid}")
            page.wait_for_selector(".react-flow__node", timeout=15000)
            page.wait_for_timeout(1500)

            # 选中 transform 节点（事件总线反向联动，比模拟点击稳定）
            page.evaluate("window.dispatchEvent(new CustomEvent('datasail:select-node', { detail: { id: 'n2' } }))")
            page.wait_for_timeout(500)
            op_sel = page.locator("[data-testid='transform-op-select']")
            check("UI transform 属性面板操作下拉渲染", op_sel.count() == 1)

            # 打开下拉 → 断言 pivot/unpivot 选项存在
            op_sel.click()
            page.wait_for_timeout(300)
            panel_text = page.locator("body").inner_text()
            check("UI 操作下拉含「行转列 pivot」", "行转列 pivot" in panel_text)
            check("UI 操作下拉含「列转行 unpivot」", "列转行 unpivot" in panel_text)
            # 关闭下拉
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)

            # 切到 pivot → 面板字段渲染 + 缺字段错误提示
            op_sel.click()
            page.wait_for_timeout(250)
            page.get_by_text("行转列 pivot", exact=False).first.click()
            page.wait_for_timeout(400)
            check("UI pivot 面板分组字段渲染", page.locator("[data-testid='pivot-group-by']").count() == 1)
            check("UI pivot 面板聚合方式渲染", page.locator("[data-testid='pivot-agg']").count() == 1)
            check("UI pivot 缺字段错误提示", page.locator("[data-testid='pivot-error']").count() == 1)

            # 填上 pivot 配置 → 错误消失
            page.locator("[data-testid='pivot-group-by']").fill("dept")
            # 字段选择器无上游试运行 schema 时为手输 input（FieldPicker 回退）
            page.locator("input[placeholder*='month']").fill("month")
            page.locator("input[placeholder*='amount']").fill("amount")
            page.wait_for_timeout(200)
            check("UI pivot 填写后错误提示消失", page.locator("[data-testid='pivot-error']").count() == 0)

            # 切到 unpivot → 面板字段渲染 + 缺字段错误提示
            op_sel.click()
            page.wait_for_timeout(250)
            page.get_by_text("列转行 unpivot", exact=False).first.click()
            page.wait_for_timeout(400)
            check("UI unpivot 面板保留字段渲染", page.locator("[data-testid='unpivot-id-fields']").count() == 1)
            check("UI unpivot 面板键列名渲染", page.locator("[data-testid='unpivot-key-name']").count() == 1)
            check("UI unpivot 面板值列名渲染", page.locator("[data-testid='unpivot-value-name']").count() == 1)
            check("UI unpivot 缺字段错误提示", page.locator("[data-testid='unpivot-error']").count() == 1)

            # 填上 unpivot 配置 → 错误消失
            page.locator("[data-testid='unpivot-id-fields']").fill("id")
            page.locator("[data-testid='unpivot-key-name']").fill("指标")
            page.locator("[data-testid='unpivot-value-name']").fill("数值")
            page.wait_for_timeout(200)
            # 无上游 schema 时「要展开的字段」是手输框，placeholder 含「回车添加」
            add = page.locator("input[placeholder*='回车添加']")
            if add.count() == 1:
                add.fill("q1")
                page.keyboard.press("Enter")
            check("UI unpivot 填写后错误提示消失", page.locator("[data-testid='unpivot-error']").count() == 0)

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # 清理流程
        for fid in created_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
        print(f"  INFO 已删除临时流程 {created_ids}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        time.sleep(1)
        for pth in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass
        ports_free = _ports_free()
        leftovers = [p for p in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg) if p.exists()]
        print(f"  清理复核：端口 {'空闲' if ports_free else '仍被占用!'} 临时文件残留 {[p.name for p in leftovers] or '无'}")
        if not ports_free or leftovers:
            print("  残留告警：清理不彻底，请人工检查")


if __name__ == "__main__":
    sys.exit(main())
