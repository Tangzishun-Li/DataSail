#!/usr/bin/env python3
"""Run37-E E2E 冒烟：导出入口统一——RunDetailDrawer 格式下拉 + SharePage 导出按钮。

自管模式（端口 5307/8057 自起自清，避开并行卡 5300-5306/8050-8056）：全新隔离库 + 后端 +
vite dev 前端（VITE_API_BASE 直连后端）+ O4 首登改密适配。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run37e_export_entry.py

覆盖（验收逐条，Run37-A 后端并行未合入时 xlsx/分享导出降级断言错误 toast 并标记 SKIP_A_DEP）：
1) 运行详情抽屉「导出结果」格式下拉三项齐全（CSV/Excel/JSON）；
2) 详情导出 CSV → 下载 run_{id}.csv：utf-8-sig BOM + 表头 + 中文数据 + 成功 toast；
3) 详情导出 JSON → 下载 run_{id}.json：{records, meta} 结构；
4) 详情导出 xlsx：后端支持 → run_{id}.xlsx + PK 签名 + toast；未支持 → 前端错误 toast 不白屏；
5) 无快照运行详情抽屉不显示导出入口（现状保留）；
6) 分享页（未运行）无导出按钮 → 运行出结果后「导出结果」按钮出现；
7) 分享页导出 CSV：后端支持 → share_*.csv 下载（BOM/内容/toast）；未支持 → 错误 toast；
8) 分享页导出 xlsx：同上双路径；
9) 带访问码分享：输码解锁 → 运行 → 导出（验证 code query 随导出请求传输）；
10) 全程 0 JS error；结束清理（进程/隔离库/流程）。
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
BASE = "http://127.0.0.1:8057"
API = "http://127.0.0.1:5307"
PORTS = (5307, 8057)

PASSWORD = "admin123"
JWT_SECRET = "run37e-secret-0123456789abcdef"
PREFIX = "Run37E导出入口冒烟"

passed: list[str] = []
failed: list[str] = []
skipped: list[str] = []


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
    b_log = open(f"/tmp/run37e-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5307", "--log-level", "warning"],
        cwd=ROOT / "backend", env=env, stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = API
    f_log = open(f"/tmp/run37e-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8057", "--strictPort"],
        cwd=ROOT / "frontend", env=fenv, stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出：{open(f'/tmp/run37e-backend-{os.getpid()}.log').read()[-800:]}")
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
    db_path = Path(f"/tmp/datasail_run37e_{stamp}.db")
    procs: list[subprocess.Popen] = []
    token = ""
    flow_id = -1
    flow_coded_id = -1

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

        # ---------- 1) API 预置：常量流程（2 行中文）×2 → 发布 → 各自分享（无码 + 带码） ----------
        # 注意：同一流程重复建分享会删除旧分享（token 失效），故用两个流程。
        dsl = {
            "nodes": [
                {
                    "id": "n1", "type": "constant", "label": "常量", "position": {"x": 40, "y": 120},
                    "config": {"rows": [{"id": 1, "name": "张三", "city": "杭州"}, {"id": 2, "name": "李四", "city": "上海"}]},
                },
                {"id": "n2", "type": "output", "label": "输出", "position": {"x": 220, "y": 120}, "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, f = http("/api/flows", "POST", {"name": PREFIX, "description": "", "dsl": dsl}, token)
        check("API 建流程 201", st == 201, str(st))
        flow_id = f["id"]
        st, f2 = http("/api/flows", "POST", {"name": PREFIX + "带码", "description": "", "dsl": dsl}, token)
        check("API 建流程（带码分享用）201", st == 201 and f2.get("id"), str(st))
        flow_coded_id = f2["id"]
        check("API 发布 v1（两流程）",
              http(f"/api/flows/{flow_id}/publish", "POST", {}, token)[0] == 200
              and http(f"/api/flows/{flow_coded_id}/publish", "POST", {}, token)[0] == 200)
        st, dbg = http(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token)
        check("API 试运行（2 行）", st == 200 and dbg.get("output", {}).get("count") == 2, str(dbg)[:120])
        _, runs = http("/api/runs?limit=5", token=token)
        run_id = next(r["id"] for r in runs["items"] if r["flow_id"] == flow_id)
        st, sh = http(f"/api/flows/{flow_id}/share", "POST", {}, token)
        token_open = sh.get("token", "")
        check("API 建分享（无码）", st == 200 and token_open, str(st))
        st, sh2 = http(f"/api/flows/{flow_coded_id}/share", "POST", {"access_code": "run37e"}, token)
        token_coded = sh2.get("token", "")
        check("API 建分享（带码）", st == 200 and token_coded and sh2.get("has_access_code") is True, str(st))

        # 直插一条无结果快照的旧记录（created_at 早 1 小时 → 列表末尾），断言详情抽屉无导出入口
        conn = sqlite3.connect(db_path, timeout=10)
        try:
            conn.execute(
                "INSERT INTO flow_runs (flow_id, version, api_key_id, source, status, duration_ms, error, row_count,"
                " params_keys, result_snapshot, cancel_requested, created_at)"
                " VALUES (?, 'draft', NULL, 'debug', 'ok', 10, '', 0, '[]', NULL, 0, datetime('now','-1 hour'))",
                (flow_id,),
            )
            conn.commit()
        finally:
            conn.close()

        # ---------- 2) Run37-A 后端支持探测（双路径降级依据；runs export 需登录态） ----------
        st_x, _ = http(f"/api/runs/{run_id}/export?format=xlsx", token=token, timeout=20)
        xlsx_ok = st_x == 200
        # Run37-A 契约：分享导出 = POST /share/{token}/run?format= （body {code?, params} 同运行端点）
        st_s, _ = http(f"/share/{token_open}/run?format=csv", method="POST",
                       body={"params": {}}, timeout=20)
        share_export_ok = st_s == 200
        # 探测会新增一条 share 运行（id 更大 → 列表首行），删除它保持 3a/3b 行序假设
        # （首行=无快照直插记录、次行=debug-run 2 行）
        _, runs_after = http("/api/runs?limit=5", token=token)
        for r in runs_after.get("items", []):
            if r.get("source") == "share" and r.get("flow_id") == flow_id:
                http(f"/api/runs/{r['id']}", "DELETE", token=token)
                print(f"  [清理] 删除探测 share 运行 run_id={r['id']}，恢复 3a/3b 行序")
                break
        print(f"  [探测] runs export xlsx: {'支持' if xlsx_ok else f'未支持（HTTP {st_x}，A 卡未合入）'}"
              f" | share run POST export: {'支持' if share_export_ok else f'未支持（HTTP {st_s}）'}")
        if not xlsx_ok:
            skipped.append("运行详情 xlsx 真实下载（Run37-A 合入后 INTEG 补测）")
        if not share_export_ok:
            skipped.append("分享页导出真实下载（Run37-A 合入后 INTEG 补测）")

        # ---------- 3) UI 冒烟 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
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

            # 3a) 无快照运行详情抽屉：无导出入口（直插行 id 最大 → 最近运行列表首行）
            page.goto(BASE + "/#/monitor")
            page.wait_for_selector("h1:has-text('运行监控')", timeout=10000)
            no_snap_row = page.locator("tr", has_text=PREFIX).first
            no_snap_row.wait_for(timeout=10000)
            no_snap_row.click()
            page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=10000)
            page.wait_for_timeout(800)
            check(
                "无快照运行详情抽屉不显示导出入口（现状保留）",
                page.locator("[data-testid=run-export-btn]").count() == 0,
            )
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=run-detail-drawer]", state="detached", timeout=5000)

            # 3b) 运行详情导出下拉（三项）+ CSV/JSON 下载 + xlsx 双路径（次行 = debug-run 2 行）
            row = page.locator("tr", has_text=PREFIX).nth(1)
            row.wait_for(timeout=10000)
            row.click()
            page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=10000)
            page.wait_for_selector("[data-testid=run-export-btn]", timeout=10000)

            def open_export_menu():
                page.click("[data-testid=run-export-btn]")
                page.wait_for_selector("[data-testid=run-export-csv]", timeout=5000)

            def click_export_item(item: str):
                open_export_menu()
                with page.expect_download(timeout=20000) as dl_info:
                    page.click(f"[data-testid={item}]")
                return dl_info.value

            # 首次展开：断言三项齐全后直接点 CSV（点击 item 自动关菜单，不再按 Escape）
            page.click("[data-testid=run-export-btn]")
            page.wait_for_selector("[data-testid=run-export-csv]", timeout=5000)
            check(
                "详情抽屉导出下拉三项齐全（CSV/Excel/JSON）",
                page.locator("[data-testid=run-export-csv]").is_visible()
                and page.locator("[data-testid=run-export-xlsx]").is_visible()
                and page.locator("[data-testid=run-export-json]").is_visible(),
            )
            with page.expect_download(timeout=20000) as dl_info:
                page.click("[data-testid=run-export-csv]")
            dl = dl_info.value
            check("详情导出 CSV 文件名 run_{id}.csv", dl.suggested_filename == f"run_{run_id}.csv", dl.suggested_filename)
            raw = open(dl.path(), "rb").read()
            check("详情导出 CSV 带 utf-8-sig BOM", raw.startswith(b"\xef\xbb\xbf"))
            text = raw.decode("utf-8-sig")
            lines = [ln for ln in text.split("\r\n") if ln]
            check("详情导出 CSV 表头+2 行含中文", len(lines) == 3 and "张三" in lines[1] and "李四" in lines[2], str(lines[1:]))
            page.wait_for_selector("text=已导出 2 行 CSV", timeout=5000)
            check("详情导出 CSV 成功 toast", True)

            dl = click_export_item("run-export-json")
            check("详情导出 JSON 文件名 run_{id}.json", dl.suggested_filename == f"run_{run_id}.json", dl.suggested_filename)
            body = json.load(open(dl.path(), encoding="utf-8"))
            check("详情导出 JSON 结构 {records, meta}", set(body.keys()) == {"records", "meta"})
            check("详情导出 JSON records 2 行", len(body["records"]) == 2 and body["records"][0]["name"] == "张三")

            if xlsx_ok:
                dl = click_export_item("run-export-xlsx")
                check("详情导出 xlsx 文件名 run_{id}.xlsx", dl.suggested_filename == f"run_{run_id}.xlsx", dl.suggested_filename)
                xraw = open(dl.path(), "rb").read(4)
                check("详情导出 xlsx 文件签名 PK\\x03\\x04", xraw == b"PK\x03\x04", xraw.hex())
                page.wait_for_selector("text=已导出 2 行 Excel", timeout=5000)
                check("详情导出 xlsx 成功 toast", True)
            else:
                page.click("[data-testid=run-export-btn]")
                page.wait_for_selector("[data-testid=run-export-xlsx]", timeout=5000)
                page.click("[data-testid=run-export-xlsx]")
                page.wait_for_selector("text=导出失败", timeout=5000)
                check("xlsx 后端未合入：详情导出错误 toast「导出失败」", True)

            # 3c) 分享页（无码）：未运行无导出按钮 → 运行后出现 → CSV/xlsx 双路径
            page.goto(BASE + f"/#/share/{token_open}")
            try:
                page.wait_for_selector("[data-testid=share-run-btn]", timeout=15000)
            except Exception:
                # 调试辅助：分享页未就绪时打印当前 DOM 状态（错误卡/访问码闸门/loading）
                print("  [调试] share page state:", page.locator("body").inner_text()[:300].replace("\n", " | "))
                raise
            check(
                "分享页未运行时无「导出结果」按钮",
                page.locator("[data-testid=share-export-btn]").count() == 0,
            )
            page.click("[data-testid=share-run-btn]")
            page.wait_for_selector("[data-testid=share-run-result] table tbody tr", timeout=30000)
            page.wait_for_selector("[data-testid=share-export-btn]", timeout=5000)
            check("分享页运行出结果后「导出结果」按钮出现", True)
            page.click("[data-testid=share-export-btn]")
            page.wait_for_selector("[data-testid=share-export-csv]", timeout=5000)
            check("分享页导出下拉两项（CSV/Excel）", page.locator("[data-testid=share-export-xlsx]").is_visible())

            if share_export_ok:
                with page.expect_download(timeout=20000) as dl_info:
                    page.click("[data-testid=share-export-csv]")
                dl = dl_info.value
                check("分享导出 CSV 文件名 share_{prefix}.csv", dl.suggested_filename == f"share_{token_open[:8]}.csv", dl.suggested_filename)
                sraw = open(dl.path(), "rb").read()
                check("分享导出 CSV 带 BOM + 中文数据", sraw.startswith(b"\xef\xbb\xbf") and "张三" in sraw.decode("utf-8-sig"))
                page.wait_for_selector("text=已导出 2 行 CSV", timeout=5000)
                check("分享导出 CSV 成功 toast", True)
                page.click("[data-testid=share-export-btn]")
                page.wait_for_selector("[data-testid=share-export-xlsx]", timeout=5000)
                with page.expect_download(timeout=20000) as dl_info:
                    page.click("[data-testid=share-export-xlsx]")
                dl = dl_info.value
                check("分享导出 xlsx 文件名 + PK 签名",
                      dl.suggested_filename == f"share_{token_open[:8]}.xlsx"
                      and open(dl.path(), "rb").read(4) == b"PK\x03\x04", dl.suggested_filename)
                page.wait_for_selector("text=已导出 2 行 Excel", timeout=5000)
                check("分享导出 xlsx 成功 toast", True)
            else:
                # 菜单已展开：直接点 CSV → 后端 405 → 前端错误 toast
                page.click("[data-testid=share-export-csv]")
                page.wait_for_selector("text=导出失败", timeout=5000)
                check("分享导出后端未合入：错误 toast「导出失败」", True)
                page.click("[data-testid=share-export-btn]")
                page.wait_for_selector("[data-testid=share-export-xlsx]", timeout=5000)
                page.click("[data-testid=share-export-xlsx]")
                page.wait_for_selector("text=导出失败", timeout=5000)
                check("分享导出 xlsx 后端未合入：错误 toast「导出失败」", True)

            # 3d) 带访问码分享：输码 → 运行 → 导出（code query 随请求）
            page.goto(BASE + f"/#/share/{token_coded}")
            try:
                page.wait_for_selector("[data-testid=run30e-code-input]", timeout=15000)
            except Exception:
                print("  [调试] coded share page state:", page.locator("body").inner_text()[:300].replace("\n", " | "))
                print("  [调试] token_coded:", token_coded)
                raise
            page.fill("[data-testid=run30e-code-input]", "run37e")
            page.click("[data-testid=run30e-code-submit]")
            page.wait_for_selector("[data-testid=share-run-btn]", timeout=30000)
            check("带码分享：输码解锁成功", True)
            page.click("[data-testid=share-run-btn]")
            page.wait_for_selector("[data-testid=share-run-result] table tbody tr", timeout=30000)
            page.wait_for_selector("[data-testid=share-export-btn]", timeout=5000)
            page.click("[data-testid=share-export-btn]")
            page.wait_for_selector("[data-testid=share-export-csv]", timeout=5000)
            if share_export_ok:
                with page.expect_download(timeout=20000) as dl_info:
                    page.click("[data-testid=share-export-csv]")
                dl = dl_info.value
                check("带码分享导出 CSV 成功（code 参数随请求）",
                      dl.suggested_filename == f"share_{token_coded[:8]}.csv" and "张三" in open(dl.path(), "rb").read().decode("utf-8-sig"),
                      dl.suggested_filename)
            else:
                page.click("[data-testid=share-export-csv]")
                page.wait_for_selector("text=导出失败", timeout=5000)
                check("带码分享导出（后端未合入）：错误 toast", True)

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
            if flow_id > 0 and token:
                http(f"/api/flows/{flow_id}", "DELETE", token=token)
            if flow_coded_id > 0 and token:
                http(f"/api/flows/{flow_coded_id}", "DELETE", token=token)
        except Exception:
            pass

    total = len(passed) + len(failed)
    print(f"SMOKE_RESULT: {len(passed)}/{total} passed")
    if skipped:
        print("SKIP_A_DEP:", "; ".join(skipped))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
