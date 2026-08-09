"""W9 登录暴力破解防护测试。

覆盖：账号 5 次/IP 20 次双维度锁定、第 6 次 429、15 分钟（mock 时间）后恢复、
成功登录清零账号计数、Redis 缺失内存兜底、Redis 主路径、审计留痕、内存防泄漏。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

LOCKED_DETAIL = "尝试过于频繁，请 15 分钟后再试"


class FakeTime:
    """可推进的假时钟（模块级替换，不影响其他模块）。"""

    t = 1_000_000.0

    @classmethod
    def time(cls) -> float:
        return cls.t

    @classmethod
    def advance(cls, seconds: float) -> None:
        cls.t += seconds


class FakeRedis:
    """dict 版假 Redis：incr/expire/get/delete/scan_iter，验证 Redis 主路径。"""

    def __init__(self):
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key: str):
        return self.store.get(key)

    def incr(self, key: str) -> int:
        self.store[key] = str(int(self.store.get(key, 0)) + 1)
        return int(self.store[key])

    def expire(self, key: str, ttl: int) -> None:
        self.ttls[key] = ttl

    def delete(self, *keys: str) -> None:
        for k in keys:
            self.store.pop(k, None)
            self.ttls.pop(k, None)

    def scan_iter(self, pattern: str):
        import fnmatch

        return iter([k for k in self.store if fnmatch.fnmatch(k, pattern)])

    def ping(self) -> bool:
        return True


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


@pytest.fixture()
def mem_guard(monkeypatch):
    """内存兜底路径（模拟 Redis 缺失）+ 可推进假时钟。"""
    from app import login_guard as g

    monkeypatch.setattr(g, "_get_redis", lambda: None)
    monkeypatch.setattr(g, "time", FakeTime)
    FakeTime.t = 1_000_000.0
    g.reset()
    yield g
    g.reset()


def _login(client, username="admin", password="wrong", ip="1.2.3.4"):
    return client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
        headers={"X-Forwarded-For": ip},
    )


# ---------- 账号维度：5 次失败 → 第 6 次 429 → 15 分钟后恢复 ----------


def test_account_5_fails_then_429(client, mem_guard):
    for _ in range(5):
        r = _login(client)
        assert r.status_code == 401, r.text
    r = _login(client)
    assert r.status_code == 429, r.text
    assert r.json()["detail"] == LOCKED_DETAIL


def test_lock_recovers_after_15min(client, mem_guard):
    for _ in range(5):
        _login(client)
    assert _login(client).status_code == 429
    FakeTime.advance(15 * 60 + 1)  # 窗口过期
    r = _login(client)
    assert r.status_code == 401, r.text  # 恢复为普通凭据错误，而非锁定


def test_success_login_clears_user_counter(client, mem_guard):
    """3 次失败后正确密码登录：成功且清零计数；此后仍需重新累积 5 次才锁。"""
    for _ in range(3):
        assert _login(client).status_code == 401
    r = _login(client, password="admin123")
    assert r.status_code == 200, r.text
    for _ in range(5):
        assert _login(client).status_code == 401  # 计数已清零，重新累积
    assert _login(client).status_code == 429


# ---------- 双维度独立 ----------


def test_account_dimension_independent_per_user(client, mem_guard):
    """账号 A 锁定不影响账号 B（B 仍返回普通凭据错误）。"""
    for _ in range(5):
        _login(client, username="admin")
    assert _login(client, username="admin").status_code == 429
    r = _login(client, username="admin", password="admin123")
    assert r.status_code == 429, r.text  # A 已锁，正确密码也拒
    r = _login(client, username="nobody", password="x", ip="5.6.7.8")
    assert r.status_code == 401, r.text  # B（其他账号）不受影响


def test_ip_dimension_20_fails(client, mem_guard):
    """同 IP 累计 20 次失败（不同账号）→ IP 维度锁定，新账号首次请求即 429。"""
    for i in range(4):  # 4 个账号 × 5 次 = 20 次失败
        for _ in range(5):
            assert _login(client, username=f"u{i}").status_code == 401
    r = _login(client, username="fresh", password="admin123")
    assert r.status_code == 429, r.text  # IP 维度锁定，正确密码也拒
    # 换个 IP 则不受影响
    r = _login(client, username="fresh", password="admin123", ip="9.9.9.9")
    assert r.status_code == 401, r.text


def test_429_detail_hides_dimension(client, mem_guard):
    """账号/IP 两种维度触发的 429 文案完全一致，不泄露限速策略。"""
    for _ in range(5):
        _login(client, username="admin")
    r1 = _login(client, username="admin")
    assert r1.status_code == 429 and r1.json()["detail"] == LOCKED_DETAIL
    for i in range(4):  # 换账号继续失败直到 IP 维度锁定
        for _ in range(5):
            _login(client, username=f"x{i}", ip="8.8.8.8")
    r2 = _login(client, username="y0", ip="8.8.8.8")
    assert r2.status_code == 429 and r2.json()["detail"] == LOCKED_DETAIL
    assert r1.json() == r2.json()


# ---------- 审计留痕 ----------


def test_audit_records_failures_and_success(client, mem_guard):
    from app.db import SessionLocal
    from app.models import AuditLog

    # 3 次坏凭据失败 → 1 次成功 → 再失败到锁定（1 次 429）
    for _ in range(3):
        _login(client, username="admin", ip="1.2.3.4")
    r = _login(client, password="admin123", ip="1.2.3.4")
    assert r.status_code == 200
    for _ in range(5):
        _login(client, username="admin", ip="1.2.3.4")
    assert _login(client, username="admin", ip="1.2.3.4").status_code == 429

    with SessionLocal() as db:
        rows = db.query(AuditLog).order_by(AuditLog.id).all()
    actions = [(row.action, row.detail.get("reason"), row.detail.get("username"), row.ip) for row in rows]
    # 3 次 bad_credentials + 1 次 login + 5 次 bad_credentials + 1 次 locked
    assert len(rows) == 10, actions
    assert all(row.action == "login_failed" and row.detail["username"] == "admin" and row.ip == "1.2.3.4"
               for row in rows[:3])
    assert rows[3].action == "login" and rows[3].detail["username"] == "admin"
    assert rows[4:9] and all(row.detail["reason"] == "bad_credentials" for row in rows[4:9])
    assert rows[9].detail["reason"] == "locked"
    # 敏感值不落库：detail 不含密码
    assert all("password" not in row.detail for row in rows)


def test_audit_disabled_account(client, mem_guard):
    from app.db import SessionLocal
    from app.models import AuditLog, User

    with SessionLocal() as db:
        u = db.query(User).filter(User.username == "admin").first()
        u.is_active = False
        db.commit()
    r = _login(client, username="admin", password="admin123")
    assert r.status_code == 403, r.text
    with SessionLocal() as db:
        row = db.query(AuditLog).order_by(AuditLog.id.desc()).first()
    assert row.action == "login_failed" and row.detail["reason"] == "disabled"


# ---------- Redis 主路径 ----------


def test_redis_path_counts_locks_and_clears(monkeypatch):
    from app import login_guard as g

    fake = FakeRedis()
    monkeypatch.setattr(g, "_get_redis", lambda: fake)
    g.reset()

    assert not g.is_locked("admin", "1.1.1.1")
    for _ in range(5):
        g.record_failure("admin", "1.1.1.1")
    assert g.is_locked("admin", "1.1.1.1")
    assert not g.is_locked("other", "2.2.2.2")  # 其他用户 + 其他 IP 不受影响
    # 窗口 TTL 从首次失败起算
    assert fake.ttls[g._key_user("admin")] == 15 * 60
    assert fake.ttls[g._key_ip("1.1.1.1")] == 15 * 60
    # 成功登录：只清账号维度，IP 维度保留
    g.clear_username("admin")
    assert g._key_user("admin") not in fake.store
    assert g._key_ip("1.1.1.1") in fake.store
    assert not g.is_locked("admin", "1.1.1.1")  # 账号维度已清零（IP 计数 5 < 20）
    # IP 计数仍保留：继续累计到 20 后，同 IP 其他账号也被锁定
    for i in range(15):
        g.record_failure(f"u{i}", "1.1.1.1")
    assert g.is_locked("admin2", "1.1.1.1")  # IP 维度锁定


def test_redis_path_ip_lock_at_20(monkeypatch):
    from app import login_guard as g

    fake = FakeRedis()
    monkeypatch.setattr(g, "_get_redis", lambda: fake)
    g.reset()
    for i in range(19):
        g.record_failure(f"u{i}", "3.3.3.3")
    assert not g.is_locked("u_new", "3.3.3.3")
    g.record_failure("u19", "3.3.3.3")
    assert g.is_locked("u_new", "3.3.3.3")


# ---------- 内存兜底：防泄漏 ----------


def test_memory_cleanup_expired_entries(mem_guard):
    g = mem_guard
    # 塞满过期条目 + 触发容量清理
    for i in range(g._MEM_MAX_ENTRIES):
        g._mem[f"ds:login:user:ghost{i}"] = [99, FakeTime.t - 15 * 60 - 1]  # 已过期
    g.record_failure("alice", "7.7.7.7")  # 触发 _mem_cleanup（超容量）
    assert len(g._mem) <= g._MEM_MAX_ENTRIES
    # 过期的 ghost 条目已被清掉，alice 计数正常生效
    assert not any(k.startswith("ghost") for k in g._mem)
    assert g.is_locked("alice", "7.7.7.7") is False


def test_memory_window_rollover(mem_guard):
    """窗口过期后同 key 重新计数，而不是无限累加。"""
    g = mem_guard
    for _ in range(5):
        g.record_failure("admin", "7.7.7.7")
    assert g.is_locked("admin", "7.7.7.7")
    FakeTime.advance(15 * 60 + 1)
    assert not g.is_locked("admin", "7.7.7.7")
    g.record_failure("admin", "7.7.7.7")
    assert g._mem[g._key_user("admin")][0] == 1  # 新窗口重新计数
