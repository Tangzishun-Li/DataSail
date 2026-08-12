#!/usr/bin/env python3
"""Run49-A 冒烟：文件资产页搜索与排序（文件多了找不到——keyword + sort 落地）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5381/8131，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run49-A 验收，后端部分 pytest 已覆盖，此处补前端可观测断言）：
1) API 前置：上传 4 个 CSV（含通配符文件名 100%.csv）+ 1 个被流程引用的文件 →
   keyword 命中/未命中/% 字面转义；sort=filename/size 升降序顺序正确；
2) UI：搜索框 + 排序条渲染 → 输入 beta 防抖后列表仅 1 行 → 清空按钮恢复 4 行 →
   Esc 即时复原 → 排序三态（文件名 升/降、大小 升）首行断言 → 无结果空态出现 →
   空态「清空搜索」恢复；搜索+排序叠加生效；引用徽标不受影响；
3) 全程 0 JS error；结束清理（冒烟流程/文件 + 进程 + 临时库含 wal/shm，
   并复核 5381/8131 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run49_a_smoke.py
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
API_PORT = int(os.environ.get("E2E49A_API_PORT", "5381"))
WEB_PORT = int(os.environ.get("E2E49A_WEB_PORT", "8131"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run49A 文件搜索排序冒烟"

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


def upload_csv(token: str, filename: str, content: str | None = None) -> dict:
    """multipart 上传 CSV（stdlib 手拼，避免引入 requests 依赖）。"""
    boundary = "----ds49a" + str(int(time.time() * 1000)) + str(len(passed))
    csv_body = content if content is not None else "name,amount\nAlice,100\nBob,200.5\n"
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


def excel_flow_dsl(file_id: int) -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "excel_source", "label": "Excel 数据", "config": {"file_id": file_id, "filename": "alpha.csv"}},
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
    db_path = Path(f"/tmp/datasail_run49a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d49a-preview.config.ts"
    admin_token = ""
    flow_id: int | None = None
    uploaded_ids: list[int] = []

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
        env["DATASAIL_JWT_SECRET"] = f"run49a-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + API 前置：上传 4 个文件 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # 4 个文件名 + 大小各不同（alpha 最小 22B，gamma 最大 42B；100%.csv 测通配符字面）
        contents = {
            "alpha.csv": "name,amount\nAlice,100\n",
            "beta.csv": "name,amount\nAlice,100\nBob,200.5\n",
            "gamma.csv": "name,amount\nAlice,100\nBob,200.5\nCarol,300\n",
            "100%.csv": "name,amount\nAlice,100\n",
        }
        ids: dict[str, int] = {}
        for name, c in contents.items():
            f = upload_csv(admin_token, name, c)
            ids[name] = f["id"]
            uploaded_ids.append(f["id"])
        check("上传 4 个 CSV 成功", len(ids) == 4 and len(set(ids.values())) == 4, f"ids={sorted(ids.values())}")

        # 引用 1 个文件（alpha）→ 列表徽标在搜索/排序下不受影响
        st, fl = http("/api/flows", "POST", {"name": f"Run49A引用-{stamp}", "description": "", "dsl": excel_flow_dsl(ids["alpha.csv"])}, admin_token)
        assert st == 201, f"建流程失败 {st}: {fl}"
        flow_id = fl["id"]

        # ---------- 2. API：keyword 命中 / 未命中 / % 转义 ----------
        st, rows = http("/api/files?keyword=alpha", token=admin_token)
        check("keyword=alpha 命中 1 个", st == 200 and [r["filename"] for r in rows] == ["alpha.csv"], str([r["filename"] for r in rows]))
        from urllib.parse import quote as _q

        st, rows = http(f"/api/files?keyword={_q('不存在')}", token=admin_token)
        check("keyword=不存在 空结果", st == 200 and rows == [], str(rows))
        st, rows = http("/api/files?keyword=100%25", token=admin_token)
        check("keyword=100% 转义字面（仅命中 100%.csv）", st == 200 and [r["filename"] for r in rows] == ["100%.csv"], str([r["filename"] for r in rows]))
        st, rows = http(f"/api/files?keyword={_q('销售')}", token=admin_token)
        check("keyword=销售 空结果（隔离库无中文文件）", st == 200 and rows == [], str(rows))

        # ---------- 3. API：sort 三键顺序（filename 升/降 + size 升/降 + created_at 倒序默认） ----------
        st, rows = http("/api/files?sort=filename&order=asc", token=admin_token)
        names_asc = [r["filename"] for r in rows]
        check("sort=filename asc：alpha/beta/gamma/100% 字典序", names_asc == ["100%.csv", "alpha.csv", "beta.csv", "gamma.csv"], str(names_asc))
        st, rows = http("/api/files?sort=filename&order=desc", token=admin_token)
        check("sort=filename desc 为升序逆序", [r["filename"] for r in rows] == list(reversed(names_asc)), str([r["filename"] for r in rows]))
        st, rows = http("/api/files?sort=size&order=asc", token=admin_token)
        sizes = [r["size"] for r in rows]
        check("sort=size asc：大小递增", sizes == sorted(sizes), str(sizes))
        st, rows = http("/api/files?sort=size&order=desc", token=admin_token)
        check("sort=size desc：大小递减", [r["size"] for r in rows] == sorted(sizes, reverse=True), str([r["size"] for r in rows]))
        st, rows = http("/api/files", token=admin_token)
        check("无参默认 created_at 倒序（100%.csv 最新在前）", st == 200 and rows[0]["filename"] == "100%.csv", str([r["filename"] for r in rows]))
        # refs 接口确认引用存在（徽标数据源）
        st, refs = http(f"/api/files/{ids['alpha.csv']}/refs", token=admin_token)
        check("alpha 被 1 个流程引用", st == 200 and refs.get("total") == 1, str(refs))

        # ---------- 4. UI：搜索防抖 / 清空 / Esc / 排序三态 / 空态 ----------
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
            check("UI：统计条文件数 4", page.locator("[data-testid=file-stats-count]").first.inner_text().strip() == "4")
            page.wait_for_selector("[data-testid=files-search-input]", timeout=10000)
            check("UI：搜索框 + 排序条渲染", page.locator("[data-testid=files-search-input]").count() == 1 and page.locator("[data-testid=files-sort-bar]").count() == 1)

            def wait_rows(n: int, timeout: int = 10000) -> bool:
                """轮询等待列表行数（服务端搜索/排序加载完成后才稳定）。"""
                for _ in range(int(timeout / 200)):
                    if page.locator("[data-testid^=file-row-]").count() == n:
                        return True
                    page.wait_for_timeout(200)
                return False

            def first_filename() -> str:
                return page.locator("[data-testid^=file-row-]").first.locator("td").first.inner_text().split("\n")[0]

            def wait_first(name: str, timeout: int = 10000) -> bool:
                """轮询等待首行文件名（排序点击后服务端重载完成才稳定）。"""
                for _ in range(int(timeout / 200)):
                    try:
                        if page.locator("[data-testid^=file-row-]").count() > 0 and first_filename() == name:
                            return True
                    except Exception:
                        pass
                    page.wait_for_timeout(200)
                return False

            # 搜索：输入 beta → 300ms 防抖后仅 1 行
            page.locator("[data-testid=files-search-input]").fill("beta")
            check("搜索 beta：防抖后列表仅 1 行", wait_rows(1), page.locator("[data-testid^=file-row-]").count())
            check("搜索 beta：命中行是 beta.csv", first_filename() == "beta.csv", first_filename())
            # 搜索 + 排序叠加：搜索态点「大小 升序」仍只 1 行
            page.locator("[data-testid=files-sort-size]").click()
            check("搜索+排序叠加：beta 下 size asc 仍 1 行", wait_rows(1), "")
            # 清空按钮 → 恢复 4 行（排序保持 size asc：alpha 最小在首）
            page.locator("[data-testid=files-search-clear]").click()
            check("清空搜索：恢复 4 行", wait_rows(4), "")
            check("清空后排序仍生效：size asc 首行 alpha.csv", wait_first("alpha.csv"), first_filename())

            # 排序三态：文件名 升 → 降 → 取消（回默认 created_at desc：100%.csv 最新在首）
            page.locator("[data-testid=files-sort-filename]").click()
            check("排序：filename asc 首行 100%.csv", wait_first("100%.csv"), first_filename())
            page.locator("[data-testid=files-sort-filename]").click()
            check("排序：filename desc 首行 gamma.csv", wait_first("gamma.csv"), first_filename())
            page.locator("[data-testid=files-sort-filename]").click()
            check("排序：取消后回默认序（100%.csv 在首）", wait_first("100%.csv"), first_filename())

            # Esc 即时复原：输入 gamma → Esc → 立即恢复 4 行且输入框为空
            page.locator("[data-testid=files-search-input]").fill("gamma")
            page.locator("[data-testid=files-search-input]").press("Escape")
            check("Esc 复原：恢复 4 行", wait_rows(4), "")
            check("Esc 复原：输入框已清空", page.locator("[data-testid=files-search-input]").input_value() == "", page.locator("[data-testid=files-search-input]").input_value())

            # 无结果空态：搜索 zzz → file-search-empty 出现 → 点「清空搜索」恢复
            page.locator("[data-testid=files-search-input]").fill("zzz")
            page.wait_for_selector("[data-testid=file-search-empty]", timeout=10000)
            empty_title = page.locator("[data-testid=file-search-empty]").inner_text()
            check("无结果空态：提示没有找到匹配的文件", "没有找到匹配的文件" in empty_title, empty_title[:60])
            page.locator("[data-testid=file-search-empty] button", has_text="清空搜索").click()
            check("空态清空搜索：恢复 4 行", wait_rows(4), "")

            # 引用徽标在搜索下仍正确（beta 未引用 / alpha 被引用）
            page.locator("[data-testid=files-search-input]").fill("alpha")
            wait_rows(1)
            badge = page.locator("[data-testid=file-ref-badge]").first
            check("搜索命中行引用徽标=被 1 个流程引用", badge.get_attribute("data-refs") == "1", badge.get_attribute("data-refs"))
            page.locator("[data-testid=files-search-clear]").click()
            wait_rows(4)
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 5. 清理冒烟数据（流程 + 文件） ----------
        if flow_id:
            http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
            http(f"/api/flows/{flow_id}/permanent", "DELETE", token=admin_token)
        st, files = http("/api/files", token=admin_token)
        for f in files:
            http(f"/api/files/{f['id']}", "DELETE", token=admin_token)
        st, files = http("/api/files", token=admin_token)
        check("冒烟流程与文件已清理", st == 200 and files == [], f"剩 {len(files)} 个")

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
