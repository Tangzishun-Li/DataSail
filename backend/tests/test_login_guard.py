"""W9→Run29-A 登录暴力破解防护测试（账号维度 DB 持久化 + IP 维度缓存）。

覆盖：账号 5 次失败锁定 / 第 6 次 423 + retry_after_seconds / 锁定期满自动解锁
（login_unlocked 审计）/ 成功登录清零账号计数 / IP 20 次锁定（缓存维度）/
锁定文案不泄露维度 / 审计留痕 / Redis 主路径（IP 维度）/ 内存兜底防泄漏。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient


class FakeTime:
    """可推进的假时钟（模块级替换，影响 login_guard 内 time.time()）。"""

    t = 1_000_000.0

    @classmethod
    def time(cls) -> float:
        return cls.t

    @classmethod
    def advance(cls, seconds: float) -> None:
        cls.t += seconds


class FakeRedis:
    """dict 版假 Redis：incr/expire/get/ttl/delete/scan_iter，验证 Redis 主路径。"""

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

    def ttl(self, key: str) -> int:
        return self.ttls.get(key, -1)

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
    """内存兜底路径（模拟 Redis 缺失）+ 可推进假时钟（IP 维度窗口测试用）。"""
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


def _expire_lock(username: str = "admin") -> None:
    """把账号的锁定置为已过期（模拟锁定期满）。"""
    from app import db as db_module
    from app.models import User

    with db_module.SessionLocal() as db:
        u = db.query(User).filter(User.username == username).first()
        assert u is not None
        u.locked_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()


# ---------- 账号维度：5 次失败 → 锁定 → 第 6 次 423（正确密码也拒） ----------


def test_account_5_fails_then_423(client, mem_guard):
    for _ in range(5):
        r = _login(client)
        assert r.status_code == 401, r.text
    r = _login(client, password="admin123")  # 第 6 次：正确密码也拒绝
    assert r.status_code == 423, r.text
    body = r.json()
    assert "已锁定" in body["detail"]
    assert 570 <= body["retry_after_seconds"] <= 600, body
    # 计数与锁定已落库
    from app import db as db_module
    from app.models import User

    with db_module.SessionLocal() as db:
        u = db.query(User).filter(User.username == "admin").first()
        assert u.failed_login_count == 5
        assert u.locked_until is not None


def test_lock_recovers_after_expiry(client, mem_guard):
    """锁定期满自动解锁：计数清零、locked_until 清空、正确密码恢复登录。"""
    for _ in range(5):
        _login(client)
    assert _login(client).status_code == 423
    _expire_lock()
    r = _login(client, password="admin123")
    assert r.status_code == 200, r.text  # 恢复为正常登录，而非 423
    from app import db as db_module
    from app.models import User

    with db_module.SessionLocal() as db:
        u = db.query(User).filter(User.username == "admin").first()
        assert u.failed_login_count == 0
        assert u.locked_until is None


def test_success_login_clears_user_counter(client, mem_guard):
    """3 次失败后正确密码登录：成功且清零计数；此后重新累积 5 次才锁。"""
    for _ in range(3):
        assert _login(client).status_code == 401
    r = _login(client, password="admin123")
    assert r.status_code == 200, r.text
    for _ in range(5):
        assert _login(client).status_code == 401  # 计数已清零，重新累积
    assert _login(client).status_code == 423


# ---------- 双维度独立 ----------


def test_account_dimension_independent_per_user(client, mem_guard):
    """账号 A 锁定不影响账号 B（B 仍返回普通凭据错误）。"""
    for _ in range(5):
        _login(client, username="admin")
    assert _login(client, username="admin").status_code == 423
    r = _login(client, username="admin", password="admin123")
    assert r.status_code == 423, r.text  # A 已锁，正确密码也拒
    r = _login(client, username="nobody", password="x", ip="5.6.7.8")
    assert r.status_code == 401, r.text  # B（其他账号）不受影响


def test_nonexistent_user_not_locked_by_account_dimension(client, mem_guard):
    """不存在的用户名无法在 DB 计数（账号维度不锁），仅 IP 维度累计。"""
    for _ in range(6):
        r = _login(client, username="ghost", ip="6.6.6.6")
        assert r.status_code == 401, r.text  # 始终普通凭据错误（IP 计数 6 < 20）


def test_ip_dimension_20_fails(client, mem_guard):
    """同 IP 累计 20 次失败（不同账号）→ IP 维度锁定，新账号首次请求即 423。"""
    for i in range(4):  # 4 个账号 × 5 次 = 20 次失败
        for _ in range(5):
            assert _login(client, username=f"u{i}").status_code == 401
    r = _login(client, username="fresh", password="admin123")
    assert r.status_code == 423, r.text  # IP 维度锁定，正确密码也拒
    # 换个 IP 则不受影响
    r = _login(client, username="fresh", password="admin123", ip="9.9.9.9")
    assert r.status_code == 401, r.text


def test_423_detail_hides_dimension(client, mem_guard):
    """账号/IP 两种维度触发同样的锁定文案（不泄露维度；剩余时间随配置变化）。"""
    for _ in range(5):
        _login(client, username="admin")
    r1 = _login(client, username="admin")
    assert r1.status_code == 423 and "已锁定" in r1.json()["detail"]
    for i in range(4):  # 换账号继续失败直到 IP 维度锁定
        for _ in range(5):
            _login(client, username=f"x{i}", ip="8.8.8.8")
    r2 = _login(client, username="y0", ip="8.8.8.8")
    assert r2.status_code == 423 and "已锁定" in r2.json()["detail"]
    # 文案统一格式（账号 10 分钟 / IP 15 分钟仅时间不同，不区分维度本身）
    for body in (r1.json(), r2.json()):
        d = body["detail"]
        assert d.startswith("尝试过于频繁，账号已锁定，请") and d.endswith("分钟后再试"), d
        assert isinstance(body["retry_after_seconds"], int) and body["retry_after_seconds"] > 0


# ---------- 审计留痕 ----------


def test_audit_records_failures_lock_unlock(client, mem_guard):
    from app import db as db_module
    from app.models import AuditLog

    # 3 次坏凭据失败 → 1 次成功 → 再失败到锁定（第 5 次触发 login_locked）→ 第 6 次 423
    for _ in range(3):
        _login(client, username="admin", ip="1.2.3.4")
    r = _login(client, password="admin123", ip="1.2.3.4")
    assert r.status_code == 200
    for _ in range(5):
        _login(client, username="admin", ip="1.2.3.4")
    assert _login(client, username="admin", ip="1.2.3.4").status_code == 423

    with db_module.SessionLocal() as db:
        rows = db.query(AuditLog).order_by(AuditLog.id).all()
    actions = [(row.action, row.detail.get("reason")) for row in rows]
    # 3 bad_credentials + 1 login + 5 bad_credentials + 1 login_locked + 1 locked
    assert len(rows) == 11, actions
    assert all(a == ("login_failed", "bad_credentials") for a in actions[:3])
    assert actions[3] == ("login", None)
    assert all(a == ("login_failed", "bad_credentials") for a in actions[4:9])
    assert actions[9] == ("login_locked", None)  # 第 5 次失败触发锁定
    assert actions[10] == ("login_failed", "locked")  # 第 6 次被拦截
    # 锁定动作 detail 携带阈值与时长（不落敏感值）
    assert rows[9].detail["limit"] == 5 and rows[9].detail["lock_minutes"] == 10
    # 敏感值不落库：detail 不含密码
    assert all("password" not in row.detail for row in rows)


def test_audit_unlock_on_expiry(client, mem_guard):
    """锁定期满后的下一次尝试写 login_unlocked 审计（reason=expired）。"""
    for _ in range(5):
        _login(client, username="admin")
    assert _login(client).status_code == 423
    _expire_lock()
    r = _login(client, username="admin", password="admin123")
    assert r.status_code == 200, r.text
    from app import db as db_module
    from app.models import AuditLog

    with db_module.SessionLocal() as db:
        rows = db.query(AuditLog).order_by(AuditLog.id).all()
    acts = [(row.action, (row.detail or {}).get("reason")) for row in rows]
    assert ("login_unlocked", "expired") in acts, acts


def test_audit_disabled_account(client, mem_guard):
    from app import db as db_module
    from app.models import AuditLog, User

    with db_module.SessionLocal() as db:
        u = db.query(User).filter(User.username == "admin").first()
        u.is_active = False
        db.commit()
    r = _login(client, username="admin", password="admin123")
    assert r.status_code == 403, r.text
    with db_module.SessionLocal() as db:
        row = db.query(AuditLog).order_by(AuditLog.id.desc()).first()
    assert row.action == "login_failed" and row.detail["reason"] == "disabled"


# ---------- Redis 主路径（IP 维度） ----------


def test_redis_path_ip_counts_locks_and_clears(monkeypatch):
    from app import db as db_module
    from app import login_guard as g

    fake = FakeRedis()
    monkeypatch.setattr(g, "_get_redis", lambda: fake)
    g.reset()

    assert g._ip_remaining("1.1.1.1") == 0
    for _ in range(20):
        g.record_failure(db_module.SessionLocal(), "u", "1.1.1.1")
    remaining = g._ip_remaining("1.1.1.1")
    assert remaining > 0, remaining
    assert g._ip_remaining("2.2.2.2") == 0  # 其他 IP 不受影响
    # 窗口 TTL 从首次失败起算
    assert fake.ttls[g._key_ip("1.1.1.1")] == 15 * 60
    # 成功登录只清账号维度（DB 侧），IP 维度缓存保留
    g.clear_username(db_module.SessionLocal(), "u")
    assert g._key_ip("1.1.1.1") in fake.store
    assert g._ip_remaining("1.1.1.1") > 0


def test_redis_path_ip_lock_at_20(monkeypatch):
    from app import db as db_module
    from app import login_guard as g

    fake = FakeRedis()
    monkeypatch.setattr(g, "_get_redis", lambda: fake)
    g.reset()
    db = db_module.SessionLocal()
    for i in range(19):
        g.record_failure(db, f"u{i}", "3.3.3.3")
    assert g._ip_remaining("3.3.3.3") == 0
    g.record_failure(db, "u19", "3.3.3.3")
    assert g._ip_remaining("3.3.3.3") > 0
    db.close()


# ---------- 内存兜底：防泄漏 ----------


def test_memory_cleanup_expired_entries(mem_guard):
    g = mem_guard
    # 塞满过期条目 + 触发容量清理
    for i in range(g._MEM_MAX_ENTRIES):
        g._mem[f"ds:login:ip:ghost{i}"] = [99, FakeTime.t - 15 * 60 - 1]  # 已过期
    g.record_failure(db_module_session(), "alice", "7.7.7.7")  # 触发 _mem_cleanup（超容量）
    assert len(g._mem) <= g._MEM_MAX_ENTRIES
    # 过期的 ghost 条目已被清掉，alice 的 IP 计数正常生效
    assert not any(k.startswith("ghost") for k in g._mem)
    assert g._ip_remaining("7.7.7.7") == 0


def db_module_session():
    from app import db as db_module

    return db_module.SessionLocal()


def test_memory_window_rollover(mem_guard):
    """IP 维度窗口过期后同 key 重新计数，而不是无限累加。"""
    g = mem_guard
    db = db_module_session()
    for _ in range(20):
        g.record_failure(db, "admin", "7.7.7.7")
    assert g._ip_remaining("7.7.7.7") > 0
    FakeTime.advance(15 * 60 + 1)
    assert g._ip_remaining("7.7.7.7") == 0
    g.record_failure(db, "admin", "7.7.7.7")
    assert g._mem[g._key_ip("7.7.7.7")][0] == 1  # 新窗口重新计数
    db.close()
