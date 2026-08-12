#!/usr/bin/env python3
"""Run51-D 冒烟：文件资产多选批量删除——勾选多选 + 引用跳过 + 审计。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5384/8134，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run51-D 验收）：
1) API：上传 3 个文件（A 被流程引用，B/C 孤儿）→ batch-delete [A,B] →
   被引用的 A 跳过（details 带 filename+reason=referenced），B 删除 →
   列表只剩 A/C 且 A ref_count=1 → 空数组 422 → batch-delete [A,C] force=true
   全部删除（force 同单删语义）→ 列表空 + stats 归零 → 不存在 id
   skipped(not_found) → 审计 file_delete 三行（batch=True 带 deleted/skipped 计数）；
2) UI：文件列表行 checkbox 勾选 → 顶部「批量删除（N）」计数 → 表头全选
   indeterminate（部分勾选显示横杠）→ 全选/取消全选 → 二次确认弹窗
   （「将删除 1 个未被引用的文件」+「另有 1 个被流程引用的文件将被跳过」）
   → 确认后 toast 提示 skipped 明细 → 列表刷新（孤儿行消失、被引用行保留）
   → 统计条文件数同步；
3) 全程 0 JS error；结束清理（冒烟流程 + 进程 + 临时库含 wal/shm，并复核
   5384/8134 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run51_d_smoke.py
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
API_PORT = int(os.environ.get("E2E51D_API_PORT", "5384"))
WEB_PORT = int(os.environ.get("E2E51D_WEB_PORT", "8134"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run51D 批量删除冒烟"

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


def _excel_flow_dsl(file_id: int) -> dict:
    """excel_source → 输出 的流程 DSL（引用 file_id 的文件）。"""
    return {
        "nodes": [
            {"id": "n1", "type": "excel_source", "label": "Excel 数据", "config": {"file_id": file_id, "filename": "数据.csv"}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _upload_csv(token: str, name: str, rows: str = "name,amount\nAlice,100\nBob,200.5\n") -> tuple[int, dict]:
    """multipart 上传 CSV（与前端上传同路径）；返回 (status, 文件对象)。"""
    boundary = "----E2E51D" + str(int(time.time() * 1000))
    content = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{name}"\r\n'
        "Content-Type: text/csv\r\n\r\n"
        f"{rows}\r\n"
        f"--{boundary}--\r\n"
    ).encode("utf-8")
    req = urllib.request.Request(API + "/api/files", method="POST", data=content)
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run51d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d51d-preview.config.ts"
    admin_token = ""
    flows: list[int] = []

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
        env["DATASAIL_JWT_SECRET"] = f"run51d-{stamp}-secret-0123456789abcdef"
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
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"
        check("admin 登录成功", bool(admin_token))

        # ---------- 2. API：批量删除——引用跳过 / force 强删 / 校验 / 审计 ----------
        _, fa = _upload_csv(admin_token, "A.csv")
        _, fb = _upload_csv(admin_token, "B.csv")
        _, fc = _upload_csv(admin_token, "C.csv")
        st, fl = http("/api/flows", "POST", {"name": f"Run51D冒烟-{stamp}", "description": "", "dsl": _excel_flow_dsl(fa["id"])}, admin_token)
        assert st == 201, f"建流程失败 {st}: {fl}"
        flows.append(fl["id"])
        check("上传 3 个文件 + 引用 A 的流程就绪", bool(all(x.get("id") for x in (fa, fb, fc)) and fl.get("id")), f"a={fa.get('id')} b={fb.get('id')} c={fc.get('id')}")

        st, r = http("/api/files/batch-delete", "POST", {"ids": [fa["id"], fb["id"]]}, admin_token)
        check("batch-delete [A,B]：B 删除、被引用的 A 跳过", st == 200 and r.get("deleted") == 1 and r.get("skipped") == 1, str(r))
        d = (r.get("details") or [{}])[0]
        check(
            "跳过明细带 filename + reason=referenced",
            d.get("id") == fa["id"] and d.get("filename") == "A.csv" and d.get("reason") == "referenced",
            str(d),
        )
        st, files = http("/api/files", token=admin_token)
        left = {f["id"] for f in files}
        a_row = next((f for f in files if f["id"] == fa["id"]), {})
        check("列表只剩 A/C 且 A ref_count=1", st == 200 and left == {fa["id"], fc["id"]} and a_row.get("ref_count") == 1, str(left))

        st, r422 = http("/api/files/batch-delete", "POST", {"ids": []}, admin_token)
        check("空数组 422（校验拦截）", st == 422, str(r422)[:60])

        st, r = http("/api/files/batch-delete", "POST", {"ids": [fa["id"], fc["id"]], "force": True}, admin_token)
        check("batch-delete force=true：A（有引用）也删除，全量清空", st == 200 and r.get("deleted") == 2 and r.get("skipped") == 0, str(r))
        st, files = http("/api/files", token=admin_token)
        st2, stats = http("/api/files/stats", token=admin_token)
        check("列表空 + stats 归零（count=0/total_bytes=0）", files == [] and stats.get("count") == 0 and stats.get("total_bytes") == 0, str(stats))

        st, r = http("/api/files/batch-delete", "POST", {"ids": [999999]}, admin_token)
        d = (r.get("details") or [{}])[0]
        check("不存在的 id skipped(not_found, filename=None)", st == 200 and r.get("deleted") == 0 and r.get("skipped") == 1 and d.get("reason") == "not_found" and d.get("filename") is None, str(r))

        st, logs = http("/api/admin/audit-logs?action=file_delete&resource=file", token=admin_token)
        rows = logs.get("items", [])
        all_batch = all(x.get("detail", {}).get("batch") is True for x in rows)
        first = next((x for x in rows if not x.get("detail", {}).get("force")), {})  # 第一批发删（force=False）
        last = rows[0]["detail"] if rows else {}  # 最新一行（force=True 那批）
        check(
            "审计：file_delete 三行（B/A/C 各一行）且 batch=True 带计数",
            st == 200 and len(rows) == 3 and all_batch
            and first.get("detail", {}).get("deleted") == 1 and first.get("detail", {}).get("skipped") == 1
            and last.get("deleted") == 2 and last.get("skipped") == 0 and last.get("force") is True,
            f"rows={len(rows)} first={first.get('detail')}",
        )

        # 先彻底删除 API 阶段引用流程（其 DSL 还指着已删除的 id=1；SQLite rowid 复用后
        # 新文件可能拿到同一 id，不删会误判引用——孤儿判定以可见流程 DSL 为准）
        http(f"/api/flows/{fl['id']}", "DELETE", token=admin_token)
        http(f"/api/flows/{fl['id']}/permanent", "DELETE", token=admin_token)

        # ---------- 3. UI：checkbox 多选 → 计数 → 全选 indeterminate → 确认弹窗 → toast ----------
        # 预置 UI 素材：孤儿1/孤儿2（无引用）+ 被引用（被新流程引用）
        _, f_orphan1 = _upload_csv(admin_token, "孤儿1.csv")
        _, f_orphan2 = _upload_csv(admin_token, "孤儿2.csv")
        _, f_ref = _upload_csv(admin_token, "被引用.csv")
        st, fl2 = http("/api/flows", "POST", {"name": f"Run51D引用-{stamp}", "description": "", "dsl": _excel_flow_dsl(f_ref["id"])}, admin_token)
        assert st == 201, f"建引用流程失败 {st}: {fl2}"
        flows.append(fl2["id"])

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
            page.wait_for_selector(f"[data-testid=file-row-{f_orphan1['id']}]", timeout=15000)
            page.wait_for_selector(f"[data-testid=file-row-{f_ref['id']}]")
            check(
                "文件列表渲染三行（孤儿1/孤儿2 + 被引用）",
                page.locator(f"[data-testid=file-row-{f_orphan1['id']}]").count() == 1
                and page.locator(f"[data-testid=file-row-{f_orphan2['id']}]").count() == 1
                and page.locator(f"[data-testid=file-row-{f_ref['id']}]").count() == 1,
            )
            ref_badge = page.locator(f"[data-testid=file-row-{f_ref['id']}] [data-testid=file-ref-badge]").get_attribute("data-refs")
            orp1_badge = page.locator(f"[data-testid=file-row-{f_orphan1['id']}] [data-testid=file-ref-badge]").get_attribute("data-refs")
            orp2_badge = page.locator(f"[data-testid=file-row-{f_orphan2['id']}] [data-testid=file-ref-badge]").get_attribute("data-refs")
            check("被引用行徽标 refs=1 / 孤儿行 refs=0", ref_badge == "1" and orp1_badge == "0" and orp2_badge == "0", f"ref={ref_badge} o1={orp1_badge} o2={orp2_badge}")

            page.locator(f"[data-testid=file-check-{f_orphan1['id']}]").check()
            btn_txt = page.locator("[data-testid=file-batch-delete-btn]").inner_text()
            check("勾选孤儿1 → 顶部按钮计数（1）", "批量删除（1）" in btn_txt, btn_txt)
            page.locator(f"[data-testid=file-check-{f_ref['id']}]").check()
            btn_txt = page.locator("[data-testid=file-batch-delete-btn]").inner_text()
            check("再勾选被引用 → 按钮计数（2）", "批量删除（2）" in btn_txt, btn_txt)

            indet = page.evaluate("document.querySelector('[data-testid=files-select-all]').indeterminate")
            checked = page.evaluate("document.querySelector('[data-testid=files-select-all]').checked")
            check("部分勾选（2/3）→ 表头全选 indeterminate（横杠）", indet is True and checked is False, f"indet={indet} checked={checked}")

            page.locator("[data-testid=files-select-all]").check()
            btn_txt = page.locator("[data-testid=file-batch-delete-btn]").inner_text()
            check("表头全选 → 全部勾选（按钮计数 3，indeterminate 消失）", "批量删除（3）" in btn_txt and page.evaluate("document.querySelector('[data-testid=files-select-all]').indeterminate") is False, btn_txt)

            page.locator("[data-testid=files-select-all]").uncheck()
            disabled = page.locator("[data-testid=file-batch-delete-btn]").is_disabled()
            btn_txt = page.locator("[data-testid=file-batch-delete-btn]").inner_text()
            check("取消全选 → 按钮回到无计数禁用", disabled and btn_txt.strip() == "批量删除", btn_txt)

            # 重新勾选孤儿1 + 被引用（2 个）→ 批量删除 → 二次确认弹窗（将删 1 个 + 跳过 1 个提示）
            page.locator(f"[data-testid=file-check-{f_orphan1['id']}]").check()
            page.locator(f"[data-testid=file-check-{f_ref['id']}]").check()
            page.locator("[data-testid=file-batch-delete-btn]").click()
            dlg = lambda: page.locator("[role=dialog]").last  # noqa: E731
            page.wait_for_selector("[role=dialog]", timeout=5000)
            dlg_txt = dlg().inner_text()
            check(
                "确认弹窗：列出将删 1 个 + 另有 1 个被引用将被跳过",
                "将删除 1 个未被引用的文件" in dlg_txt and "另有 1 个被流程引用的文件将被跳过" in dlg_txt and "孤儿1.csv" in dlg_txt,
                dlg_txt.replace("\n", " ")[:120],
            )
            dlg().locator("button", has_text="确认删除").click()
            page.wait_for_selector("[role=status]", timeout=8000)
            toast_text = " ".join(t.inner_text() for t in page.locator("[role=status]").all())
            check("结果 toast：已删除 1 个 + 跳过 1 个（含被引用文件名明细）", "已删除 1 个文件" in toast_text and "跳过 1 个" in toast_text and "被引用.csv" in toast_text, toast_text[:120])
            page.wait_for_timeout(1500)

            # 列表刷新：孤儿1 行消失、被引用行保留；统计条文件数=2（孤儿2 + 被引用）
            orphan_gone = page.locator(f"[data-testid=file-row-{f_orphan1['id']}]").count() == 0
            ref_kept = page.locator(f"[data-testid=file-row-{f_ref['id']}]").count() == 1
            orphan2_kept = page.locator(f"[data-testid=file-row-{f_orphan2['id']}]").count() == 1
            stats_count = page.locator("[data-testid=file-stats-count]").inner_text()
            check("刷新后孤儿1 行消失、其余行保留，统计条文件数=2", orphan_gone and ref_kept and orphan2_kept and stats_count.strip() == "2", f"stats={stats_count}")
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 4. 清理冒烟数据（流程永久删除，文件随 batch 已删/保留的被引用文件由 cleanup 兜底） ----------
        for fid in flows:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
            http(f"/api/flows/{fid}/permanent", "DELETE", token=admin_token)
        st, fls = http("/api/flows", token=admin_token)
        names = [f["name"] for f in fls]
        check("冒烟流程已清理（无 Run51D 前缀）", all(not n.startswith("Run51D") for n in names), str(names[:3]))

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
