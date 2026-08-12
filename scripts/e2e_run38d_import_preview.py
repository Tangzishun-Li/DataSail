#!/usr/bin/env python3
"""Run38-D E2E 冒烟：流程导入预览确认（dry-run 校验 → 确认落库 / 取消零副作用）。

自管模式（端口 5310/8060 自起自清，避开并行卡端口段）：全新隔离库 + 后端 +
vite dev 前端（VITE_API_BASE 直连后端）+ O4 首登改密适配。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run38d_import_preview.py

覆盖（验收逐条）：
1) 选文件 → 预览弹窗出现名称/描述/节点数/标签/数据源重映射明细/无警告提示；
2) 取消路径：不落库（flows 计数不变、弹窗关闭）；
3) 带敏感键包：预览弹窗警告完整列表逐条（api_secret/password）；
4) 确认导入：toast 成功（保留 warnings 摘要）+ 列表出现新流程；
5) 非法文件（非 JSON）：沿用 toast.error，不弹确认框、不落库；
6) 全程 0 JS error；结束清理（进程/隔离库/流程）。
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
BASE = "http://127.0.0.1:8060"
API = "http://127.0.0.1:5310"
PORTS = (5310, 8060)

PASSWORD = "admin123"
JWT_SECRET = "run38d-secret-0123456789abcdef"
PREFIX = "run38d源流程"
PREFIX_SENS = "run38d带敏感"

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
    b_log = open(f"/tmp/run38d-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5310", "--log-level", "warning"],
        cwd=ROOT / "backend", env=env, stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = API
    f_log = open(f"/tmp/run38d-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8060", "--strictPort"],
        cwd=ROOT / "frontend", env=fenv, stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出：{open(f'/tmp/run38d-backend-{os.getpid()}.log').read()[-800:]}")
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
    db_path = Path(f"/tmp/datasail_run38d_{stamp}.db")
    ext_path = Path(f"/tmp/datasail_run38d_ext_{stamp}.db")
    procs: list[subprocess.Popen] = []
    token = ""
    src_flow_id = -1
    imported_ids: list[int] = []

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

        # ---------- 1) API 预置：外部库 + 数据源 + 源流程（sql_source→ds）→ 导出合法包 ----------
        conn = sqlite3.connect(ext_path)
        conn.executescript("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT); INSERT INTO t VALUES (1,'a'),(2,'b');")
        conn.commit()
        conn.close()
        st, ds = http("/api/datasources", "POST",
                      {"name": "run38d外部库", "db_type": "sqlite", "options": {"path": str(ext_path)}}, token)
        check("API 建数据源 201", st == 201 and ds.get("id"), str(st))
        ds_id = ds["id"]

        dsl_ok = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "查", "config": {"datasource_id": ds_id, "sql": "SELECT id, name FROM t", "params": {}}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, f = http("/api/flows", "POST",
                     {"name": PREFIX, "description": "来源流程", "dsl": dsl_ok, "tags": ["迁移", "冒烟"]}, token)
        check("API 建源流程 201", st == 201 and f.get("id"), str(st))
        src_flow_id = f["id"]
        st, pkg = http(f"/api/flows/{src_flow_id}/export", token=token)
        check("API 导出合法流程包", st == 200 and pkg.get("format") == "datasail-flow", str(st))
        pkg_path = Path(f"/tmp/run38d_pkg_{stamp}.json")
        pkg_path.write_text(json.dumps(pkg, ensure_ascii=False), encoding="utf-8")

        # 带敏感键包（api_secret/password → 预览警告逐条）——直接构造不落库
        dsl_sens = json.loads(json.dumps(dsl_ok))
        dsl_sens["nodes"].append({
            "id": "n3", "type": "script", "label": "脚本",
            "config": {"expressions": [], "api_secret": "sk-123456", "password": "hunter2"},
        })
        dsl_sens["edges"].append({"id": "e2", "source": "n2", "target": "n3"})
        sens_path = Path(f"/tmp/run38d_sens_{stamp}.json")
        sens_path.write_text(json.dumps(
            {"format": "datasail-flow", "flow": {"name": PREFIX_SENS, "description": "", "dsl": dsl_sens}},
            ensure_ascii=False), encoding="utf-8")

        # 非法文件（非 JSON → 422 → toast.error 不弹框）
        bad_path = Path(f"/tmp/run38d_bad_{stamp}.json")
        bad_path.write_text("not json {", encoding="utf-8")

        def flow_count() -> int:
            _, items = http("/api/flows", token=token)
            return len(items)

        def import_via_ui(page, path: str):
            page.set_input_files("input[type=file]", path)
            page.wait_for_selector("[data-testid=import-preview-modal]", timeout=15000)

        # ---------- 2) UI 冒烟 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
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
            page.goto(BASE + "/#/flows")
            page.wait_for_selector("h1:has-text('流程')", timeout=10000)
            page.wait_for_timeout(800)
            check("初始流程数 = 1（仅源流程）", flow_count() == 1, str(flow_count()))

            # 2a) 合法包预览：名称（源流程已存在 → 重名后缀预测）/节点数/描述/标签/重映射明细/无警告
            import_via_ui(page, str(pkg_path))
            check("预览弹窗出现", True)
            pv_name = page.locator("[data-testid=import-preview-name]").inner_text()
            check("预览名称 = 源流程（导入）（重名后缀预测）", pv_name == f"{PREFIX}（导入）", pv_name)
            check("预览节点数 = 2",
                  page.locator("[data-testid=import-preview-node-count]").inner_text() == "2",
                  page.locator("[data-testid=import-preview-node-count]").inner_text())
            check("预览描述 = 来源流程",
                  "来源流程" in page.locator("[data-testid=import-preview-desc]").inner_text())
            tags = page.locator("[data-testid=import-preview-tags] span").all_inner_texts()
            check("预览标签 chips（迁移/冒烟）", "迁移" in tags and "冒烟" in tags, str(tags))
            remaps = page.locator("[data-testid=import-preview-remaps]").inner_text()
            check("预览数据源重映射明细（保留 run38d外部库）", "run38d外部库" in remaps, remaps.replace("\n", " | ")[:120])
            check("预览无警告提示条", page.locator("[data-testid=import-preview-no-warnings]").is_visible())

            # 2b) 取消路径：零副作用
            page.click("[data-testid=import-preview-cancel]")
            page.wait_for_selector("[data-testid=import-preview-modal]", state="detached", timeout=5000)
            check("取消后弹窗关闭", True)
            check("取消后流程数不变（零副作用）", flow_count() == 1, str(flow_count()))

            # 2c) 敏感包预览：警告完整列表逐条 → 确认导入 → toast + 列表出现新流程
            import_via_ui(page, str(sens_path))
            warn_items = page.locator("[data-testid=import-preview-warnings] li").all_inner_texts()
            check("预览警告列表 2 条（api_secret/password）",
                  len(warn_items) == 2 and any("api_secret" in w for w in warn_items) and any("password" in w for w in warn_items),
                  str(warn_items))
            page.click("[data-testid=import-preview-confirm]")
            page.wait_for_selector("text=导入成功：run38d带敏感", timeout=15000)
            toast_text = page.locator("text=导入成功：run38d带敏感").inner_text()
            check("成功 toast 保留 warnings 摘要（2 项需注意）", "2 项需注意" in toast_text, toast_text)
            page.wait_for_selector("[data-testid=import-preview-modal]", state="detached", timeout=5000)
            page.wait_for_timeout(800)
            check("确认导入后流程数 = 2", flow_count() == 2, str(flow_count()))
            _, flows = http("/api/flows", token=token)
            imported = [x for x in flows if x["name"] == PREFIX_SENS]
            check("列表出现新流程 run38d带敏感", len(imported) == 1, str(imported))
            imported_ids = [x["id"] for x in imported]
            page.reload()
            page.wait_for_selector("h1:has-text('流程')", timeout=10000)
            page.wait_for_timeout(800)
            check("UI 列表可见新流程行",
                  page.locator(f"body >> text={PREFIX_SENS}").count() >= 1)

            # 2d) 非法文件：toast.error 不弹确认框、不落库
            page.set_input_files("input[type=file]", str(bad_path))
            page.wait_for_selector("text=导入失败", timeout=15000)
            page.wait_for_timeout(500)
            check("非法文件不弹预览框", page.locator("[data-testid=import-preview-modal]").count() == 0)
            check("非法文件不落库", flow_count() == 2, str(flow_count()))

            browser.close()

        check("全程 0 JS 错误（console）", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 页面异常（pageerror）", len(page_errors) == 0, "; ".join(page_errors[:3]))
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check(f"主流程异常: {exc}", False)
    finally:
        _stop_servers(procs)
        for f in (db_path, db_path.with_suffix(".db-wal"), db_path.with_suffix(".db-shm"),
                  ext_path, ext_path.with_suffix(".db-wal"), ext_path.with_suffix(".db-shm")):
            try:
                f.unlink()
            except OSError:
                pass
        try:
            if token:
                for fid in imported_ids + ([src_flow_id] if src_flow_id > 0 else []):
                    http(f"/api/flows/{fid}", "DELETE", token=token)
        except Exception:
            pass

    total = len(passed) + len(failed)
    print(f"SMOKE_RESULT: {len(passed)}/{total} passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
