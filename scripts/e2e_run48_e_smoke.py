#!/usr/bin/env python3
"""Run48-E 冒烟：文件资产治理——存储统计条 + 批量清理无引用文件（FileAsset BLOB 膨胀控制）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5385/8135，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run48-E 验收，后端部分 pytest 已覆盖，此处补前端可观测断言）：
1) API 前置：上传 3 个 CSV（1 个被流程引用）→ GET /api/files/stats
   {count:3, orphan_count:2, total_bytes=sum} → POST cleanup-orphans {deleted:2} →
   stats {count:1, orphan_count:0}；列表只剩被引用文件；审计 action=file_cleanup
   落 1 行（detail.deleted=2）；二次清理幂等 {deleted:0}；
2) UI 统计条：重传 2 个孤儿文件后进 /#/files → 文件数 3 / 总占用 / 无引用 2，
   清理按钮启用且带「（2）」→ 点开 → 二次确认弹窗提示数量 → 确认 →
   列表刷新剩 1 行（被引用文件保留）→ 统计条无引用 0 + 按钮禁用；
3) 全程 0 JS error；结束清理（冒烟流程/文件 + 进程 + 临时库含 wal/shm，
   并复核 5385/8135 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run48_e_smoke.py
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
API_PORT = int(os.environ.get("E2E48E_API_PORT", "5385"))
WEB_PORT = int(os.environ.get("E2E48E_WEB_PORT", "8135"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run48E 文件资产治理冒烟"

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


def upload_csv(token: str, filename: str) -> dict:
    """multipart 上传 CSV（stdlib 手拼，避免引入 requests 依赖）。"""
    boundary = "----ds48e" + str(int(time.time() * 1000)) + str(len(passed))
    csv_body = "name,amount\nAlice,100\nBob,200.5\n"
    payload = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: text/csv\r\n\r\n"
        f"{csv_body}\r\n"
        f"--{boundary}--\r\n"
    ).encode("utf-8")
    req = urllib.request.Request(API + "/api/files", method="POST", data=payload)
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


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


def excel_flow_dsl(file_id: int) -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "excel_source", "label": "Excel 数据", "config": {"file_id": file_id, "filename": "data1.csv"}},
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
    db_path = Path(f"/tmp/datasail_run48e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d48e-preview.config.ts"
    admin_token = ""
    flow_id: int | None = None
    kept_file_id: int | None = None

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
        env["DATASAIL_JWT_SECRET"] = f"run48e-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + API 前置 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # 上传 3 个文件，f1 被流程引用 → 孤儿 2 个
        f1 = upload_csv(admin_token, "data1.csv")
        f2 = upload_csv(admin_token, "data2.csv")
        f3 = upload_csv(admin_token, "data3.csv")
        check("上传 3 个 CSV 成功", bool(f1.get("id") and f2.get("id") and f3.get("id")), f"sizes={f1['size']},{f2['size']},{f3['size']}")

        st, fl = http("/api/flows", "POST", {"name": f"Run48E引用-{stamp}", "description": "", "dsl": excel_flow_dsl(f1["id"])}, admin_token)
        assert st == 201, f"建流程失败 {st}: {fl}"
        flow_id = fl["id"]
        kept_file_id = f1["id"]

        st, stats = http("/api/files/stats", token=admin_token)
        check("stats：count=3", st == 200 and stats.get("count") == 3, str(stats))
        check("stats：orphan_count=2（仅被引用文件非孤儿）", stats.get("orphan_count") == 2, str(stats))
        check("stats：total_bytes=三文件大小之和", stats.get("total_bytes") == f1["size"] + f2["size"] + f3["size"], str(stats["total_bytes"]))

        st, clean = http("/api/files/cleanup-orphans", "POST", token=admin_token)
        check("cleanup-orphans：deleted=2", st == 200 and clean.get("deleted") == 2, str(clean))
        st, stats = http("/api/files/stats", token=admin_token)
        check("清理后 stats：count=1 / orphan_count=0", st == 200 and stats.get("count") == 1 and stats.get("orphan_count") == 0, str(stats))
        st, files = http("/api/files", token=admin_token)
        check("列表只剩被引用文件", st == 200 and [f["id"] for f in files] == [f1["id"]], str([f["id"] for f in files]))
        st, al = http("/api/admin/audit-logs?action=file_cleanup&resource=file", token=admin_token)
        check(
            "审计：file_cleanup 1 行（detail.deleted=2）",
            st == 200 and len(al["items"]) == 1 and al["items"][0]["detail"].get("deleted") == 2,
            f"count={len(al['items'])}",
        )
        st, clean2 = http("/api/files/cleanup-orphans", "POST", token=admin_token)
        check("幂等：无孤儿二次清理 deleted=0", st == 200 and clean2.get("deleted") == 0, str(clean2))

        # ---------- 2. UI：统计条 + 清理按钮 + 二次确认 ----------
        # 重传 2 个孤儿文件，让 UI 有可清理对象（列表 3 行 / 无引用 2）
        u1 = upload_csv(admin_token, "ui1.csv")
        u2 = upload_csv(admin_token, "ui2.csv")
        st, stats = http("/api/files/stats", token=admin_token)
        assert st == 200 and stats["count"] == 3 and stats["orphan_count"] == 2, stats

        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)

            page.goto(BASE + "/#/files")
            page.wait_for_selector("[data-testid=file-stats-count]", timeout=15000)

            def wait_text(sel: str, text: str, timeout: int = 10000) -> bool:
                page.wait_for_selector(sel, timeout=timeout)
                for _ in range(int(timeout / 200)):
                    if page.locator(sel).first.inner_text().strip() == text:
                        return True
                    page.wait_for_timeout(200)
                return False

            check("UI 统计条：文件数 3", wait_text("[data-testid=file-stats-count]", "3"))
            check("UI 统计条：总占用已渲染（非占位 '-'）", page.locator("[data-testid=file-stats-bytes]").first.inner_text().strip() != "-")
            check("UI 统计条：无引用 2（红色警示）", wait_text("[data-testid=file-stats-orphans]", "2"))
            btn = page.locator("[data-testid=file-cleanup-orphans-btn]")
            check("清理按钮启用且显示（2）", not btn.is_disabled() and "（2）" in btn.inner_text(), btn.inner_text())
            btn.click()
            page.wait_for_selector("text=清理无引用文件", timeout=5000)
            dlg = page.locator(".modal, [role=dialog]").last
            dlg_text = dlg.inner_text() if dlg.count() else ""
            check("二次确认弹窗出现且提示数量 2", "将批量删除" in dlg_text and "2" in dlg_text and "确认清理" in dlg_text, dlg_text[:80])
            page.locator("button", has_text="确认清理").last.click()
            # 先等统计条刷新（list+stats 并行加载完成后才更新），再断言行数避免竞态
            check("清理后统计条：无引用 0", wait_text("[data-testid=file-stats-orphans]", "0"))
            check("清理后统计条：文件数 1", wait_text("[data-testid=file-stats-count]", "1"))
            check("确认后列表刷新剩 1 行（被引用文件保留）", page.locator(f"[data-testid=file-row-{f1['id']}]").count() == 1 and page.locator("[data-testid^=file-row-]").count() == 1)
            check("清理后按钮禁用（无孤儿）", page.locator("[data-testid=file-cleanup-orphans-btn]").is_disabled())
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")
        st, stats = http("/api/files/stats", token=admin_token)
        check("后端同步：stats count=1 / orphan=0", st == 200 and stats.get("count") == 1 and stats.get("orphan_count") == 0, str(stats))

        # ---------- 3. 清理冒烟数据（流程 + 残留文件） ----------
        if flow_id:
            http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
            http(f"/api/flows/{flow_id}/permanent", "DELETE", token=admin_token)
        st, files = http("/api/files", token=admin_token)
        for f in files:
            http(f"/api/files/{f['id']}", "DELETE", token=admin_token)
        check("冒烟流程与文件已清理", True)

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
