"""Run51-B 分享列表搜索与排序——GET /api/shares 的 keyword / sort / order 参数。

覆盖（沿 Run49-A files keyword 口径）：
- keyword：流程名子串命中 / 未命中 / 空串与纯空白等同不传；大小写不敏感（ILIKE）；
  通配符转义——% _ \\ 按字面量匹配（搜「100%」不会退化成匹配全部）；
- sort：expires_at / view_count / created_at 三键 asc/desc（到期/访问/创建三向排序，
  三组序互不相同以验证真正生效）；
- 默认序不变：无参请求 = expires_at asc（与原固定 order_by 完全一致）；
- 非法 sort/order 值 422（Literal 白名单）；keyword 超长 422；未登录 401；
- 归属隔离不破：keyword/sort 只作用于本人创建的分享。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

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


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_user(client, token: str, username: str) -> None:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text


def _make_flow(client, token: str, name: str) -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "description": "Run51-B 冒烟", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _share(client, token: str, flow_id: int, expires_days: int | None = None) -> dict:
    body = {} if expires_days is None else {"expires_days": expires_days}
    r = client.post(f"/api/flows/{flow_id}/share", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _bump_views(client, token: str, times: int) -> None:
    """成功查看公开分享视图 times 次（每次 +1，与 view_count 统计口径一致）。"""
    for _ in range(times):
        r = client.get(f"/share/{token}")
        assert r.status_code == 200, r.text


def _list(client, token: str, **params) -> list[dict]:
    r = client.get("/api/shares", params=params or None, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _names(client, token: str, **params) -> list[str]:
    return [it["flow_name"] for it in _list(client, token, **params)]


def _set_created_at(flow_id: int, iso: str) -> None:
    """直接改写 created_at（等效时间流逝），保证三键排序有可区分的创建序。"""
    from app import db as db_module
    from app.models import FlowShare

    with db_module.SessionLocal() as db:
        row = db.query(FlowShare).filter(FlowShare.flow_id == flow_id).one()
        row.created_at = datetime.fromisoformat(iso)
        db.commit()


# ---------- keyword：命中 / 未命中 / 空白 / 大小写 ----------

def test_keyword_hit_miss_and_blank(client):
    token = _login(client)
    f1 = _make_flow(client, token, "销售数据流程")
    f2 = _make_flow(client, token, "员工名单流程")
    f3 = _make_flow(client, token, "月度报表流程")
    for fid in (f1, f2, f3):
        _share(client, token, fid)

    assert _names(client, token, keyword="销售") == ["销售数据流程"]
    assert _names(client, token, keyword="数据") == ["销售数据流程"]
    assert _names(client, token, keyword="报表") == ["月度报表流程"]
    assert _names(client, token, keyword="不存在") == []
    # 空串 / 纯空白等同不传：返回全部
    assert len(_names(client, token, keyword="")) == 3
    assert len(_names(client, token, keyword="   ")) == 3
    # 大小写不敏感（ASCII，ILIKE）
    f4 = _make_flow(client, token, "SalesSummary")
    _share(client, token, f4)
    assert _names(client, token, keyword="sales") == ["SalesSummary"]
    assert _names(client, token, keyword="SALES") == ["SalesSummary"]


# ---------- keyword：通配符 % _ \\ 转义按字面量 ----------

def test_keyword_escape_wildcards(client):
    token = _login(client)
    f1 = _make_flow(client, token, "进度100%流程")
    f2 = _make_flow(client, token, "进度100x流程")
    f3 = _make_flow(client, token, "a_b流程")
    f4 = _make_flow(client, token, "axb流程")
    f5 = _make_flow(client, token, "back\\slash流程")
    for fid in (f1, f2, f3, f4, f5):
        _share(client, token, fid)

    # % 字面：只命中 100% 流程，不得退化成匹配全部 / 命中 100x
    assert _names(client, token, keyword="100%") == ["进度100%流程"]
    # _ 字面：只命中 a_b，不得命中 axb
    assert _names(client, token, keyword="a_b") == ["a_b流程"]
    # \\ 字面：只命中含反斜杠的流程名
    assert _names(client, token, keyword="\\") == ["back\\slash流程"]


# ---------- sort：三键升降序（到期/访问/创建三组序互不相同） ----------

def test_sort_three_keys_asc_desc(client):
    token = _login(client)
    # 创建序 alpha → beta → gamma；到期序 alpha(1天) < beta(7天) < gamma(365天)
    fa = _make_flow(client, token, "alpha 分享")
    fb = _make_flow(client, token, "beta 分享")
    fc = _make_flow(client, token, "gamma 分享")
    ta = _share(client, token, fa, expires_days=1)["token"]
    tb = _share(client, token, fb, expires_days=7)["token"]
    tc = _share(client, token, fc, expires_days=365)["token"]
    # 访问次数：alpha 2 次、beta 0 次、gamma 1 次 → view_count 序与到期/创建序互不相同
    _bump_views(client, ta, 2)
    _bump_views(client, tc, 1)
    # 创建序：beta → gamma → alpha（显式改写，保证三键序两两可区分）
    _set_created_at(fa, "2026-01-03T00:00:00+00:00")
    _set_created_at(fb, "2026-01-01T00:00:00+00:00")
    _set_created_at(fc, "2026-01-02T00:00:00+00:00")

    # expires_at：到期升/降
    assert _names(client, token, sort="expires_at", order="asc") == ["alpha 分享", "beta 分享", "gamma 分享"]
    assert _names(client, token, sort="expires_at", order="desc") == ["gamma 分享", "beta 分享", "alpha 分享"]
    # view_count：0/1/2 升序，2/1/0 降序
    assert _names(client, token, sort="view_count", order="asc") == ["beta 分享", "gamma 分享", "alpha 分享"]
    assert _names(client, token, sort="view_count", order="desc") == ["alpha 分享", "gamma 分享", "beta 分享"]
    # created_at：01-01/01-02/01-03 升序，倒序反之
    assert _names(client, token, sort="created_at", order="asc") == ["beta 分享", "gamma 分享", "alpha 分享"]
    assert _names(client, token, sort="created_at", order="desc") == ["alpha 分享", "gamma 分享", "beta 分享"]


# ---------- 无参请求行为不变：默认 expires_at asc ----------

def test_no_param_default_expires_asc(client):
    token = _login(client)
    fa = _make_flow(client, token, "到期早")
    fb = _make_flow(client, token, "到期中")
    fc = _make_flow(client, token, "到期晚")
    _share(client, token, fa, expires_days=1)
    _share(client, token, fb, expires_days=7)
    _share(client, token, fc, expires_days=365)

    plain = _names(client, token)
    explicit = _names(client, token, sort="expires_at", order="asc")
    assert plain == ["到期早", "到期中", "到期晚"]
    assert plain == explicit
    # 默认序与显式其它排序不同（证明不是恒按 id / 恒按创建）
    assert plain != _names(client, token, sort="expires_at", order="desc")
    assert plain != _names(client, token, sort="created_at", order="desc")


# ---------- 归属隔离：keyword/sort 不破隔离 ----------

def test_ownership_isolation_with_keyword_sort(client):
    admin = _login(client)
    _create_user(client, admin, "bob")
    bob = _login(client, "bob", "pass123456")

    admin_flow = _make_flow(client, admin, "销售私有流程")
    _share(client, admin, admin_flow)
    bob_flow = _make_flow(client, bob, "销售自有流程")
    _share(client, bob, bob_flow)

    # bob 的 keyword 只搜自己的分享：看不到 admin 的「销售私有流程」
    assert _names(client, bob, keyword="销售") == ["销售自有流程"]
    # admin 的 keyword 命中自己的
    assert _names(client, admin, keyword="销售") == ["销售私有流程"]
    # bob 的排序只作用于自己的分享（不因 join 泄漏他人数据）
    assert _names(client, bob, sort="created_at", order="asc") == ["销售自有流程"]
    assert len(_list(client, bob, sort="expires_at", order="desc")) == 1


# ---------- 非法参数 / 未登录 ----------

def test_invalid_sort_order_422(client):
    token = _login(client)
    r = client.get("/api/shares", params={"sort": "bogus"}, headers=_auth(token))
    assert r.status_code == 422
    r = client.get("/api/shares", params={"order": "sideways"}, headers=_auth(token))
    assert r.status_code == 422
    r = client.get("/api/shares", params={"sort": "expires_at", "order": "bogus"}, headers=_auth(token))
    assert r.status_code == 422
    # keyword 超长（>128）→ 422（与 files.py 同款 max_length 校验）
    r = client.get("/api/shares", params={"keyword": "长" * 129}, headers=_auth(token))
    assert r.status_code == 422


def test_unauthorized_401(client):
    r = client.get("/api/shares")
    assert r.status_code == 401
    r = client.get("/api/shares", params={"keyword": "x", "sort": "view_count", "order": "desc"})
    assert r.status_code == 401
