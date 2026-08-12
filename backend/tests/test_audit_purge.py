"""Run36-D 审计日志手动清理（DELETE /api/admin/audit-logs）集成测试。

覆盖：
- 按时间删（before/after，日期串含边界语义与列表接口一致）；
- 按用户删（关联用户精确匹配 + 匿名条目 detail 兜底）；
- 组合条件（action + before AND 叠加）；
- 无条件拒绝 422（防误清空）；无效时间 422；空时间窗口 422；
- 自审落库：audit_purge 记录 deleted 与生效条件（操作者/IP/资源类型）；
  条件覆盖全表时自审行仍保留（删除先于自审写入）；
- deleted=0 也留痕（手动操作低频显式行为，区别于 scheduler 空转）；
- 导出不受影响：清理后 export 行数与剩余集合一致；
- 权限：未登录 401 / 普通用户 403；
- 隔离库：每测试独立 tmp_path 元数据库。
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（init_db 自动建默认管理员）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


def _login(client, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _admin_token(client) -> str:
    return _login(client, "admin", "admin123")


def _purge(client, token: str, **params) -> tuple[int, dict]:
    qs = "&".join(f"{k}={v}" for k, v in params.items() if v)
    r = client.delete(f"/api/admin/audit-logs?{qs}" if qs else "/api/admin/audit-logs", headers=_auth(token))
    try:
        body = r.json()
    except ValueError:
        body = {}
    return r.status_code, body


def _list(client, token: str, **params) -> dict:
    qs = "&".join(f"{k}={v}" for k, v in params.items() if v)
    r = client.get(f"/api/admin/audit-logs?{qs}" if qs else "/api/admin/audit-logs", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _seed_audit(client, *created_ats, action="purge_seed", resource_type="auth", user_id=None, username="admin"):
    """直插审计行（显式 created_at，naive UTC），返回插入的 id 列表。

    默认 action=purge_seed（真实操作不会产生），让纯时间测试不误伤登录留痕。
    """
    from app import db as db_module
    from app.models import AuditLog

    ids = []
    db = db_module.SessionLocal()
    try:
        for ts in created_ats:
            row = AuditLog(
                user_id=user_id,
                action=action,
                resource_type=resource_type,
                detail={"username": username, "seed": ts.isoformat()},
                ip="127.0.0.1",
                created_at=ts,
            )
            db.add(row)
            db.flush()
            ids.append(row.id)
        db.commit()
    finally:
        db.close()
    return ids


def _remaining_seeds(client, token: str) -> set[str]:
    """剩余种子行的 detail.seed 标记集合（按内容断言，避免 SQLite 删 max-id 后 rowid 复用干扰）。"""
    return {
        i["detail"].get("seed")
        for i in _list(client, token, page_size=100)["items"]
        if isinstance(i["detail"], dict) and i["detail"].get("seed")
    }


# ============ 按时间删 ============

def test_purge_by_before_date_boundary(client):
    """before=YYYY-MM-DD 删除该天 23:59:59 及之前的记录；之后的保留。"""
    token = _admin_token(client)
    base = datetime(2026, 8, 1, 12, 0, 0)
    seeds = _seed_audit(client, base, base + timedelta(days=6), base + timedelta(days=9))
    # mid = 08-07 12:00，late = 08-10 12:00；admin 登录留痕时间为「现在」

    st, body = _purge(client, token, before="2026-08-06")
    assert st == 200, body
    assert body["deleted"] == 1  # 仅 08-01（≤ 08-06 23:59:59）；08-07/08-10/登录留痕保留

    remaining = _remaining_seeds(client, token)
    assert "2026-08-01T12:00:00" not in remaining
    assert "2026-08-07T12:00:00" in remaining and "2026-08-10T12:00:00" in remaining


def test_purge_by_after_date_boundary(client):
    """after=YYYY-MM-DD 删除该天 00:00:00 及之后的记录；之前的保留。

    deleted 精确断言：窗口内只有 08-10 种子 + admin 登录留痕（时间为现在，≥ after）。
    """
    token = _admin_token(client)
    base = datetime(2026, 8, 1, 12, 0, 0)
    _seed_audit(client, base, base + timedelta(days=6), base + timedelta(days=9))

    st, body = _purge(client, token, after="2026-08-09")
    assert st == 200, body
    assert body["deleted"] == 2  # 08-10 种子 + admin 登录留痕（现在 ≥ 08-09 00:00:00）

    remaining = _remaining_seeds(client, token)
    assert "2026-08-10T12:00:00" not in remaining
    assert "2026-08-01T12:00:00" in remaining and "2026-08-07T12:00:00" in remaining


def test_purge_iso_time_precision(client):
    """ISO 时间串按秒精确；after 含边界（整点仍命中）。"""
    token = _admin_token(client)
    base = datetime(2026, 8, 5, 12, 0, 0)
    _seed_audit(client, base - timedelta(hours=1), base, base + timedelta(hours=1))

    st, body = _purge(client, token, after="2026-08-05T12:00:00")
    assert st == 200, body
    # 12:00:00 整点含边界命中 + 13:00:00 + admin 登录留痕（现在）
    assert body["deleted"] == 3

    remaining = _remaining_seeds(client, token)
    assert "2026-08-05T11:00:00" in remaining  # 11:00:00 在窗口外保留
    assert "2026-08-05T12:00:00" not in remaining
    assert "2026-08-05T13:00:00" not in remaining


# ============ 按用户删 ============

def test_purge_by_user_matches_actor_only(client):
    """user= 精确匹配操作者：alice 的登录留痕被删；admin 创建的 alice 记录（操作者是 admin）保留。"""
    token = _admin_token(client)
    r = client.post("/api/users", json={"username": "alice", "password": "pass123456"}, headers=_auth(token))
    alice_id = r.json()["id"]
    t2 = _login(client, "alice", "pass123456")  # alice 的登录留痕（user_id=alice）

    st, body = _purge(client, token, user="alice")
    assert st == 200, body
    assert body["deleted"] == 1  # 仅 alice 登录留痕；create user 记录的操作者是 admin

    items = _list(client, token, page_size=100)["items"]
    assert all(i["username"] == "admin" for i in items if i["action"] != "audit_purge")
    # create user 记录仍在（user_id=admin，detail 里的 alice 不触发 detail 兜底——非匿名条目）
    assert any(i["action"] == "create" and i["resource_type"] == "user" for i in items)


def test_purge_by_user_anonymous_detail_fallback(client):
    """user_id 为空的匿名条目（登录失败尝试不存在的用户）按 detail.username 兜底命中。"""
    token = _admin_token(client)
    _admin_token(client)
    client.post("/api/auth/login", json={"username": "ghost_user", "password": "nope-nope-1"})
    client.post("/api/auth/login", json={"username": "admin", "password": "wrong-pw-xyz"})  # admin 的失败留痕（user_id=admin）

    st, body = _purge(client, token, user="ghost_user")
    assert st == 200, body
    assert body["deleted"] == 1  # 仅匿名条目；admin 的失败留痕不受影响

    items = _list(client, token, action="login_failed", page_size=100)["items"]
    assert len(items) == 1
    assert items[0]["detail"].get("username") == "admin"


# ============ 组合条件 / 拒绝路径 ============

def test_purge_combined_conditions(client):
    """action + before AND 叠加：只删满足两个条件的行。"""
    token = _admin_token(client)
    base = datetime(2026, 8, 1, 12, 0, 0)
    _seed_audit(client, base, base + timedelta(days=6), base + timedelta(days=3))

    # 把第三条种子改成 action=login 语义（模拟真实登录留痕的 action）
    from app import db as db_module
    from app.models import AuditLog

    with db_module.SessionLocal() as db:
        row = db.query(AuditLog).order_by(AuditLog.id.desc()).first()
        row.action = "login"
        db.commit()

    st, body = _purge(client, token, action="purge_seed", before="2026-08-06")
    assert st == 200, body
    assert body["deleted"] == 1  # 仅 08-01 种子：action=purge_seed 且 ≤ 08-06；08-07 超窗口、08-04 操作不匹配

    remaining = _remaining_seeds(client, token)
    assert "2026-08-01T12:00:00" not in remaining
    assert "2026-08-04T12:00:00" in remaining and "2026-08-07T12:00:00" in remaining


def test_purge_no_condition_rejected(client):
    """无任何条件 → 422，且不删除任何行、不写自审。"""
    token = _admin_token(client)
    before = _list(client, token)["total"]

    st, body = _purge(client, token)
    assert st == 422, body
    assert "至少" in body["detail"] or "条件" in body["detail"]

    after = _list(client, token)["total"]
    assert after == before  # 一行未动
    assert _list(client, token, action="audit_purge")["total"] == 0


def test_purge_invalid_time_rejected(client):
    """时间参数解析失败 → 422 带 detail（与列表接口同口径）。"""
    token = _admin_token(client)
    st, body = _purge(client, token, before="not-a-date")
    assert st == 422, body
    assert "无效的时间参数" in body["detail"]


def test_purge_empty_window_rejected(client):
    """before 早于 after → 422（时间范围为空），不删除。"""
    token = _admin_token(client)
    base = datetime(2026, 8, 1, 12, 0, 0)
    _seed_audit(client, base)

    st, body = _purge(client, token, before="2026-08-01", after="2026-08-10")
    assert st == 422, body
    assert "时间范围为空" in body["detail"]
    assert _list(client, token)["total"] >= 1  # 种子未删


# ============ 自审落库 ============

def test_purge_leaves_audit_trail(client):
    """audit_purge 自审：deleted + 生效条件 + 操作者/IP/资源类型。"""
    token = _admin_token(client)
    base = datetime(2026, 8, 1, 12, 0, 0)
    _seed_audit(client, base, base + timedelta(days=1))  # action=purge_seed，匿名（user_id 空）

    st, body = _purge(client, token, before="2026-08-06", user="admin", action="purge_seed")
    assert st == 200 and body["deleted"] == 2

    items = _list(client, token, action="audit_purge")["items"]
    assert len(items) == 1
    row = items[0]
    assert row["username"] == "admin"
    assert row["resource_type"] == "audit_log"
    assert row["detail"]["deleted"] == 2
    assert row["detail"]["before"] == "2026-08-06"
    assert row["detail"]["user"] == "admin"
    assert row["detail"]["action"] == "purge_seed"
    assert row["ip"]  # 来源 IP 留痕


def test_purge_self_audit_survives_full_wipe(client):
    """条件覆盖全表（before 设远期）时：删除先于自审写入，自审行保留。"""
    token = _admin_token(client)
    base = datetime(2026, 8, 1, 12, 0, 0)
    _seed_audit(client, base, base + timedelta(days=1))
    total_before = _list(client, token)["total"]  # 登录留痕 + 2 种子

    st, body = _purge(client, token, before="2099-01-01")
    assert st == 200, body
    assert body["deleted"] == total_before

    remaining = _list(client, token, page_size=100)["items"]
    assert len(remaining) == 1  # 仅剩自审行
    assert remaining[0]["action"] == "audit_purge"
    assert remaining[0]["detail"]["deleted"] == total_before


def test_purge_zero_deleted_still_audited(client):
    """deleted=0 也写自审（手动清理是低频显式行为，与 scheduler 空转不写自审的策略区分）。"""
    token = _admin_token(client)
    st, body = _purge(client, token, before="2020-01-01")  # 窗口内无记录
    assert st == 200, body
    assert body["deleted"] == 0

    items = _list(client, token, action="audit_purge")["items"]
    assert len(items) == 1
    assert items[0]["detail"]["deleted"] == 0
    assert items[0]["detail"]["before"] == "2020-01-01"


# ============ 导出不受影响 ============

def test_purge_export_unaffected(client):
    """清理后导出仍正常：行数 = 剩余集合（表头 + 保留行），不含已删行。"""
    import csv as _csv
    import io as _io

    token = _admin_token(client)
    base = datetime(2026, 8, 1, 12, 0, 0)
    _seed_audit(client, base, base + timedelta(days=6))

    st, body = _purge(client, token, before="2026-08-06")
    assert st == 200 and body["deleted"] == 1

    r = client.get("/api/admin/audit-logs/export", headers=_auth(token))
    assert r.status_code == 200
    assert r.content.startswith(b"\xef\xbb\xbf")
    rows = list(_csv.reader(_io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0][0] == "id"  # 表头正常
    remaining_ids = {int(row[0]) for row in rows[1:]}
    listed_ids = {i["id"] for i in _list(client, token, page_size=100)["items"]}
    assert remaining_ids == listed_ids  # 导出集合 = 列表集合（含自审行）


# ============ 权限 ============

def test_purge_admin_only(client):
    """未登录 401 / 普通用户 403 / 管理员 200（与列表/导出同权限）。"""
    token = _admin_token(client)
    client.post("/api/users", json={"username": "alice", "password": "pass123456"}, headers=_auth(token))
    t2 = _login(client, "alice", "pass123456")

    assert client.delete("/api/admin/audit-logs?before=2026-08-01").status_code == 401
    assert client.delete("/api/admin/audit-logs?before=2026-08-01", headers=_auth(t2)).status_code == 403
    assert client.delete("/api/admin/audit-logs?before=2026-08-01", headers=_auth(token)).status_code == 200
