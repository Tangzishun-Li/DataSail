"""U2 同流程并发互斥 — 真实 HTTP 双击冒烟（自建专用流程、结束清理）。

与 pytest（tests/test_u2_flow_mutex.py）互补：以真实 uvicorn 服务 + 并发 HTTP
请求模拟「试运行双击」，断言一 200 一 409、结束后可再跑、拒绝不落库。

模拟「试运行双击」：同一流程两个并发 debug-run 请求 → 一个 200 一个 409；
结束后第三个请求 → 200（锁已释放）。另验证占用拒绝不产生运行记录。

自启动独立 uvicorn（隔离元数据库 + 隔离外部 SQLite 库），结束后清理。
用法：/Users/litz/codespace/DataSail/.venv/bin/python3 /tmp/u2_smoke.py
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

API = "http://127.0.0.1:8931"
BACKEND_DIR = "/Users/litz/codespace/DataSail/.worktrees/t_d776d561/backend"
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

checks = []


def check(name, cond, extra=""):
    checks.append((name, bool(cond), extra))
    print(f"  {'PASS' if cond else 'FAIL'} {name} {extra}")


def req(method, path, body=None, token=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(API + path, data=data, method=method)
    r.add_header("Content-Type", "application/json")
    if token:
        r.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {}


def wait_ready(proc, token_holder):
    for _ in range(60):
        try:
            st, _ = req("POST", "/api/auth/login", {"username": "admin", "password": "admin123"})
            if st == 200:
                return
        except Exception:
            pass
        time.sleep(0.5)
    proc.kill()
    raise SystemExit("server not ready")


def main():
    tmp = tempfile.mkdtemp(prefix="u2smoke-")
    ext_db = os.path.join(tmp, "ext.db")
    meta_db = os.path.join(tmp, "meta.db")
    conn = sqlite3.connect(ext_db)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.execute("INSERT INTO t VALUES (1)")
    conn.commit()
    conn.close()

    env = dict(os.environ)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{meta_db}"
    env["DATASAIL_JWT_SECRET"] = "u2smoke"
    env.pop("PYTHONPATH", None)
    proc = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--port", "8931", "--log-level", "warning"],
        cwd=BACKEND_DIR, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        wait_ready(proc, None)
        st, body = req("POST", "/api/auth/login", {"username": "admin", "password": "admin123"})
        assert st == 200, body
        token = body["access_token"]

        # 数据源 + 慢流程（30 万行递归 CTE，单次执行 ~0.3-1s，保证两请求真正重叠）
        st, _ = req("POST", "/api/datasources",
                    {"name": "库", "db_type": "sqlite", "options": {"path": ext_db}}, token=token)
        assert st == 201, st
        dsl = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "慢查", "config": {
                    "datasource_id": 1,
                    "sql": "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM cnt WHERE x < 300000) SELECT x FROM cnt",
                    "params": {},
                }},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, body = req("POST", "/api/flows", {"name": "双击冒烟", "dsl": dsl}, token=token)
        assert st == 201, (st, body)
        flow_id = body["id"]

        # 双击：两个并发 debug-run
        results = []
        barrier = threading.Barrier(2)

        def fire():
            barrier.wait()
            results.append(req("POST", f"/api/flows/{flow_id}/debug-run", {"params": {}}, token=token))

        t1, t2 = threading.Thread(target=fire), threading.Thread(target=fire)
        t1.start(); t2.start(); t1.join(); t2.join()
        codes = sorted(r[0] for r in results)
        check("双击并发 → 一 200 一 409", codes == [200, 409], f"codes={codes}")
        busy = [r for r in results if r[0] == 409]
        if busy:
            check("409 detail 中文提示", "正在运行" in busy[0][1].get("detail", ""), str(busy[0][1])[:80])

        # 结束后第三个请求 → 200（锁已释放）
        st, body = req("POST", f"/api/flows/{flow_id}/debug-run", {"params": {}}, token=token)
        check("结束后再跑 → 200", st == 200, f"st={st}")

        # 运行记录：双击两个并发请求只落 1 条（被拒的不落库）+ 第三个 1 条 = 2
        st, body = req("GET", f"/api/runs?flow_id={flow_id}&source=debug", token=token)
        check("运行历史共 2 条（拒绝不落库）", st == 200 and body.get("total") == 2, f"total={body.get('total')}")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        for f in (ext_db, meta_db):
            for suffix in ("", "-shm", "-wal"):
                try:
                    os.remove(f + suffix)
                except OSError:
                    pass
        try:
            os.rmdir(tmp)
        except OSError:
            pass

    failed = [c for c in checks if not c[1]]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} 断言通过")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
