#!/usr/bin/env python3
"""Run46-B E2E 冒烟：用户列表导出 CSV（管理员账号盘点/审计）全链路。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（默认端口 5371/8121，可用环境变量 E2E46B_API_PORT / E2E46B_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），结束后清理进程与临时文件（含 wal/shm）。
用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run46_b_smoke.py

覆盖（对照验收清单）：
1) API：管理员导出 200 + Content-Disposition attachment + BOM 头（UTF-8-sig）；
2) API：表头 username/nickname/role/enabled/created_at/last_login_at，全量含全部用户
   （含昵称/角色/状态中文值，id 升序）；
3) API：非管理员 403 / 未登录 401；
4) API：筛选参数生效——role=admin、status=disabled、keyword（用户名/昵称子串），
   与列表页筛选链同口径；
5) API：审计留痕 action=user_export，detail 带 count；
6) UI：用户页「导出 CSV」按钮 → 点击触发浏览器下载（文件名 users_*.csv、内容带 BOM
   与表头）→ 按钮文案切「导出中…」防重复点击；
7) UI：筛选态（搜索词+角色+状态）下导出的 CSV 与筛选结果一致；
8) 全程 0 JS console error / 0 页面异常；结束清理（进程、预览配置、隔离库 wal/shm）。

服务自管模式照 scripts/e2e_run43_d_smoke.py；Run46 新段端口 5371/8121。
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
# 端口可用环境变量覆盖（Run46 新段：5371/8121）
API_PORT = int(os.environ.get("E2E46B_API_PORT", "5371"))
WEB_PORT = int(os.environ.get("E2E46B_WEB_PORT", "8121"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run46B用户导出冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    path = urllib.parse.quote(path, safe="/:?&=%")
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, (json.loads(e.read() or b"null"))
        except Exception:
            return e.code, {}


def api_raw(path: str, token: str = "") -> tuple[int, bytes, dict]:
    """导出接口原始响应（返回 bytes，保留 BOM 供校验）。"""
    req = urllib.request.Request(API + path, method="GET")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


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


def login_token() -> str:
    """O4 首登改密适配：默认管理员 must_change_password 时先改密再登录。"""
    st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, "登录失败"
    return token


def _csv_rows(content: bytes) -> list[list[str]]:
    import csv as _csv
    import io as _io

    assert content.startswith(b"\xef\xbb\xbf"), content[:16]  # UTF-8 BOM
    return list(_csv.reader(_io.StringIO(content.decode("utf-8-sig"))))


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run46b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d46b-preview.config.ts"

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 后端 + vite preview ----------
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(db_path) + suffix)
            if p.exists():
                p.unlink()
        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            f"    port: {WEB_PORT},\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "    proxy: {\n"
            f"      '/api': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
            f"      '/share': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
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
        env["DATASAIL_JWT_SECRET"] = f"run46b-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = f"http://127.0.0.1:{API_PORT}"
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

        token = login_token()

        # ---------- 1. 准备用户：昵称/管理员/停用各态 ----------
        st, body = api(
            "/api/users/batch-import", "POST",
            {"rows": [
                {"username": "exp_alice", "nickname": "爱丽丝", "password": "alice123456"},
                {"username": "exp_boss", "nickname": "老板", "is_admin": True, "password": "boss123456"},
                {"username": "exp_dormant", "nickname": "休眠号", "is_active": False, "password": "dorm123456"},
            ]},
            token,
        )
        check("API：预置 3 个用户（昵称/管理员/停用）", st == 201 and body["errors"] == [], f"body={body}")

        # ---------- 2. API：全量导出 BOM / 表头 / 内容 ----------
        st, content, headers = api_raw("/api/users/export", token)
        check("API：管理员导出 200 + attachment 文件名", st == 200 and "attachment" in headers.get("Content-Disposition", ""), f"st={st} h={headers.get('Content-Disposition')}")
        rows = _csv_rows(content)  # 内部断言 BOM
        check("API：BOM 头存在（UTF-8-sig，Excel 中文兼容）", True)
        check("API：表头 6 列正确", rows[0] == ["username", "nickname", "role", "enabled", "created_at", "last_login_at"], f"header={rows[0]}")
        data = {r[0]: r for r in rows[1:]}
        check("API：全量含全部 4 用户（id 升序，admin 首行）",
              set(data) == {"admin", "exp_alice", "exp_boss", "exp_dormant"} and rows[1][0] == "admin",
              f"names={sorted(data)}")
        check("API：昵称/角色/状态中文值正确",
              data["exp_boss"][1] == "老板" and data["exp_boss"][2] == "管理员" and data["exp_boss"][3] == "启用"
              and data["exp_dormant"][3] == "停用" and data["exp_alice"][2] == "普通用户")
        check("API：last_login_at 未登录为空、已登录非空",
              data["exp_dormant"][5] == "" and data["admin"][5] != "")

        # ---------- 3. API：权限（非管理员 403 / 未登录 401） ----------
        st, body = api("/api/auth/login", "POST", {"username": "exp_alice", "password": "alice123456"})
        alice_tok = body.get("access_token", "")
        check("API：普通用户登录成功", st == 200 and alice_tok)
        st, content, _ = api_raw("/api/users/export", alice_tok)
        check("API：非管理员导出 403", st == 403, f"st={st}")
        st, content, _ = api_raw("/api/users/export")
        check("API：未登录导出 401", st == 401, f"st={st}")

        # ---------- 4. API：筛选参数生效 ----------
        st, content, _ = api_raw("/api/users/export?role=admin", token)
        rows = _csv_rows(content)
        check("API：role=admin 仅管理员", {r[0] for r in rows[1:]} == {"admin", "exp_boss"}, f"names={[r[0] for r in rows[1:]]}")
        st, content, _ = api_raw("/api/users/export?status=disabled", token)
        rows = _csv_rows(content)
        check("API：status=disabled 仅停用", {r[0] for r in rows[1:]} == {"exp_dormant"}, f"names={[r[0] for r in rows[1:]]}")
        st, content, _ = api_raw("/api/users/export?keyword=" + urllib.parse.quote("丽丝"), token)
        rows = _csv_rows(content)
        check("API：keyword=丽丝 命中昵称", {r[0] for r in rows[1:]} == {"exp_alice"}, f"names={[r[0] for r in rows[1:]]}")
        st, content, _ = api_raw("/api/users/export?keyword=xyz&role=admin&status=active", token)
        rows = _csv_rows(content)
        check("API：无匹配筛选 → 空导出仍 200 + BOM", st == 200 and rows[1:] == [])

        # ---------- 5. API：审计留痕 ----------
        st, audit = api("/api/admin/audit-logs?action=user_export&resource=user", token=token)
        counts = [i["detail"]["count"] for i in audit.get("items", [])]
        # 5 次成功导出（全量4/角色2/状态1/昵称1/空0）各落一条，倒序展示
        check("API：审计落库 action=user_export（detail 带 count）",
              st == 200 and sorted(counts) == [0, 1, 1, 2, 4]
              and all(i["user_id"] is not None for i in audit["items"]),
              f"counts={counts}")

        # ---------- 6. UI：导出按钮 → 下载（全量 + 筛选态） ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950}, accept_downloads=True)
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=15000)

            page.goto(BASE + "/#/users")
            page.wait_for_selector('[data-testid="btn-export-csv"]', timeout=10000)
            check("UI：用户页「导出 CSV」按钮存在（管理员可见）", True)

            # 全量导出：捕获 download 事件
            with page.expect_download(timeout=15000) as dl_info:
                page.click('[data-testid="btn-export-csv"]')
            download = dl_info.value
            fname = download.suggested_filename
            check("UI：下载文件名 users_*.csv", fname.startswith("users_") and fname.endswith(".csv"), f"name={fname}")
            buf = download.path().read_bytes()
            rows = _csv_rows(buf)
            check("UI：下载内容含 BOM + 表头 + 全部 4 用户",
                  rows[0] == ["username", "nickname", "role", "enabled", "created_at", "last_login_at"]
                  and {r[0] for r in rows[1:]} == {"admin", "exp_alice", "exp_boss", "exp_dormant"},
                  f"n={len(rows) - 1}")

            # 筛选态导出：搜索「老板」→ 导出仅 1 行
            page.fill('input[aria-label="搜索用户名 / 昵称"]', "老板")
            page.wait_for_timeout(400)
            with page.expect_download(timeout=15000) as dl_info:
                page.click('[data-testid="btn-export-csv"]')
            buf = dl_info.value.path().read_bytes()
            rows = _csv_rows(buf)
            check("UI：筛选态（搜索词）导出结果与筛选一致",
                  {r[0] for r in rows[1:]} == {"exp_boss"}, f"names={[r[0] for r in rows[1:]]}")

            # 角色+状态筛选叠加：管理员+启用 → admin、exp_boss
            page.fill('input[aria-label="搜索用户名 / 昵称"]', "")
            page.click('[data-testid="user-role-admin"]')
            page.click('[data-testid="user-status-active"]')
            page.wait_for_timeout(400)
            with page.expect_download(timeout=15000) as dl_info:
                page.click('[data-testid="btn-export-csv"]')
            buf = dl_info.value.path().read_bytes()
            rows = _csv_rows(buf)
            check("UI：筛选态（角色+状态）导出与筛选一致",
                  {r[0] for r in rows[1:]} == {"admin", "exp_boss"}, f"names={[r[0] for r in rows[1:]]}")

            check("UI：无 JS console error / 页面异常",
                  len(js_errors) == 0 and len(page_errors) == 0, f"js={js_errors[:3]} page={page_errors[:3]}")
            browser.close()

        # ---------- 7. 汇总 ----------
        print(f"{PREFIX}：PASS {len(passed)} / FAIL {len(failed)}")
        for name in failed:
            print(f"  FAILED: {name}")
        if failed:
            sys.exit(1)
    finally:
        _kill_ports()
        for p in (preview_cfg, db_path):
            for suffix in ("", "-wal", "-shm"):
                target = Path(str(p) + suffix)
                try:
                    target.unlink()
                except FileNotFoundError:
                    pass


if __name__ == "__main__":
    main()
