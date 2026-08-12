"""Run46-D 密码复杂度策略（企业密码治理闭环）集成测试。

覆盖验收点：
- 默认值：GET /api/settings/security 回显 password_min_length=8 /
  password_require_complex=false；/auth/me 对普通用户同样回显（改密页提示数据源）；
- 最小长度生效（含边界 6/8）：默认 8 → 7 位建号 422 / 8 位成功；调 6 → 6 位
  成功（schema 硬底 5 位仍 422）；调 10 → 9 位 422 / 10 位成功；
- 复杂度开启后各字符类别组合：四类（大写/小写/数字/符号）至少 3 类——
  2 类拒绝、3 类任意组合通过、符号计为一类；未开启时 2 类密码兼容放行；
- 各入口一致性（改密 / 建号 / 管理员重置 / 批量导入显式密码）全部走统一
  校验：弱密码一律 422（或批量导入行错误）；批量导入服务端生成的一次性
  密码豁免复杂度（仅满足最小长度）；
- 关闭后回落：复杂开关关闭 → 2 类密码恢复接受；删除 DB 覆盖值 → 最小长度
  回落默认 8（脏值同语义：5/65/非整数不落库）；
- 审计：策略变更 PUT /api/settings/security 走既有 update/setting 路径，
  detail.values 含 password_min_length / password_require_complex。

隔离库：tmp_path 临时 SQLite（不落 /tmp 固定路径，随测试临时目录清理）。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（init_db 自动建默认管理员）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret-0123456789abcdef")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


def _login(client, username: str = "admin", password: str = "admin123"):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _admin_token(client) -> str:
    r = _login(client)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _create_user(client, token: str, username: str, password: str = "pass123456", is_admin: bool = False):
    return client.post(
        "/api/users",
        json={"username": username, "password": password, "is_admin": is_admin},
        headers=_auth(token),
    )


def _set_policy(client, token: str, values: dict) -> dict:
    r = client.put("/api/settings/security", json=values, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


# ============ 一、默认值（策略未配置：最小长度 8 / 不要求复杂） ============

def test_policy_defaults_and_me_reflect(client):
    """GET /api/settings/security 回显默认 password_min_length=8 / require_complex=false；
    /auth/me 对普通用户同样回显（改密页动态提示的数据源，无需管理员权限）。"""
    admin = _admin_token(client)
    r = client.get("/api/settings/security", headers=_auth(admin))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["password_min_length"] == 8, body
    assert body["password_require_complex"] is False, body
    # 与既有锁定阈值键共存（部分更新语义不受影响）
    assert body["login_fail_limit"] == 5 and body["login_lock_minutes"] == 10, body

    # 普通用户 /auth/me 同样能读到当前生效策略（无需管理员权限）
    assert _create_user(client, admin, "bob").status_code == 201
    r = _login(client, "bob", "pass123456")
    assert r.status_code == 200, r.text
    bob_tok = r.json()["access_token"]
    r = client.get("/api/auth/me", headers=_auth(bob_tok))
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["password_min_length"] == 8 and me["password_require_complex"] is False, me


# ============ 二、最小长度生效（含边界 6/8） ============

def test_min_length_default_8_blocks_7_chars(client):
    """默认最小长度 8：7 位建号 422（文案随策略），8 位成功。"""
    admin = _admin_token(client)
    r = _create_user(client, admin, "seven", password="abc1234")
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "密码至少 8 位", r.text

    r = _create_user(client, admin, "eight", password="abc12345")
    assert r.status_code == 201, r.text
    # 落库可正常登录
    r = _login(client, "eight", "abc12345")
    assert r.status_code == 200, r.text


def test_min_length_lower_bound_6(client):
    """调低到 6：6 位建号成功；5 位仍被 schema 硬底 422 拦截（6 位是系统下限）。"""
    admin = _admin_token(client)
    body = _set_policy(client, admin, {"password_min_length": 6})
    assert body["password_min_length"] == 6, body

    r = _create_user(client, admin, "six", password="abc123")
    assert r.status_code == 201, r.text
    r = _login(client, "six", "abc123")
    assert r.status_code == 200, r.text

    r = _create_user(client, admin, "five", password="abc12")
    assert r.status_code == 422, r.text  # pydantic min_length=6 硬底


def test_min_length_raised_to_10(client):
    """调高到 10：9 位 422、10 位成功；改密入口同步生效。"""
    admin = _admin_token(client)
    body = _set_policy(client, admin, {"password_min_length": 10})
    assert body["password_min_length"] == 10, body

    r = _create_user(client, admin, "nine", password="abcdefghi")
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "密码至少 10 位", r.text
    r = _create_user(client, admin, "ten", password="abcdefghij")
    assert r.status_code == 201, r.text

    # 改密入口同策略：9 位新密码 422
    r = _login(client, "ten", "abcdefghij")
    tok = r.json()["access_token"]
    r = client.post(
        "/api/me/password",
        json={"old_password": "abcdefghij", "new_password": "abcdefghi"},
        headers=_auth(tok),
    )
    assert r.status_code == 422, r.text


# ============ 三、复杂度开关：四类字符至少 3 类 ============

def test_complexity_requires_3_of_4_classes(client):
    """开启复杂度：2 类拒绝；3 类任意组合（含符号类）通过；未开启时 2 类兼容放行。"""
    admin = _admin_token(client)
    # 未开启：2 类（小写+数字）放行（兼容存量环境）
    r = _create_user(client, admin, "simple", password="abcdef12")
    assert r.status_code == 201, r.text

    _set_policy(client, admin, {"password_require_complex": True})

    # 2 类（小写+数字）拒绝
    r = _create_user(client, admin, "two1", password="abcdef12")
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "密码需包含大写字母、小写字母、数字、符号中的至少 3 类", r.text
    # 2 类（小写+大写）拒绝
    r = _create_user(client, admin, "two2", password="ABCDabcd")
    assert r.status_code == 422, r.text

    # 3 类：大写+小写+数字
    r = _create_user(client, admin, "three1", password="Abcd1234")
    assert r.status_code == 201, r.text
    # 3 类：大写+小写+符号（无数字）
    r = _create_user(client, admin, "three2", password="Abcd!@#$")
    assert r.status_code == 201, r.text
    # 3 类：小写+数字+符号（无大写）
    r = _create_user(client, admin, "three3", password="abcd12!@")
    assert r.status_code == 201, r.text
    # 3 类：大写+数字+符号（无小写）
    r = _create_user(client, admin, "three4", password="ABCD12!@")
    assert r.status_code == 201, r.text


# ============ 四、各入口一致性（开启复杂度 + 最小长度 8） ============

def test_all_entries_share_policy(client):
    """改密 / 建号 / 管理员重置 / 批量导入显式密码统一受策略约束；
    批量导入服务端生成的一次性密码豁免复杂度。"""
    admin = _admin_token(client)
    _set_policy(client, admin, {"password_min_length": 8, "password_require_complex": True})
    # 先建一个强密码用户
    assert _create_user(client, admin, "alice", password="Abcd1234").status_code == 201

    # 1) 改密：弱新密码 422，强新密码 200
    r = _login(client, "alice", "Abcd1234")
    alice_tok = r.json()["access_token"]
    r = client.post(
        "/api/me/password",
        json={"old_password": "Abcd1234", "new_password": "abcdef12"},
        headers=_auth(alice_tok),
    )
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "密码需包含大写字母、小写字母、数字、符号中的至少 3 类", r.text
    r = client.post(
        "/api/me/password",
        json={"old_password": "Abcd1234", "new_password": "Newpwd123"},
        headers=_auth(alice_tok),
    )
    assert r.status_code == 200, r.text

    # 2) 管理员重置：弱密码 422，强密码 200（重置不改变 must_change 语义，仅校验策略）
    alice_id = _user_id(client, admin, "alice")
    r = client.patch(f"/api/users/{alice_id}", json={"password": "abcdef12"}, headers=_auth(admin))
    assert r.status_code == 422, r.text
    r = client.patch(f"/api/users/{alice_id}", json={"password": "Newpwd123"}, headers=_auth(admin))
    assert r.status_code == 200, r.text

    # 3) 批量导入：显式弱密码行失败 / 显式强密码行成功 / 空密码（服务端生成）成功豁免复杂度
    r = client.post(
        "/api/users/batch-import",
        json={"rows": [
            {"username": "impweak", "password": "abcdef12"},   # 2 类 → 行失败
            {"username": "impstrong", "password": "Abcd1234"},  # 3 类 → 成功
            {"username": "impgen"},                              # 生成密码 → 豁免复杂度
        ]},
        headers=_auth(admin),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert [c["username"] for c in body["created"]] == ["impstrong", "impgen"], body
    assert body["errors"] == [{"row": 1, "reason": "密码需包含大写字母、小写字母、数字、符号中的至少 3 类"}], body
    # 生成密码行：明文 ≥12 位（token_urlsafe(12)），且首登 must_change_password=True
    gen_pwd = next(c["password"] for c in body["created"] if c["username"] == "impgen")
    assert len(gen_pwd) >= 12, gen_pwd
    r = _login(client, "impgen", gen_pwd)
    assert r.status_code == 200 and r.json()["must_change_password"] is True, r.text


def _user_id(client, admin: str, username: str) -> int:
    users = client.get("/api/users", headers=_auth(admin)).json()
    return next(u["id"] for u in users if u["username"] == username)


# ============ 五、关闭后回落 ============

def test_complexity_off_rolls_back(client):
    """关闭复杂度开关：2 类密码恢复接受（行为与引入前一致）；DB 覆盖删除后最小长度回落默认 8。"""
    admin = _admin_token(client)
    _set_policy(client, admin, {"password_require_complex": True})
    r = _create_user(client, admin, "blocked", password="abcdef12")
    assert r.status_code == 422, r.text

    _set_policy(client, admin, {"password_require_complex": False})
    r = _create_user(client, admin, "allowed", password="abcdef12")
    assert r.status_code == 201, r.text

    # 最小长度：调 10 后直接删 DB 覆盖值 → 回落默认 8（7 位拒绝 / 8 位通过）
    _set_policy(client, admin, {"password_min_length": 10})
    assert _create_user(client, admin, "len9", password="abcdefghi").status_code == 422
    from app.db import SessionLocal
    from app.models import AppSetting
    with SessionLocal() as db:
        row = db.get(AppSetting, "password_min_length")
        db.delete(row)
        db.commit()
    r = client.get("/api/settings/security", headers=_auth(admin))
    assert r.json()["password_min_length"] == 8, r.text
    assert _create_user(client, admin, "len7", password="abc1234").status_code == 422
    assert _create_user(client, admin, "len8", password="abc12345").status_code == 201


def test_invalid_policy_values_not_persisted(client):
    """值域校验：5 / 65 由 schema ge=6/le=64 直接 422 拦截不落库（与限流阈值同款语义）；
    复杂开关与 require_2fa 同款：pydantic lax 模式会把 "yes"/"true" 等强转为 bool。"""
    admin = _admin_token(client)
    r = client.put("/api/settings/security", json={"password_min_length": 5}, headers=_auth(admin))
    assert r.status_code == 422, r.text
    r = client.put("/api/settings/security", json={"password_min_length": 65}, headers=_auth(admin))
    assert r.status_code == 422, r.text
    # 复杂开关字符串：pydantic lax 布尔强转（与 require_2fa 行为一致），可落库
    r = client.put("/api/settings/security", json={"password_require_complex": "yes"}, headers=_auth(admin))
    assert r.status_code == 200, r.text
    assert r.json()["password_require_complex"] is True, r.text
    # 越界值被拒后最小长度保持默认 8
    r = client.get("/api/settings/security", headers=_auth(admin))
    body = r.json()
    assert body["password_min_length"] == 8, body


# ============ 六、审计留痕（既有 settings_update 等效路径） ============

def test_policy_change_audited(client):
    """策略变更走既有 update/setting 审计：detail.values 含 password_min_length / require_complex。"""
    admin = _admin_token(client)
    _set_policy(client, admin, {"password_min_length": 10, "password_require_complex": True})

    r = client.get("/api/admin/audit-logs?action=update&resource=setting", headers=_auth(admin))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    hit = next(
        (
            d
            for i in items
            if (d := i["detail"]).get("key") == "security"
            and d.get("values", {}).get("password_min_length") == 10
            and d.get("values", {}).get("password_require_complex") is True
        ),
        None,
    )
    assert hit is not None, items
    assert hit["requested"] == {"password_min_length": 10, "password_require_complex": True}, hit
