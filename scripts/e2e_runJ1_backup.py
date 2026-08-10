#!/usr/bin/env python3
"""J1 E2E 冒烟：设置页 全量备份导出 → 清库恢复 → 流程可打开

覆盖（对应验收「设置页入口→导出→(清空或新库)→导入→流程可打开」）：
1) 预置 带密码数据源 + SQL 流程（发布 v1）+ 定时任务 → 设置页「数据备份」→ 导出 JSON 备份（下载文件，
   format=datasail-backup、无明文密码）；
2) 停后端 → 删除元数据库（模拟换机/事故）→ 重启（全新实例，同一 Fernet 密钥）→ 选备份文件 →
   dry_run 预览「将新建 1 流程 / 1 数据源 / 1 定时任务」；
3) 确认恢复 → toast「恢复完成：新建 1 流程 / 1 数据源 / 1 定时任务」；
4) 恢复的流程可打开：编辑器加载成功（流程名可见、0 JS error）→ API 试运行 200 且返回数据行
   （数据源引用已重映射、连接可用）；
5) 结束清理（停服务、删临时库）。

用法:
  python3 scripts/e2e_runJ1_backup.py [front_port] [back_port]
前置: 本分支代码；脚本自行拉起后端 uvicorn + 前端 vite dev（--host 127.0.0.1）。
"""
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

FRONT_PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5175
BACK_PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8013
FRONT = f"http://127.0.0.1:{FRONT_PORT}"
API = f"http://127.0.0.1:{BACK_PORT}"

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
# 主仓 .venv（worktree 无独立 venv，约定统一用主仓解释器）
VENV_PY = ROOT / ".venv" / "bin" / "python3"
if not VENV_PY.exists():
    VENV_PY = ROOT.parent.parent / ".venv" / "bin" / "python3"
META_DB = Path(f"/tmp/datasail_j1_smoke_{BACK_PORT}.db")
EXT_DB = Path(f"/tmp/datasail_j1_smoke_ext_{BACK_PORT}.db")
BACKUP_FILE = Path(f"/tmp/datasail_j1_smoke_backup_{BACK_PORT}.json")

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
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
        return e.code, json.loads(e.read() or b"null")


def wait_api(path: str, timeout: int = 240) -> bool:
    """等待后端就绪（登录接口可达）。机器满载时 uvicorn 冷启动可能超过 2 分钟。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            req = urllib.request.Request(API + path)
            with urllib.request.urlopen(req, timeout=2) as r:
                return r.status == 200
        except Exception:
            time.sleep(2)
    return False


def wait_front(timeout: int = 180) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(FRONT, timeout=2) as r:
                return r.status == 200
        except Exception:
            time.sleep(2)
    return False


def start_backend(env_extra: dict | None = None) -> subprocess.Popen:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.update(
        {
            "DATASAIL_DATABASE_URL": f"sqlite:///{META_DB}",
            "DATASAIL_JWT_SECRET": "j1-smoke-secret-0123456789abcdef",
            "DATASAIL_LOG_DIR": "/tmp/datasail_j1_smoke_logs",
        }
    )
    if env_extra:
        env.update(env_extra)
    return subprocess.Popen(
        [str(VENV_PY), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(BACK_PORT)],
        cwd=str(BACKEND),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def start_front() -> subprocess.Popen:
    env = dict(os.environ)
    # 前端 /api 代理必须指向本次冒烟的后端端口（默认 8000 会打到别的实例）
    env["VITE_PROXY_TARGET"] = f"http://127.0.0.1:{BACK_PORT}"
    return subprocess.Popen(
        ["npx", "vite", "--host", "127.0.0.1", "--port", str(FRONT_PORT)],
        cwd=str(FRONTEND),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def login() -> str:
    st, r = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    assert st == 200, r
    return r["access_token"]


def ui_login(page) -> None:
    """UI 登录（API 登录只给脚本用，浏览器会话需走登录页拿 localStorage token）。"""
    page.goto(f"{FRONT}/#/login", wait_until="domcontentloaded")
    page.locator('input[autocomplete="username"]').fill("admin")
    page.locator('input[type="password"]').fill("admin123")
    page.get_by_role("button", name="登录").click()
    page.wait_for_url("**/#/dashboard", timeout=30000)
    page.wait_for_timeout(500)


def seed(token: str) -> dict:
    """预置：外部库 + 带密码数据源 + SQL 流程（发布 v1）+ 定时任务。"""
    conn = sqlite3.connect(EXT_DB)
    conn.executescript("CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY, name TEXT); INSERT OR IGNORE INTO t VALUES (1, '甲'), (2, '乙');")
    conn.commit()
    conn.close()

    st, ds = api("/api/datasources", "POST", {
        "name": "示例库", "db_type": "sqlite",
        "options": {"path": str(EXT_DB)}, "password": "s3cret-pw",
    }, token)
    assert st == 201, ds
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查数据", "config": {"datasource_id": ds["id"], "sql": "SELECT id, name FROM t", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        "field_notes": {"name": "姓名"},
    }
    st, f = api("/api/flows", "POST", {"name": "销售报表", "description": "J1 冒烟", "dsl": dsl}, token)
    assert st == 201, f
    st, _ = api(f"/api/flows/{f['id']}/publish", "POST", token=token)
    assert st == 200
    st, _ = api("/api/schedules", "POST", {
        "name": "每日任务", "flow_id": f["id"], "version": "v1", "cron": "0 9 * * *", "enabled": True,
    }, token)
    assert st == 201
    return {"flow_id": f["id"], "ds_id": ds["id"], "flow_name": f["name"]}


def main():
    print(f"[J1 冒烟] front={FRONT} api={API} meta_db={META_DB}")

    # ---------- 0) 启动服务（实例 A） ----------
    for p in (META_DB, EXT_DB, BACKUP_FILE):
        if p.exists():
            p.unlink()
    backend = start_backend()
    front = start_front()

    errors: list[str] = []

    try:
        assert wait_api("/api/health"), "后端未就绪"
        assert wait_front(), "前端未就绪"
        print("[J1 冒烟] 服务已就绪（实例 A）")

        # ---------- 1) 预置 + UI 导出 ----------
        token = login()
        seeded = seed(token)

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
            # 后端重启窗口内的瞬时 5xx（vite 代理 502/503/504）属环境抖动，前端 GET 会重试恢复；
            # 过滤掉这类资源加载失败，其余 console error 与 pageerror 一律计错
            page.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" and "Failed to load resource" not in m.text else None)

            ui_login(page)
            page.goto(f"{FRONT}/#/settings", wait_until="networkidle")
            # INTEG-H5 适配：设置页左分组导航（H5 落地），「数据备份」同时出现在导航项与卡内；
            # 取首个 button（左侧导航项，名称含 hint）进入备份卡
            page.locator("button", has_text="数据备份").first.click()
            page.wait_for_timeout(300)

            with page.expect_download() as dl_info:
                page.get_by_text("导出 JSON 备份", exact=True).click()
            dl = dl_info.value
            dl.save_as(str(BACKUP_FILE))
            check("设置页导出按钮触发下载", BACKUP_FILE.exists(), dl.suggested_filename)

            payload = json.loads(BACKUP_FILE.read_text(encoding="utf-8"))
            check("备份文件 format=datasail-backup", payload.get("format") == "datasail-backup")
            check("备份含 1 流程", len(payload.get("flows", [])) == 1)
            check("备份含 1 数据源", len(payload.get("datasources", [])) == 1)
            check("备份含 1 定时任务", len(payload.get("schedules", [])) == 1)
            check("备份无明文密码", "s3cret-pw" not in BACKUP_FILE.read_text(encoding="utf-8"))
            check("备份数据源带密文", bool(payload["datasources"][0].get("password_encrypted")))
            check("备份流程含版本历史", payload["flows"][0]["versions"][0]["version"] == "v1")

            # ---------- 2) 清库重启（实例 B = 事故后全新实例） ----------
            print("[J1 冒烟] 停止实例 A → 清空元数据库 → 重启（全新实例）")
            backend.terminate()
            try:
                backend.wait(timeout=15)
            except subprocess.TimeoutExpired:
                backend.kill()  # 极端负载下 SIGTERM 可能卡住，兜底强杀
                backend.wait(timeout=10)
            if META_DB.exists():
                META_DB.unlink()
            # 注意：backend/.secret_key（Fernet 密钥）保留 —— 同实例恢复即用的前提
            backend = start_backend()
            assert wait_api("/api/health"), "后端重启未就绪"
            token = login()  # 全新实例重新登录（默认管理员）

            # ---------- 3) UI 导入：选文件 → dry_run 预览 → 确认恢复 ----------
            ui_login(page)  # 全新实例：账号重建，需重新登录
            page.goto(f"{FRONT}/#/settings", wait_until="networkidle")
            # INTEG-H5 适配：设置页左分组导航（H5 落地），「数据备份」同时出现在导航项与卡内；
            # 取首个 button（左侧导航项，名称含 hint）进入备份卡
            page.locator("button", has_text="数据备份").first.click()
            page.wait_for_timeout(300)
            page.locator('input[type="file"]').set_input_files(str(BACKUP_FILE))

            preview_box = page.get_by_text("导入预览")
            preview_box.wait_for(timeout=30000)
            preview_text = page.locator("div.rounded.border").filter(has_text="导入预览").first.text_content() or ""
            check("dry_run 预览：将新建 1 流程 / 1 数据源 / 1 定时任务",
                  "将新建 1 流程 / 1 数据源 / 1 定时任务" in preview_text.replace("\u3000", " ").replace("\n", ""),
                  preview_text.strip()[:80])

            page.get_by_text("确认恢复", exact=True).click()
            page.get_by_text("恢复完成：新建 1 流程 / 1 数据源 / 1 定时任务").wait_for(timeout=30000)
            check("确认恢复后 toast 显示新建统计", True)

            # ---------- 4) 恢复的流程可打开 + 可运行 ----------
            st, flows = api("/api/flows", token=token)
            assert st == 200
            restored = [f for f in flows if f["name"] == "销售报表"]
            check("恢复后流程存在", len(restored) == 1)
            flow_id = restored[0]["id"]

            st, dsl = api(f"/api/flows/{flow_id}/dsl", token=token)
            new_ds_ref = dsl["nodes"][0]["config"]["datasource_id"]
            st, ds_list = api("/api/datasources", token=token)
            check("DSL 数据源引用已重映射", new_ds_ref == ds_list[0]["id"], f"ref={new_ds_ref}")

            st, dbg = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token=token)
            check("恢复后试运行 200 且返回 2 行", st == 200 and len(dbg.get("output", {}).get("records", [])) == 2,
                  f"st={st} rows={len(dbg.get('output', {}).get('records', []))}")

            page.goto(f"{FRONT}/#/flows/{flow_id}", wait_until="networkidle")
            name_input = page.locator('input[title="点击修改流程名称"]')
            name_input.wait_for(timeout=30000)
            # 流程名异步加载（详情请求；GET 失败会指数退避重试一次），等值落定再断言，避免竞态
            page.wait_for_function(
                "() => { const el = document.querySelector('input[title=\"点击修改流程名称\"]'); return el && el.value.length > 0 }",
                timeout=30000,
            )
            check("恢复的流程在编辑器中可打开（流程名可见）", name_input.input_value() == "销售报表")

            # 版本历史也恢复（发布标签 v1）
            check("编辑器显示已发布 v1", page.get_by_text("已发布 · v1").first.is_visible())

            browser.close()

        check("全程 0 JS error", not errors, "; ".join(errors[:3]))
    finally:
        # ---------- 5) 清理 ----------
        for proc, name in ((backend, "backend"), (front, "front")):
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()  # 极端负载下 SIGTERM 可能卡住，兜底强杀
                    proc.wait(timeout=10)
            except Exception:
                pass
            print(f"[J1 冒烟] {name} 已停止")
        for p in (META_DB, EXT_DB, BACKUP_FILE):
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass
        print(f"[J1 冒烟] 清理完成（backend/front 已停，临时库已删）")

    print(f"\n[J1 冒烟] PASS {len(passed)} / FAIL {len(failed)}")
    for name in failed:
        print(f"  FAILED: {name}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
