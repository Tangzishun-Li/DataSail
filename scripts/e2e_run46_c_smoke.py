#!/usr/bin/env python3
"""Run46-C 冒烟：调度配置导出/导入——跨实例迁移与备份。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5372/8122，仅动这两个端口），结束清理进程、临时库与预览配置。

覆盖（Run46-C 验收）：
1) API 前置：建流程 + 发布 + 2 调度（含备注/时区/停用混合）→ GET export
   断言形状（schema_version=1 / Content-Disposition / 业务字段全量 /
   timezone 字段名 / 无实例态字段）；未登录 401；
2) UI 导出：SchedulesPage 工具栏「导出」→ Playwright download 捕获，
   断言文件名 schedules_export.json 与 JSON 形状（2 条）；
3) UI 删除一调度 → 列表剩 1；
4) UI 导入：修改导出文件（S1 cron 改 */30 + 追加新调度 + 追加缺流程条目）→
   选择文件 → 报告弹窗「成功 2 / 跳过 1 / 失败 1」+ 明细原因（同名同流程
   已存在 / 流程不存在或无权访问）→ 关闭 → 列表恢复 3 条且 S1 cron 已更新；
5) API 审计 action=schedule_import 落库（imported=2/skipped=1/failed=1）；
6) 全程 0 JS 错误；结束清理（删除冒烟流程 + 进程 + 临时库含 wal/shm）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run46_c_smoke.py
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
API_PORT = int(os.environ.get("E2E46C_API_PORT", "5372"))
WEB_PORT = int(os.environ.get("E2E46C_WEB_PORT", "8122"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run46C 调度导出导入冒烟"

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
    db_path = Path(f"/tmp/datasail_run46c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d46c-preview.config.ts"
    export_path = Path(f"/tmp/run46c_export_{stamp}.json")
    import_path = Path(f"/tmp/run46c_import_{stamp}.json")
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
        env["DATASAIL_JWT_SECRET"] = f"run46c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 建流程 + 发布 + 2 调度 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        st, fl = http("/api/flows", "POST", {"name": f"Run46C-调度流程-{stamp}", "description": "", "dsl": BLANK_DSL}, admin_token)
        assert st == 201, f"建流程失败 {st}: {fl}"
        flow_id = fl["id"]
        st, _ = http(f"/api/flows/{flow_id}/publish", "POST", {"note": "v1"}, admin_token)
        check("API 建流程 + 发布", st == 200 and flow_id > 0, f"flow={flow_id}")
        st, s1 = http("/api/schedules", "POST", {
            "name": "每日同步", "flow_id": flow_id, "version": "v1", "cron": "0 9 * * *",
            "tz": "Asia/Shanghai", "params": {"city": "北京"}, "enabled": True, "description": "每日订单汇总",
        }, admin_token)
        st, s2 = http("/api/schedules", "POST", {
            "name": "夜间备份", "flow_id": flow_id, "version": "v1", "cron": "0 2 * * *",
            "tz": "UTC", "params": {}, "enabled": False, "description": "",
        }, admin_token)
        check("API 建 2 调度（备注/时区/停用混合）→ 201", st == 201 and s1.get("id") and s2.get("id"))

        # API 前置：导出形状 / 未登录 401
        st, raw = http("/api/schedules/export", token=admin_token)
        expo = raw if isinstance(raw, dict) else {}
        st2, _ = http("/api/schedules/export")
        shape_ok = (
            st == 200
            and expo.get("schema_version") == 1
            and len(expo.get("schedules", [])) == 2
            and set(expo["schedules"][0].keys()) == {"name", "flow_id", "cron", "timezone", "enabled", "params", "description"}
            and not any(k in expo["schedules"][0] for k in ("id", "version", "owner_id", "next_run_at"))
            and next(s["name"] for s in expo["schedules"] if s["name"] == "每日同步") == "每日同步"
            and next(s for s in expo["schedules"] if s["name"] == "每日同步")["description"] == "每日订单汇总"
            and next(s for s in expo["schedules"] if s["name"] == "夜间备份")["timezone"] == "UTC"
        )
        check("API 导出形状（schema_version=1 + 业务字段全量 + timezone 名）", shape_ok, str(expo)[:160])
        check("API 未登录导出 → 401", st2 == 401, str(st2))
        st, _ = http("/api/schedules/import", "POST", {"schedules": []})
        check("API 未登录导入 → 401", st == 401, str(st))

        # ---------- 2. UI：登录 → 定时任务页 → 导出下载 ----------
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
            page.goto(BASE + "/#/schedules")
            page.wait_for_selector("[data-testid=btn-schedules-export]", timeout=15000)
            page.wait_for_selector("text=每日同步", timeout=10000)
            check("UI 定时任务页工具栏「导出/导入」出现 + 列表 2 条",
                  page.locator("[data-testid=btn-schedules-export]").count() == 1
                  and page.locator("[data-testid=btn-schedules-import]").count() == 1
                  and page.locator("tr", has_text="每日同步").count() == 1
                  and page.locator("tr", has_text="夜间备份").count() == 1)

            # 导出：Playwright download 捕获 + 断言文件名与形状
            with page.expect_download(timeout=15000) as dl_info:
                page.locator("[data-testid=btn-schedules-export]").click()
            dl = dl_info.value
            dl.save_as(str(export_path))
            check("UI 导出文件名 schedules_export.json",
                  dl.suggested_filename == "schedules_export.json", dl.suggested_filename)
            downloaded_json = json.loads(export_path.read_text(encoding="utf-8"))
            check("UI 导出 JSON 形状（2 条业务字段）",
                  downloaded_json.get("schema_version") == 1
                  and len(downloaded_json.get("schedules", [])) == 2
                  and all(set(s.keys()) == {"name", "flow_id", "cron", "timezone", "enabled", "params", "description"} for s in downloaded_json["schedules"]),
                  str(list(downloaded_json.keys())))

            # 删除一调度（行内删除）→ 列表剩 1
            row_a = page.locator("tr", has_text="每日同步")
            row_a.locator("button", has_text="删除").click()
            page.wait_for_selector("text=删除定时任务", timeout=5000)
            page.locator("button", has_text="删除").last.click()
            page.wait_for_timeout(800)
            check("UI 删除「每日同步」→ 列表剩 1 条",
                  page.locator("tbody tr").count() == 1 and page.locator("tr", has_text="夜间备份").count() == 1,
                  f"rows={page.locator('tbody tr').count()}")
            st, rows = http("/api/schedules", token=admin_token)
            check("API 侧确认库里只剩 1 条", st == 200 and len(rows) == 1 and rows[0]["name"] == "夜间备份")

            # 修改导出文件：S1 cron 改 */30（重新导入 → imported）+ 追加新调度（imported）
            # + 追加缺流程条目（failed）；S2 同名同流程已存在 → skipped
            mod = json.loads(json.dumps(downloaded_json))
            for s in mod["schedules"]:
                if s["name"] == "每日同步":
                    s["cron"] = "*/30 * * * *"
            mod["schedules"].append({"name": "周末汇总", "flow_id": flow_id, "cron": "0 10 * * 6",
                                     "timezone": "Asia/Shanghai", "enabled": True, "params": {}, "description": ""})
            mod["schedules"].append({"name": "缺流程任务", "flow_id": 99999, "cron": "0 9 * * *",
                                     "timezone": "Asia/Shanghai", "enabled": True, "params": {}, "description": ""})
            import_path.write_text(json.dumps(mod, ensure_ascii=False, indent=2), encoding="utf-8")

            # 导入：文件选择 → 报告弹窗（成功 2 / 跳过 1 / 失败 1 + 明细原因）→ 关闭 → 列表刷新
            page.locator("[data-testid=schedules-import-input]").set_input_files(str(import_path))
            page.wait_for_selector("[data-testid=import-report-imported]", timeout=10000)
            report_ok = (
                page.locator("[data-testid=import-report-imported]").inner_text().strip() == "成功 2"
                and page.locator("[data-testid=import-report-skipped]").inner_text().strip() == "跳过 1"
                and page.locator("[data-testid=import-report-failed]").inner_text().strip() == "失败 1"
            )
            check("UI 导入报告弹窗「成功 2 / 跳过 1 / 失败 1」", report_ok)
            page.wait_for_selector("text=同名同流程已存在", timeout=5000)
            page.wait_for_selector("text=流程不存在或无权访问", timeout=5000)
            check("UI 报告明细原因（同名跳过 / 缺流程失败）", True)
            page.locator("[data-testid=import-report-close]").click()
            page.wait_for_timeout(600)
            page.locator("tr", has_text="每日同步").wait_for(timeout=8000)
            page.wait_for_timeout(500)
            check("UI 导入后列表恢复 3 条（每日同步 回来了 + 周末汇总）",
                  page.locator("tbody tr").count() == 3
                  and page.locator("tr", has_text="周末汇总").count() == 1)

            st, rows = http("/api/schedules", token=admin_token)
            by_name = {r["name"]: r for r in rows}
            check("API 导入语义（每日同步 cron=*/30 恢复 + 周末汇总新入库 + 夜间备份原样）",
                  st == 200 and len(by_name) == 3
                  and by_name["每日同步"]["cron"] == "*/30 * * * *"
                  and by_name["每日同步"]["description"] == "每日订单汇总"
                  and by_name["周末汇总"]["cron"] == "0 10 * * 6"
                  and by_name["夜间备份"]["enabled"] is False,
                  str({k: v["cron"] for k, v in by_name.items()}))
            st, audit = http("/api/admin/audit-logs?action=schedule_import&resource=schedule", token=admin_token)
            check("API 导入审计落库（action=schedule_import，imported=2/skipped=1/failed=1）",
                  st == 200 and audit.get("items") and audit["items"][0]["detail"].get("imported") == 2
                  and audit["items"][0]["detail"].get("skipped") == 1
                  and audit["items"][0]["detail"].get("failed") == 1,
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
        for pth in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg, export_path, import_path):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
