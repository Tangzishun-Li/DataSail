#!/usr/bin/env python3
"""Run53-B 冒烟：文件资产下载——单文件 + 批量 zip（资产闭环最后一环）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5382/8132，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run53-B 验收）：
1) API：上传两个 CSV（订单.csv / 报表.csv，内容不同）→ 单文件下载 200，
   下载内容与上传一致 + Content-Disposition 原文件名（中文 filename*）+
   Content-Type text/csv → 批量下载 zip（200，application/zip），解包校验
   两个文件名字与内容 → 重复 id 只打一个包 → 空数组 422 → 审计
   file_download / file_download_batch 各落一行；
2) UI：文件列表渲染两行 → 行「下载」按钮触发浏览器下载（建议文件名=原上传名，
   下载字节与上传一致）+ toast → 勾选两行 → 顶部「下载（2）」按钮 →
   点击触发 files-2.zip 下载（解包校验两个文件内容）→ toast 提示已下载 2 个
   文件 → 下载后选中态保留（checkbox 仍勾选，与删除不同）→ 全程 0 JS error；
3) 结束清理（进程 + 临时库含 wal/shm + 预览配置，并复核 5382/8132 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run53_b_smoke.py
"""
from __future__ import annotations

import io
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E53B_API_PORT", "5382"))
WEB_PORT = int(os.environ.get("E2E53B_WEB_PORT", "8132"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run53B 下载冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def _hdr_casefold(msg) -> dict:
    """HTTPMessage → dict，键统一小写（HTTP 头名大小写不敏感，uvicorn/h11 线缆即小写）。"""
    return {k.lower(): v for k, v in dict(msg).items()}


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 30):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else {}, _hdr_casefold(r.headers)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null"), _hdr_casefold(e.headers)
        except Exception:
            return e.code, {}, _hdr_casefold(e.headers)


def http_bytes(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 30):
    """返回 (status, bytes, headers)——下载类二进制响应专用。"""
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
            return r.status, r.read(), _hdr_casefold(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), _hdr_casefold(e.headers)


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


def _upload_csv(token: str, name: str, rows: str) -> tuple[int, dict]:
    """multipart 上传 CSV（与前端上传同路径）；返回 (status, 文件对象)。"""
    boundary = "----E2E53B" + str(int(time.time() * 1000))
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


def _unzip(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return {info.filename: zf.read(info) for info in zf.infolist()}


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run53b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d53b-preview.config.ts"
    admin_token = ""
    dl_tmp = Path(f"/tmp/datasail_run53b_dl_{stamp}")
    dl_tmp.mkdir(exist_ok=True)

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
        env["DATASAIL_JWT_SECRET"] = f"run53b-{stamp}-secret-0123456789abcdef"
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
        st, login, _ = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2, _ = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"
        check("admin 登录成功", bool(admin_token))

        # ---------- 2. API：上传两个 CSV → 单文件下载 → 批量 zip ----------
        rows_a = "name,amount\n甲,100\n乙,200\n"
        rows_b = "month,total\n2026-08,520\n2026-09,480\n"
        st, fa = _upload_csv(admin_token, "订单.csv", rows_a)
        st, fb = _upload_csv(admin_token, "报表.csv", rows_b)
        check(
            "上传两个 CSV（订单/报表）",
            st == 201 and bool(fa.get("id")) and bool(fb.get("id")),
            f"a={fa.get('id')} b={fb.get('id')}",
        )

        # 单文件下载：200 + 内容一致 + 原文件名（中文 filename*）+ Content-Type
        st, body, headers = http_bytes(f"/api/files/{fa['id']}/download", token=admin_token)
        cd = headers.get("content-disposition", "")
        unquoted = urllib.parse.unquote(cd)
        check(
            "单文件下载：200 + 内容与上传一致 + 原文件名 + text/csv",
            st == 200 and body == rows_a.encode("utf-8")
            and "attachment" in cd and "订单.csv" in unquoted
            and headers.get("content-type", "").startswith("text/csv"),
            f"st={st} cd={unquoted[:60]}",
        )
        st, body, headers = http_bytes(f"/api/files/{fb['id']}/download", token=admin_token)
        check("单文件下载（报表.csv）内容一致", st == 200 and body == rows_b.encode("utf-8"))

        # 批量 zip：200 + application/zip + 两个文件名字/内容正确 + 头 count/skipped
        st, body, headers = http_bytes(
            "/api/files/batch-download", "POST", {"ids": [fa["id"], fb["id"]]}, admin_token
        )
        packed = _unzip(body) if st == 200 else {}
        check(
            "批量下载 zip：2 个文件、原始文件名（含中文）、内容一致",
            st == 200
            and headers.get("content-type", "").startswith("application/zip")
            and set(packed) == {"订单.csv", "报表.csv"}
            and packed.get("订单.csv") == rows_a.encode("utf-8")
            and packed.get("报表.csv") == rows_b.encode("utf-8"),
            f"st={st} names={sorted(packed)}",
        )
        check(
            "批量下载响应头 count=2 / skipped=0 / files-2.zip",
            headers.get("x-download-count") == "2"
            and headers.get("x-download-skipped") == "0"
            and "files-2.zip" in urllib.parse.unquote(headers.get("content-disposition", "")),
            f"count={headers.get('x-download-count')} skipped={headers.get('x-download-skipped')}",
        )

        # 重复 id 只打一个包；空数组 422
        st, body, headers = http_bytes(
            "/api/files/batch-download", "POST", {"ids": [fa["id"], fa["id"]]}, admin_token
        )
        check("重复 id 只打一个包（count=1）", st == 200 and headers.get("x-download-count") == "1" and len(_unzip(body)) == 1)
        st, _, _ = http("/api/files/batch-download", "POST", {"ids": []}, admin_token)
        check("空 ids 422（校验拦截）", st == 422, f"st={st}")

        # 审计：download 落两行（fa/fb 各一）；download_batch 含 count=2/skipped=0 的行
        st, logs, _ = http("/api/admin/audit-logs?action=file_download&resource=file", token=admin_token)
        st2, logs2, _ = http("/api/admin/audit-logs?action=file_download_batch&resource=file", token=admin_token)
        rows1 = logs.get("items", [])
        rows2 = logs2.get("items", [])
        check(
            "审计：file_download 两行（fa/fb）+ file_download_batch 带 count/skipped",
            len(rows1) == 2
            and {r.get("resource_id") for r in rows1} == {fa["id"], fb["id"]}
            and all(r.get("detail", {}).get("filename") in ("订单.csv", "报表.csv") for r in rows1)
            and any(
                r.get("detail", {}).get("count") == 2 and r.get("detail", {}).get("skipped") == 0
                for r in rows2
            ),
            f"single={len(rows1)} batch={len(rows2)}",
        )

        # ---------- 3. UI：行下载按钮 → 浏览器下载；多选 → 批量下载 → toast → 选中态保留 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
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

            page.goto(BASE + "/#/files")
            page.wait_for_selector(f"[data-testid=file-row-{fa['id']}]", timeout=15000)
            page.wait_for_selector(f"[data-testid=file-row-{fb['id']}]")
            check(
                "文件列表渲染两行（订单/报表）",
                page.locator(f"[data-testid=file-row-{fa['id']}]").count() == 1
                and page.locator(f"[data-testid=file-row-{fb['id']}]").count() == 1,
            )

            # 行「下载」：触发浏览器下载，建议文件名=原上传名，内容一致；toast 成功
            with page.expect_download(timeout=15000) as dl_info:
                page.locator(f"[data-testid=file-row-{fa['id']}] [data-testid=file-download-btn]").click()
            dl = dl_info.value
            dl_path = dl_tmp / dl.suggested_filename
            dl.save_as(str(dl_path))
            check(
                "UI 行下载：建议文件名=订单.csv 且内容与上传一致",
                dl.suggested_filename == "订单.csv" and dl_path.read_bytes() == rows_a.encode("utf-8"),
                f"name={dl.suggested_filename}",
            )
            page.wait_for_selector("[role=status]", timeout=8000)
            toast_text = " ".join(t.inner_text() for t in page.locator("[role=status]").all())
            check("UI 行下载 toast：已开始下载「订单.csv」", "已开始下载" in toast_text and "订单.csv" in toast_text, toast_text[:80])

            # 多选两个 → 顶部「下载（2）」→ 点击 → files-2.zip 下载 + 内容校验
            page.locator(f"[data-testid=file-check-{fa['id']}]").check()
            page.locator(f"[data-testid=file-check-{fb['id']}]").check()
            btn_txt = page.locator("[data-testid=file-batch-download-btn]").inner_text()
            check("勾选两行 → 顶部按钮「下载（2）」", "下载（2）" in btn_txt, btn_txt)
            with page.expect_download(timeout=15000) as dl_info:
                page.locator("[data-testid=file-batch-download-btn]").click()
            dl = dl_info.value
            dl_path = dl_tmp / dl.suggested_filename
            dl.save_as(str(dl_path))
            packed_ui = _unzip(dl_path.read_bytes()) if dl_path.exists() else {}
            check(
                "UI 批量下载：files-2.zip 解包两个文件且内容与上传一致",
                dl.suggested_filename == "files-2.zip"
                and set(packed_ui) == {"订单.csv", "报表.csv"}
                and packed_ui.get("订单.csv") == rows_a.encode("utf-8")
                and packed_ui.get("报表.csv") == rows_b.encode("utf-8"),
                f"name={dl.suggested_filename}",
            )
            page.wait_for_timeout(800)
            toast_text = " ".join(t.inner_text() for t in page.locator("[role=status]").all())
            check("UI 批量下载 toast：已下载 2 个文件", "已下载 2 个文件" in toast_text, toast_text[:80])

            # 下载后选中态保留（与删除不同）：两个 checkbox 仍勾选
            a_checked = page.locator(f"[data-testid=file-check-{fa['id']}]").is_checked()
            b_checked = page.locator(f"[data-testid=file-check-{fb['id']}]").is_checked()
            check("下载完成后选中态保留（checkbox 仍勾选）", a_checked and b_checked, f"a={a_checked} b={b_checked}")
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        time.sleep(1)
        leftovers: list[Path] = []
        for pth in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass
            if pth.exists():
                leftovers.append(pth)
        for pth in dl_tmp.glob("*"):
            try:
                pth.unlink()
            except OSError:
                pass
        try:
            dl_tmp.rmdir()
        except OSError:
            pass
        ports_free = _ports_free()
        print(f"  清理复核：端口 {'空闲' if ports_free else '仍被占用!'} 临时文件残留 {[p.name for p in leftovers] or '无'}")
        if not ports_free or leftovers:
            print("  残留告警：清理不彻底，请人工检查")


if __name__ == "__main__":
    sys.exit(main())
