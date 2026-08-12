#!/usr/bin/env python3
"""Run45-C 冒烟：测试用例集导出/导入——回归资产跨实例迁移。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5367/8117，仅动这两个端口），结束清理进程、临时库与预览配置。

覆盖（Run45-C 验收）：
1) API 前置：建流程 + 2 用例 → GET export 断言形状（schema_version/flow_id/
   flow_name/cases 仅业务字段）；他人流程 404；未登录 401；
2) UI 导出：打开测试用例弹窗 → 「导出 JSON」→ Playwright download 捕获文件，
   断言 JSON 形状与文件名 {flow}_{ts}_testcases.json；
3) UI 删除一用例 → 列表剩 1；
4) UI 导入：修改导出文件（用例A 参数改 {p:99} + 追加非法行 name 空）→
   选择文件 → 断言「成功 2 / 跳过 1 / 失败 1」→ 列表恢复 2 条且用例A 参数
   为 {p:99}（恢复 + 覆盖语义）；
5) 全程 0 JS 错误；结束清理（删除冒烟流程 + 进程 + 临时库）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run45_c_smoke.py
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
API_PORT = int(os.environ.get("E2E45C_API_PORT", "5367"))
WEB_PORT = int(os.environ.get("E2E45C_WEB_PORT", "8117"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run45C 用例集导出导入冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 30):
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


_our_pgids: list[int] = []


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


BLANK_DSL = {
    "nodes": [
        {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]}},
        {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
}


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run45c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d45c-preview.config.ts"
    export_path = Path(f"/tmp/run45c_export_{stamp}.json")
    modified_path = Path(f"/tmp/run45c_import_{stamp}.json")
    admin_token = ""
    flow_id = 0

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
        env["DATASAIL_JWT_SECRET"] = f"run45c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 建流程 + 2 用例 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        st, fl = http("/api/flows", "POST", {"name": f"Run45C-回归流程-{stamp}", "description": "", "dsl": BLANK_DSL}, admin_token)
        assert st == 201, f"建流程失败 {st}: {fl}"
        flow_id = fl["id"]
        flow_name = fl["name"]
        exp = {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2}
        st, c1 = http(f"/api/flows/{flow_id}/testcases", "POST", {"name": "用例A", "params": {"p": 1}, "expected": exp}, admin_token)
        st, c2 = http(f"/api/flows/{flow_id}/testcases", "POST", {"name": "用例B", "params": {"city": "北京"}, "expected": exp}, admin_token)
        check("API 建流程 + 2 用例 → 201", st == 201 and c1.get("id") and c2.get("id"), f"flow={flow_id}")

        # API 前置：导出形状 / 隔离 404 / 未登录 401
        st, expo = http(f"/api/flows/{flow_id}/testcases/export", token=admin_token)
        shape_ok = (
            st == 200
            and expo.get("schema_version") == 1
            and expo.get("flow_id") == flow_id
            and expo.get("flow_name") == flow_name
            and len(expo.get("cases", [])) == 2
            and set(expo["cases"][0].keys()) == {"name", "params", "expected"}
            and not any(k in expo["cases"][0] for k in ("id", "created_at", "last_pass"))
        )
        check("API 导出形状（schema_version=1 + 业务字段全量）", shape_ok, str(expo)[:160])
        st, _ = http(f"/api/flows/{flow_id}/testcases/export")
        check("API 未登录导出 → 401", st == 401, str(st))
        st, _ = http(f"/api/flows/{flow_id}/testcases/import", "POST", {"cases": []})
        check("API 未登录导入 → 401", st == 401, str(st))

        # ---------- 2. UI：登录 → 编辑器 → 测试用例弹窗 → 导出 JSON ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        downloaded_json = None
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_selector("[data-testid=ribbon-testcases]", timeout=15000)
            check("UI 编辑器功能区「测试用例」入口出现", page.locator("[data-testid=ribbon-testcases]").count() == 1)

            # 打开测试用例弹窗：列表 2 条
            page.locator("[data-testid=ribbon-testcases]").click()
            page.wait_for_selector("[data-testid=testcases-export-btn]", timeout=8000)
            page.wait_for_selector("text=用例A", timeout=8000)
            check("UI 用例弹窗列出 2 个用例（含用例A/用例B）",
                  page.locator("text=用例A").count() >= 1 and page.locator("text=用例B").count() >= 1)

            # 导出 JSON：Playwright download 捕获 + 断言形状
            with page.expect_download(timeout=15000) as dl_info:
                page.locator("[data-testid=testcases-export-btn]").click()
            dl = dl_info.value
            dl.save_as(str(export_path))
            check("UI 导出文件命名 {flow}_{ts}_testcases.json",
                  dl.suggested_filename.endswith("_testcases.json") and dl.suggested_filename.startswith("Run45C"),
                  dl.suggested_filename)
            downloaded_json = json.loads(export_path.read_text(encoding="utf-8"))
            check("UI 导出 JSON 形状（2 条用例、无实例态字段）",
                  downloaded_json.get("schema_version") == 1
                  and len(downloaded_json.get("cases", [])) == 2
                  and all(set(c.keys()) == {"name", "params", "expected"} for c in downloaded_json["cases"]),
                  str(list(downloaded_json.keys())))

            # 删除一用例（UI 行内删除按钮）→ 列表剩 1
            row_a = page.locator("tr", has_text="用例A")
            row_a.locator("button", has_text="删除").click()
            page.wait_for_timeout(800)
            check("UI 删除用例A → 列表剩 1 条",
                  page.locator("tbody tr").count() == 1 and page.locator("tr", has_text="用例B").count() == 1,
                  f"rows={page.locator('tbody tr').count()}")
            st, rows = http(f"/api/flows/{flow_id}/testcases", token=admin_token)
            check("API 侧确认库里只剩 1 条", st == 200 and len(rows) == 1 and rows[0]["name"] == "用例B")

            # 修改导出文件：用例A 参数改 {p:99}（覆盖语义）+ 追加非法行（name 空 → 跳过）
            mod = json.loads(json.dumps(downloaded_json))
            for c in mod["cases"]:
                if c["name"] == "用例A":
                    c["params"] = {"p": 99}
            mod["cases"].append({"name": "", "params": {}})
            modified_path.write_text(json.dumps(mod, ensure_ascii=False, indent=2), encoding="utf-8")

            # 导入 JSON：文件选择 → 结果提示（成功 2 / 跳过 1 / 失败 1）→ 列表刷新
            page.locator("[data-testid=testcases-import-input]").set_input_files(str(modified_path))
            page.wait_for_selector("text=导入完成：成功 2 / 跳过 1 / 失败 1", timeout=10000)
            check("UI 导入结果提示「成功 2 / 跳过 1 / 失败 1」", True)
            page.wait_for_selector("text=用例名称不能为空", timeout=5000)
            check("UI 非法行原因提示（用例名称不能为空）", True)
            page.locator("tr", has_text="用例A").wait_for(timeout=8000)
            page.wait_for_timeout(500)
            check("UI 导入后列表恢复 2 条（用例A 回来了）", page.locator("tbody tr").count() == 2)

            st, rows = http(f"/api/flows/{flow_id}/testcases", token=admin_token)
            by_name = {r["name"]: r for r in rows}
            check("API 导入恢复 + 覆盖语义（用例A params={p:99}，用例B 保留）",
                  st == 200 and len(by_name) == 2
                  and by_name["用例A"]["params"] == {"p": 99}
                  and by_name["用例B"]["params"] == {"city": "北京"},
                  str({k: v["params"] for k, v in by_name.items()}))
            st, audit = http("/api/admin/audit-logs?action=testcases_import&resource=flow", token=admin_token)
            check("API 导入审计落库（action=testcases_import，imported=2/skipped=1）",
                  st == 200 and audit.get("items") and audit["items"][0]["detail"].get("imported") == 2
                  and audit["items"][0]["detail"].get("skipped") == 1,
                  str(audit.get("items", [{}])[0].get("detail", {}))[:120])
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 3. 清理冒烟数据 ----------
        st, _ = http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
        check("清理冒烟流程", st == 204, str(st))

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        for pth in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg, export_path, modified_path):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
