#!/usr/bin/env python3
"""Run50-B 冒烟：文件资产重命名与替换上传（引用不丢：CSV 每日更新场景）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5382/8132，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run50-B 验收，后端部分 pytest 已覆盖，此处补前端可观测断言）：
1) API 前置：上传 CSV v1 → 建 excel_source 引用流程 → debug-run 输出 v1 两行 →
   PATCH 重命名（id 不变）→ POST 替换 v2（id 不变、size 更新、preview 出现 Carol）→
   debug-run 再次输出含 Carol（引用流程零改动用新数据）；
2) UI：文件行渲染重命名后的名字 → 重命名弹窗改名保存 → toast + 行名更新 →
   替换上传（隐藏文件选择器喂 v3 CSV）→ toast + 行大小更新 → 预览弹窗出现 Dave →
   全程 0 JS error；
3) 结束清理（冒烟流程/文件 + 进程 + 临时库含 wal/shm，并复核 5382/8132 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run50_b_smoke.py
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
API_PORT = int(os.environ.get("E2E50B_API_PORT", "5382"))
WEB_PORT = int(os.environ.get("E2E50B_WEB_PORT", "8132"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run50B 文件重命名替换冒烟"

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


def upload_csv(token: str, filename: str, content: str) -> dict:
    """multipart 上传 CSV（stdlib 手拼，避免引入 requests 依赖）。"""
    boundary = "----ds50b" + str(int(time.time() * 1000)) + str(len(passed))
    payload = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: text/csv\r\n\r\n"
        f"{content}\r\n"
        f"--{boundary}--\r\n"
    ).encode("utf-8")
    req = urllib.request.Request(API + "/api/files", method="POST", data=payload)
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def replace_csv(token: str, file_id: int, filename: str, content: str) -> tuple[int, dict]:
    """multipart 替换上传（同 upload_csv 手拼）。"""
    boundary = "----ds50br" + str(int(time.time() * 1000)) + str(len(passed))
    payload = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: text/csv\r\n\r\n"
        f"{content}\r\n"
        f"--{boundary}--\r\n"
    ).encode("utf-8")
    req = urllib.request.Request(API + f"/api/files/{file_id}/replace", method="POST", data=payload)
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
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


def excel_flow_dsl(file_id: int) -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "excel_source", "label": "Excel 数据", "config": {"file_id": file_id, "filename": "订单.csv"}},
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
    db_path = Path(f"/tmp/datasail_run50b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d50b-preview.config.ts"
    admin_token = ""
    flow_id: int | None = None
    file_id: int | None = None
    tmp_csv_v3 = Path(f"/tmp/datasail_run50b_v3_{stamp}.csv")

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
        env["DATASAIL_JWT_SECRET"] = f"run50b-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + API 前置：上传 v1 / 建引用流程 / 试跑 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        v1 = "name,amount\nAlice,100\nBob,200.5\n"
        v2 = "name,amount\nAlice,100\nBob,200.5\nCarol,300\n"
        v3 = "name,amount\nAlice,100\nBob,200.5\nCarol,300\nDave,400\n"
        f = upload_csv(admin_token, "订单.csv", v1)
        file_id = f["id"]
        assert file_id is not None
        check("上传 CSV v1 成功（size=%dB）" % f["size"], f["filename"] == "订单.csv" and f["size"] == len(v1.encode()), f"id={file_id}")

        st, fl = http("/api/flows", "POST", {"name": f"Run50B引用-{stamp}", "description": "", "dsl": excel_flow_dsl(file_id)}, admin_token)
        assert st == 201, f"建流程失败 {st}: {fl}"
        flow_id = fl["id"]

        st, run = http(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, admin_token)
        assert st == 200, run
        names1 = [r["name"] for r in run["node_outputs"]["n2"]["records"]]
        check("引用流程试跑输出 v1（Alice/Bob 两行）", run["node_status"]["n1"] == "ok" and names1 == ["Alice", "Bob"], str(names1))

        # ---------- 2. API：重命名 → 替换（id 不变）→ 预览变化 → 引用流程用新数据 ----------
        st, rn = http(f"/api/files/{file_id}", "PATCH", {"filename": "订单_日报.csv"}, admin_token)
        check("PATCH 重命名成功且 id 不变", st == 200 and rn["id"] == file_id and rn["filename"] == "订单_日报.csv", str(rn.get("filename")))
        st, rows = http("/api/files", token=admin_token)
        check("列表反映新文件名", st == 200 and any(x["filename"] == "订单_日报.csv" for x in rows), str([x["filename"] for x in rows]))

        st, rp = replace_csv(admin_token, file_id, "订单_日报.csv", v2)
        check(
            "POST 替换成功：id 不变、size 更新",
            st == 200 and rp["id"] == file_id and rp["size"] == len(v2.encode()) and rp["filename"] == "订单_日报.csv",
            f"st={st} size={rp.get('size')}",
        )
        st, pv = http(f"/api/files/{file_id}/preview?rows=10", token=admin_token)
        pv_names = [r["name"] for r in pv.get("records", [])]
        check("preview 显示新内容（出现 Carol，共 3 行）", st == 200 and pv.get("total") == 3 and "Carol" in pv_names, str(pv_names))

        st, run2 = http(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, admin_token)
        assert st == 200, run2
        names2 = [r["name"] for r in run2["node_outputs"]["n2"]["records"]]
        check("引用流程零改动再试跑：输出含 Carol（新数据生效）", names2 == ["Alice", "Bob", "Carol"], str(names2))

        # 越权/校验兜底抽查（后端 pytest 已全覆盖，此处仅冒烟一条）
        st, bad = replace_csv(admin_token, file_id, "订单_日报.xlsx", v2)
        check("替换扩展名不一致被 422 拦截", st == 422, str(bad.get("detail", ""))[:40])

        # ---------- 3. UI：行渲染 → 重命名弹窗 → 替换上传 → 预览新内容 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        tmp_csv_v3.write_text(v3, encoding="utf-8")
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
            page.wait_for_selector(f"[data-testid=file-row-{file_id}]", timeout=15000)
            row = page.locator(f"[data-testid=file-row-{file_id}]")
            row_text = row.inner_text()
            check("UI：文件行渲染重命名后的文件名", "订单_日报.csv" in row_text, row_text.split("\n")[0])

            # 重命名：弹窗 → 改名 → 保存 → toast + 行名更新
            row.locator("[data-testid=file-rename-btn]").click()
            page.wait_for_selector("[data-testid=file-rename-input]", timeout=10000)
            check("UI：重命名弹窗预填当前文件名", page.locator("[data-testid=file-rename-input]").input_value() == "订单_日报.csv", page.locator("[data-testid=file-rename-input]").input_value())
            page.locator("[data-testid=file-rename-input]").fill("订单_最终版.csv")
            page.locator("[data-testid=file-rename-confirm]").click()
            page.wait_for_selector("text=已重命名为「订单_最终版.csv」", timeout=10000)
            check("UI：重命名成功 toast 出现", True, "已重命名为「订单_最终版.csv」")
            page.wait_for_selector(f"[data-testid=file-row-{file_id}] >> text=订单_最终版.csv", timeout=10000)
            check("UI：行内文件名更新为 订单_最终版.csv", True, "")

            # 替换上传：隐藏文件选择器喂 v3（新增 Dave）→ toast + 行大小变化
            size_before = row.locator("td").nth(1).inner_text()
            page.set_input_files(f"[data-testid=file-replace-input-{file_id}]", str(tmp_csv_v3))
            page.wait_for_selector("text=已替换文件", timeout=15000)
            check("UI：替换成功 toast 出现", True, f"替换前 {size_before}")
            page.wait_for_function(
                """(id) => {
                    const row = document.querySelector(`[data-testid=file-row-${id}]`);
                    return row && !row.innerText.includes('替换中');
                }""",
                arg=file_id,
                timeout=15000,
            )
            size_after = row.locator("td").nth(1).inner_text()
            check("UI：替换后行大小更新（变大）", size_after != size_before, f"{size_before} → {size_after}")

            # 预览弹窗：显示替换后的新内容（Dave 行）
            row.locator("[data-testid=file-preview-btn]").click()
            page.wait_for_selector("text=Dave", timeout=10000)
            check("UI：预览弹窗显示新内容（Dave 出现）", True, "")
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 4. 清理冒烟数据（流程 + 文件） ----------
        if flow_id:
            http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
            http(f"/api/flows/{flow_id}/permanent", "DELETE", token=admin_token)
        st, files = http("/api/files", token=admin_token)
        for x in files:
            http(f"/api/files/{x['id']}", "DELETE", token=admin_token)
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
        for pth in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg, tmp_csv_v3):
            try:
                pth.unlink()
            except OSError:
                pass
        ports_free = _ports_free()
        leftovers = [p for p in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg, tmp_csv_v3) if p.exists()]
        print(f"  清理复核：端口 {'空闲' if ports_free else '仍被占用!'} 临时文件残留 {[p.name for p in leftovers] or '无'}")
        if not ports_free or leftovers:
            print("  残留告警：清理不彻底，请人工检查")


if __name__ == "__main__":
    sys.exit(main())
