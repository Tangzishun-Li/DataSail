"""orgspace P1-A 组织四表模型 + 七资源表 org_id 补列测试。

覆盖（卡面验收）：
- 新库建表齐全（organizations/org_members/org_invites/change_log 四表 +
  七张资源表 org_id 列）；
- 旧库（模拟缺列）重启 init_db 后列补齐且原数据不动；
- UNIQUE(org_id,user_id) 约束生效；
- token 只存哈希、role 字面量、邀请状态机、change_log 索引与默认值。
"""
from __future__ import annotations

import sqlite3

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import Base

ORG_TABLES = ("organizations", "org_members", "org_invites", "change_log")
# 七张存量资源表（00 文档 §5 冻结清单）
RESOURCE_TABLES = (
    "flows", "datasources", "forms", "api_keys",
    "flow_schedules", "flow_testcases", "file_assets",
)


def _columns(engine, table: str) -> set[str]:
    return {c["name"] for c in inspect(engine).get_columns(table)}


@pytest.fixture()
def engine(tmp_path):
    eng = create_engine(
        f"sqlite:///{tmp_path}/test_org_models.db",
        connect_args={"check_same_thread": False},
    )
    from app import models  # noqa: F401  # 注册 ORM

    Base.metadata.create_all(bind=eng)
    return eng


@pytest.fixture()
def db(engine):
    with Session(engine) as session:
        yield session


def _make_user(db: Session, username: str, is_admin: bool = False):
    from app.models import User
    from app.security import hash_password

    user = User(username=username, password_hash=hash_password("x"), is_admin=is_admin)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


# ── 新库建表齐全 ──


def test_new_db_creates_all_org_tables(engine):
    """新库 create_all 后四张组织表全部存在。"""
    names = set(inspect(engine).get_table_names())
    missing = [t for t in ORG_TABLES if t not in names]
    assert missing == [], f"缺表: {missing}"


def test_resource_tables_have_org_id_column(engine):
    """七张资源表在新库直接带 org_id 列。"""
    for table in RESOURCE_TABLES:
        assert "org_id" in _columns(engine, table), f"{table} 缺 org_id 列"


# ── Organization / OrgMember ──


def test_create_org_with_owner_member(db: Session):
    """建组织 + 创建者 owner 成员行；角色字面量小写。"""
    from app.models import Organization, OrgMember

    user = _make_user(db, "alice")
    org = Organization(name="研发组", slug="dev", description="demo", created_by=user.id)
    db.add(org)
    db.commit()
    db.refresh(org)

    member = OrgMember(org_id=org.id, user_id=user.id, role="owner")
    db.add(member)
    db.commit()

    assert org.id is not None
    assert member.role in ("owner", "admin", "editor", "viewer")
    # relationship 级联可见
    assert [m.user_id for m in org.members] == [user.id]


def test_org_member_unique_org_user(db: Session):
    """UNIQUE(org_id,user_id)：同一组织同一用户第二行必须被拒。"""
    from app.models import Organization, OrgMember

    u1 = _make_user(db, "u1")
    org = Organization(name="o", slug="o", created_by=u1.id)
    db.add(org)
    db.commit()
    db.refresh(org)

    db.add(OrgMember(org_id=org.id, user_id=u1.id, role="owner"))
    db.commit()
    db.add(OrgMember(org_id=org.id, user_id=u1.id, role="editor"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_same_user_different_orgs_different_roles(db: Session):
    """角色挂成员关系行上：一人跨组织可角色各异（00 文档 §4）。"""
    from app.models import Organization, OrgMember

    u = _make_user(db, "bob")
    o1 = Organization(name="o1", slug="o1", created_by=u.id)
    o2 = Organization(name="o2", slug="o2", created_by=u.id)
    db.add_all([o1, o2])
    db.commit()
    db.refresh(o1)
    db.refresh(o2)

    db.add(OrgMember(org_id=o1.id, user_id=u.id, role="owner"))
    db.add(OrgMember(org_id=o2.id, user_id=u.id, role="viewer"))
    db.commit()

    roles = {m.org_id: m.role for m in db.query(OrgMember).filter_by(user_id=u.id)}
    assert roles[o1.id] == "owner"
    assert roles[o2.id] == "viewer"


def test_delete_org_cascades_members_and_invites(db: Session):
    """组织删除级联清 members/invites（ORM cascade；SQLite 不启用 FK 级联）。"""
    from app.models import ChangeLog, Organization, OrgInvite, OrgMember

    u = _make_user(db, "carol")
    org = Organization(name="o", slug="oc", created_by=u.id)
    db.add(org)
    db.commit()
    db.refresh(org)

    db.add(OrgMember(org_id=org.id, user_id=u.id, role="owner"))
    db.add(OrgInvite(
        org_id=org.id, token_hash="hash-x", role="viewer",
        created_by=u.id, status="pending",
    ))
    # 改动记录不随组织删除丢失（只增不改不删）
    db.add(ChangeLog(org_id=org.id, actor_id=u.id, entity_type="org",
                     entity_id=org.id, action="create", summary="建组织"))
    db.commit()

    db.delete(org)
    db.commit()

    assert db.query(OrgMember).count() == 0
    assert db.query(OrgInvite).count() == 0
    assert db.query(ChangeLog).count() == 1


# ── OrgInvite ──


def test_invite_token_hash_unique_and_defaults(db: Session):
    """令牌仅存哈希且唯一；status 默认 pending；role 字面量冻结。"""
    from app.models import Organization, OrgInvite

    u = _make_user(db, "dave")
    org = Organization(name="o", slug="oi", created_by=u.id)
    db.add(org)
    db.commit()
    db.refresh(org)

    inv = OrgInvite(org_id=org.id, token_hash="sha256abc", role="editor", created_by=u.id)
    db.add(inv)
    db.commit()
    db.refresh(inv)

    assert inv.status == "pending"
    assert inv.role in ("admin", "editor", "viewer")
    assert inv.token_hash != ""  # 哈希占位——原始 token 绝不落库由路由层保证（P1-B）

    db.add(OrgInvite(org_id=org.id, token_hash="sha256abc", role="viewer", created_by=u.id))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_role_literals_frozen():
    """角色/状态/action 字面量冻结（01-轨道文本 API 契约）。"""
    from app.models import ASSIGNABLE_ROLES, CHANGE_ACTIONS, INVITE_STATUSES, ORG_ROLES

    assert ORG_ROLES == ("owner", "admin", "editor", "viewer")
    assert ASSIGNABLE_ROLES == ("admin", "editor", "viewer")
    assert "owner" not in ASSIGNABLE_ROLES  # owner 只能经转让产生
    assert INVITE_STATUSES == ("pending", "accepted", "revoked", "expired")
    assert CHANGE_ACTIONS == ("create", "update", "delete", "run", "share", "permission_change")


# ── ChangeLog ──


def test_change_log_personal_space_null_org(db: Session):
    """个人空间动作 org_id=NULL 也入改动记录（全量化）。"""
    from app.models import ChangeLog

    u = _make_user(db, "erin")
    row = ChangeLog(org_id=None, actor_id=u.id, entity_type="flow",
                    entity_id=7, action="update", summary="改了流程",
                    diff={"name": ["旧", "新"]})
    db.add(row)
    db.commit()
    db.refresh(row)

    assert row.org_id is None
    assert row.diff == {"name": ["旧", "新"]}
    assert row.created_at is not None


def test_change_log_indexes_exist(engine):
    """§5 声明的两个索引真实落库。"""
    idx = {i["name"] for i in inspect(engine).get_indexes("change_log")}
    assert "idx_change_log_entity" in idx
    assert "idx_change_log_org_time" in idx


# ── 存量库迁移（模拟缺列旧库 → init_db 补列，原数据不动）──


LEGACY_DDL = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY, username VARCHAR(64) UNIQUE, password_hash VARCHAR(256),
    nickname VARCHAR(64), email VARCHAR(128), is_admin BOOLEAN, is_active BOOLEAN,
    must_change_password BOOLEAN DEFAULT 0, failed_login_count INTEGER DEFAULT 0,
    locked_until DATETIME, token_version INTEGER DEFAULT 0,
    totp_secret VARCHAR(64), totp_enabled BOOLEAN DEFAULT 0, totp_backup_codes JSON,
    notify_subscriptions JSON, quiet_start_min INTEGER, quiet_end_min INTEGER,
    sso_provider VARCHAR(128), sso_subject VARCHAR(255),
    last_login_at DATETIME, last_login_ip VARCHAR(64), created_at DATETIME
);
CREATE TABLE flows (
    id INTEGER PRIMARY KEY, name VARCHAR(128), description TEXT, dsl JSON,
    current_version VARCHAR(16), archived BOOLEAN, starred BOOLEAN DEFAULT 0,
    deleted_at DATETIME, open_disabled BOOLEAN DEFAULT 0, tags JSON,
    owner_id INTEGER, created_at DATETIME, updated_at DATETIME
);
CREATE TABLE datasources (
    id INTEGER PRIMARY KEY, name VARCHAR(128), db_type VARCHAR(16),
    host VARCHAR(128), port INTEGER, database VARCHAR(128), username VARCHAR(128),
    password_encrypted TEXT, options JSON, tags JSON, mask_fields JSON,
    last_tested_at DATETIME, last_test_ok BOOLEAN,
    owner_id INTEGER, created_at DATETIME
);
CREATE TABLE forms (
    id INTEGER PRIMARY KEY, name VARCHAR(128) UNIQUE, title VARCHAR(256),
    definition JSON, settings JSON, theme VARCHAR(32), status VARCHAR(16),
    owner_id INTEGER, linked_flow_id INTEGER,
    openapi_enabled BOOLEAN, deleted_at DATETIME, purge_at DATETIME,
    created_at DATETIME, updated_at DATETIME, published_at DATETIME, closed_at DATETIME
);
CREATE TABLE api_keys (
    id INTEGER PRIMARY KEY, name VARCHAR(128), key_hash VARCHAR(128) UNIQUE,
    key_prefix VARCHAR(16), flow_id INTEGER, expires_at DATETIME,
    rate_limit_per_minute INTEGER DEFAULT 60, enabled BOOLEAN DEFAULT 1,
    last_used_at DATETIME, last_used_source VARCHAR(16),
    allow_ips JSON, flow_ids JSON, owner_id INTEGER, created_at DATETIME
);
CREATE TABLE flow_schedules (
    id INTEGER PRIMARY KEY, name VARCHAR(128), flow_id INTEGER,
    version VARCHAR(16), cron VARCHAR(64), tz VARCHAR(64) DEFAULT 'Asia/Shanghai',
    params JSON, enabled BOOLEAN DEFAULT 1, next_run_at DATETIME,
    max_retries INTEGER DEFAULT 0, retry_delay_minutes INTEGER DEFAULT 5,
    retries_used INTEGER DEFAULT 0, consecutive_failures INTEGER DEFAULT 0,
    notify_on_failure BOOLEAN DEFAULT 1, downstream_flow_id INTEGER,
    skip_next_run BOOLEAN DEFAULT 0, description VARCHAR(512) DEFAULT '',
    owner_id INTEGER, created_at DATETIME, updated_at DATETIME
);
CREATE TABLE flow_testcases (
    id INTEGER PRIMARY KEY, flow_id INTEGER, name VARCHAR(128), params JSON,
    expected JSON, source_run_id INTEGER, last_pass BOOLEAN, last_run_at DATETIME,
    owner_id INTEGER, created_at DATETIME, updated_at DATETIME
);
CREATE TABLE file_assets (
    id INTEGER PRIMARY KEY, filename VARCHAR(256), content BLOB,
    content_type VARCHAR(64), size INTEGER DEFAULT 0, sheet_names JSON,
    updated_at DATETIME, owner_id INTEGER, created_at DATETIME
);
INSERT INTO flows (id, name, dsl, current_version, archived, starred, open_disabled, tags)
VALUES (1, '存量旧流程', '{"nodes": [], "edges": []}', 'v1', 0, 0, 0, NULL);
INSERT INTO datasources (id, name, db_type, owner_id) VALUES (1, '存量库', 'sqlite', NULL);
"""


@pytest.fixture()
def legacy_engine(tmp_path):
    """手工建一个「升级前」的旧库：有七张资源表但都没有 org_id 列，含存量数据行。"""
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(LEGACY_DDL)
    conn.commit()
    conn.close()
    return str(db_path)


def test_legacy_db_migration_adds_org_id_preserving_data(legacy_engine, monkeypatch):
    """旧库 init_db 后七表补齐 org_id 列；存量行原样保留且 org_id 为 NULL。"""
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{legacy_engine}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{legacy_engine}")
    db_module.init_db()  # create_all 幂等 + _migrate_columns 补列

    engine = db_module.engine
    for table in RESOURCE_TABLES:
        assert "org_id" in _columns(engine, table), f"{table} 迁移后仍缺 org_id"

    with engine.connect() as conn:
        flow = conn.execute(text("SELECT id, name, org_id FROM flows WHERE id=1")).one()
        assert flow.name == "存量旧流程"  # 原数据不动
        assert flow.org_id is None  # NULL=个人空间现状不变
        ds = conn.execute(text("SELECT id, owner_id, org_id FROM datasources WHERE id=1")).one()
        assert ds.owner_id is not None  # _backfill_owners 正常工作不受影响
        assert ds.org_id is None


def test_legacy_db_migration_is_idempotent(legacy_engine, monkeypatch):
    """重复 init_db 不炸不重复加列（幂等 ALTER）。"""
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{legacy_engine}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{legacy_engine}")
    db_module.init_db()
    db_module.init_db()  # 第二次不应抛异常

    with db_module.engine.connect() as conn:
        cols = [r[1] for r in conn.execute(text("PRAGMA table_info(flows)"))]
    assert cols.count("org_id") == 1


def test_new_db_init_db_smoke(monkeypatch, tmp_path):
    """全新空库走完整 init_db：组织四表与 org_id 全部就位，服务可正常启动。"""
    meta_db = tmp_path / "fresh.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    names = set(inspect(db_module.engine).get_table_names())
    for t in ORG_TABLES:
        assert t in names
    for table in RESOURCE_TABLES:
        assert "org_id" in _columns(db_module.engine, table)
