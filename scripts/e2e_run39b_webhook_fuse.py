#!/usr/bin/env python3
"""Run39-B E2E 冒烟：Webhook 连续失败自动停用熔断全链路（全新隔离库，后端自管）。

覆盖（验收标准逐条）：
1) 全新库首登：admin/admin123 → must_change_password=true → POST /api/me/password
   改密清标志（O4 首登改密适配，继续主流程）；
2) API 构造必失败流程（SQL 引用不存在数据源 999）+ 发布 + 生成 Webhook；
3) 本地 404 mock 目标（必失败流程即「持续报错的上游」）触发 10 次（=默认阈值
   WEBHOOK_AUTO_DISABLE_THRESHOLD=10）：
   - 第 1~9 次：响应 400（投递失败），GET /webhook 显示 enabled=true、
     consecutive_failures=1..9（未达阈值不停用）；
   - 第 10 次：响应 400 + GET /webhook enabled=false / consecutive_failures=10；
   - 审计 action=webhook_auto_disable（detail 含 threshold=10）；
   - 站内通知 kind=webhook_auto_disabled（文案「连续失败 10 次…阈值 10…重新生成」）；
4) 停用后再次触发 → 404「Webhook 不存在或已停用」（不再白跑重试）；
5) 手动恢复：重新生成 Webhook → enabled=true / consecutive_failures=0；
6) 结束清理端口 5313 与临时隔离库。

用法（双模式）：
- 自管模式（默认，无参数）：脚本自行启动全新隔离库后端（uvicorn :5313），
  健康检查就绪后跑冒烟，结束自动清理；端口 5313 被占用时退出码 2（不自杀他人进程）；
- 外部模式：传入 [base_url] [api_url] [meta_db]，由 INTEG 驱动脚本接管服务生命周期。

前置: /Users/litz/codespace/DataSail/.venv/bin/python3（后端依赖）。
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

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5313"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5313"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run39b_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5313 与隔离库）

NEW_PWD = "Run39bPass2026"
JWT_SECRET = "run39b-secret-0123456789abcdef"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  ok: " if ok else "  FAIL: ") + name + (f"  {extra}" if extra else ""))


def api(path: str, method: str = "GET", body=None, token: str | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    # 60s：单次失败触发含 1s/5s/30s 退避 ≈37s，普通调用毫秒级，统一放宽无副作用
    try:
        with urllib.request.urlopen(req, data, timeout=60) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def port_busy(port: int) -> bool:
    out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
    return bool(out.stdout.strip())


def _start_backend() -> subprocess.Popen:
    log_path = f"/tmp/datasail_run39b_{int(time.time())}.log"
    b_log = open(log_path, "w")
    print(f"  backend log: {log_path}")
    env = dict(os.environ)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{META_DB}"
    env["DATASAIL_JWT_SECRET"] = JWT_SECRET
    return subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5313", "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"),
        env=env, stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )


def _wait_ready(timeout: float = 30) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status, body = api("/api/health")
            if status == 200:
                return
        except Exception:
            pass
        time.sleep(0.5)
    raise RuntimeError("backend 未在超时内就绪")


def _login(username: str = "admin", password: str = "admin123") -> str:
    status, body = api("/api/auth/login", "POST", {"username": username, "password": password})
    assert status == 200, f"login failed: {status} {body}"
    # O4 首登改密：清标志后继续
    if body.get("must_change_password"):
        s2, b2 = api("/api/me/password", "POST", {"old_password": password, "new_password": NEW_PWD}, token=body["access_token"])
        assert s2 == 200, f"change password failed: {s2} {b2}"
        status, body = api("/api/auth/login", "POST", {"username": username, "password": NEW_PWD})
        assert status == 200
    return body["access_token"]


def _webhook_info(token: str, flow_id: int) -> dict:
    status, body = api(f"/api/flows/{flow_id}/webhook", token=token)
    assert status == 200, f"webhook info failed: {status} {body}"
    return body


def main() -> int:
    backend: subprocess.Popen | None = None
    try:
        if SELF_MANAGED:
            if port_busy(5313):
                print("端口 5313 被占用，退出（不自杀他人进程）")
                return 2
            backend = _start_backend()
            _wait_ready()
        token = _login()
        print("登录 ok（O4 首登改密适配）")

        # 必失败流程（本地 404 mock 目标：数据源 999 持续报错）
        dsl = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "查",
                 "config": {"datasource_id": 999, "sql": "SELECT 1 AS x", "params": {}}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        status, body = api("/api/flows", "POST", {"name": "Run39B熔断流程", "dsl": dsl}, token=token)
        assert status == 201, f"flow create failed: {status} {body}"
        flow_id = body["id"]
        status, body = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
        assert status == 200, f"publish failed: {status} {body}"
        status, body = api(f"/api/flows/{flow_id}/webhook", "POST", token=token)
        assert status == 200, f"webhook create failed: {status} {body}"
        url = body["url"]
        print(f"flow_id={flow_id} webhook 已生成")

        # 前 9 次失败：计数累积 1..9，不停用（每次触发含 1s/5s/30s 退避 ≈37s）
        for n in range(1, 10):
            status, rbody = api(url, "POST", {})
            check(f"第 {n} 次触发响应 400", status == 400, f"status={status}")
            info = _webhook_info(token, flow_id)
            check(f"第 {n} 次后 enabled=true", info["enabled"] is True)
            check(f"第 {n} 次后 consecutive_failures={n}", info["consecutive_failures"] == n,
                  f"实际={info['consecutive_failures']}")

        # 第 10 次（=阈值）：自动停用
        status, rbody = api(url, "POST", {})
        check("第 10 次触发响应 400", status == 400, f"status={status}")
        info = _webhook_info(token, flow_id)
        check("熔断后 enabled=false", info["enabled"] is False)
        check("熔断后 consecutive_failures=10", info["consecutive_failures"] == 10,
              f"实际={info['consecutive_failures']}")

        # 审计
        status, abody = api("/api/admin/audit-logs?action=webhook_auto_disable", token=token)
        audits = [a for a in abody.get("items", []) if a["detail"].get("flow_id") == flow_id]
        check("审计 webhook_auto_disable 落库", status == 200 and len(audits) == 1, f"count={len(audits)}")
        if audits:
            d = audits[0]["detail"]
            check("审计 detail 含 threshold=10/计数=10",
                  d.get("threshold") == 10 and d.get("consecutive_failures") == 10,
                  f"detail={d}")

        # 站内通知
        status, nbody = api("/api/notifications?kind=webhook_auto_disabled", token=token)
        notices = [n for n in nbody.get("items", []) if n["flow_id"] == flow_id]
        check("通知 kind=webhook_auto_disabled 落库", status == 200 and len(notices) == 1, f"count={len(notices)}")
        if notices:
            b = notices[0]["body"]
            check("通知文案含次数/阈值/恢复方式",
                  "连续失败 10 次" in b and "阈值 10" in b and "重新生成" in b, f"body={b[:80]}")

        # 停用后触发 → 404（不再白跑重试）
        status, rbody = api(url, "POST", {})
        check("停用后触发 404（不存在或已停用）", status == 404, f"status={status}")

        # 手动恢复：重新生成 → 启用 + 计数 0
        status, body = api(f"/api/flows/{flow_id}/webhook", "POST", token=token)
        check("重新生成 Webhook", status == 200)
        info = _webhook_info(token, flow_id)
        check("恢复后 enabled=true / 计数 0", info["enabled"] is True and info["consecutive_failures"] == 0,
              f"实际={info['consecutive_failures']}")

        print(f"\nRun39-B E2E: {len(passed)}/{len(passed) + len(failed)} 通过")
        if failed:
            print("失败项:", failed)
            return 1
        return 0
    finally:
        if backend is not None:
            try:
                os.killpg(os.getpgid(backend.pid), signal.SIGTERM)
                backend.wait(timeout=10)
            except Exception:
                pass
        if SELF_MANAGED and os.path.exists(META_DB):
            os.remove(META_DB)
            for suffix in ("-wal", "-shm"):
                p = META_DB + suffix
                if os.path.exists(p):
                    os.remove(p)


if __name__ == "__main__":
    sys.exit(main())
