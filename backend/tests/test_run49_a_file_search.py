"""Run49-A 文件资产页搜索与排序——GET /api/files 的 keyword / sort / order 参数。

覆盖：
- keyword：文件名子串命中 / 未命中 / 空串与纯空白等同不传；
  通配符转义——% _ \\ 按字面量匹配（搜「100%」不会退化成匹配全部）；
  大小写不敏感（SQLite ILIKE）；
- sort：filename / created_at / size 三键 asc/desc（上传即创建，created_at
  单调递增，三种排序互不相同以验证真正生效）；
- 无参请求行为不变：默认 created_at 倒序（与原 id desc 序等价）；
- 归属隔离不破：keyword/sort 只作用于当前用户可见文件（普通用户仅自己，
  管理员全量）；
- 非法 sort/order 值 422；未登录 401。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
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


def _upload(client, token: str, filename: str, content: bytes | None = None) -> dict:
    if content is None:
        content = b"name,amount\nAlice,100\n"
    if filename.lower().endswith(".xlsx"):
        # 真实 xlsx 字节（上传接口会先解析校验，假字节会被 422 拦截）
        import io

        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        assert ws is not None
        ws.append(["name", "amount"])
        ws.append(["Alice", 100])
        buf = io.BytesIO()
        wb.save(buf)
        content = buf.getvalue()
    r = client.post(
        "/api/files",
        files={"file": (filename, content, "text/csv")},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _list(client, token: str, **params) -> list[dict]:
    r = client.get("/api/files", params=params or None, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _names(client, token: str, **params) -> list[str]:
    return [f["filename"] for f in _list(client, token, **params)]


def _create_user(client, token: str, username: str) -> None:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text


# ---------- keyword：命中 / 未命中 / 空白 / 大小写 ----------

def test_keyword_hit_miss_and_blank(client):
    token = _login(client)
    _upload(client, token, "销售数据.csv")
    _upload(client, token, "员工名单.csv")
    _upload(client, token, "月度报表.xlsx")

    assert _names(client, token, keyword="销售") == ["销售数据.csv"]
    assert _names(client, token, keyword="数据") == ["销售数据.csv"]
    assert _names(client, token, keyword="报表") == ["月度报表.xlsx"]
    assert _names(client, token, keyword="不存在") == []
    # 空串 / 纯空白等同不传：返回全部
    assert len(_names(client, token, keyword="")) == 3
    assert len(_names(client, token, keyword="   ")) == 3
    # 大小写不敏感（ASCII）
    _upload(client, token, "Alpha.csv")
    assert _names(client, token, keyword="ALPHA") == ["Alpha.csv"]


# ---------- keyword：通配符 % _ \\ 转义按字面量 ----------

def test_keyword_escape_wildcards(client):
    token = _login(client)
    _upload(client, token, "100%.csv")
    _upload(client, token, "100x.csv")
    _upload(client, token, "a_b.csv")
    _upload(client, token, "axb.csv")
    _upload(client, token, "back\\slash.csv")

    # % 字面：只命中 100%.csv，不得退化成匹配全部 / 命中 100x.csv
    assert _names(client, token, keyword="100%") == ["100%.csv"]
    # _ 字面：只命中 a_b.csv，不得命中 axb.csv
    assert _names(client, token, keyword="a_b") == ["a_b.csv"]
    # \\ 字面：只命中含反斜杠的文件
    assert _names(client, token, keyword="\\") == ["back\\slash.csv"]


# ---------- sort：三键升降序（创建顺序与名称/大小序错开，验证排序真实生效） ----------

def test_sort_three_keys_asc_desc(client):
    token = _login(client)
    # 上传顺序 beta(32B) → alpha(22B) → gamma(42B)：created_at 序与 filename/size 序互不相同
    beta = _upload(client, token, "beta.csv", b"name,amount\nAlice,100\nBob,200.5\n")
    alpha = _upload(client, token, "alpha.csv", b"name,amount\nAlice,100\n")
    gamma = _upload(client, token, "gamma.csv", b"name,amount\nAlice,100\nBob,200.5\nCarol,300\n")
    assert len({beta["size"], alpha["size"], gamma["size"]}) == 3  # 大小互不相同

    # created_at：上传序（默认倒序 = 逆上传序）
    assert _names(client, token, sort="created_at", order="asc") == ["beta.csv", "alpha.csv", "gamma.csv"]
    assert _names(client, token, sort="created_at", order="desc") == ["gamma.csv", "alpha.csv", "beta.csv"]
    # filename：字典序
    assert _names(client, token, sort="filename", order="asc") == ["alpha.csv", "beta.csv", "gamma.csv"]
    assert _names(client, token, sort="filename", order="desc") == ["gamma.csv", "beta.csv", "alpha.csv"]
    # size：从小到大 / 从大到小
    assert _names(client, token, sort="size", order="asc") == ["alpha.csv", "beta.csv", "gamma.csv"]
    assert _names(client, token, sort="size", order="desc") == ["gamma.csv", "beta.csv", "alpha.csv"]


# ---------- 无参请求行为不变：默认 created_at 倒序 ----------

def test_no_param_default_created_at_desc(client):
    token = _login(client)
    a = _upload(client, token, "a1.csv")
    b = _upload(client, token, "b2.csv")
    c = _upload(client, token, "c3.csv")

    plain = _list(client, token)
    explicit = _list(client, token, sort="created_at", order="desc")
    assert [f["id"] for f in plain] == [c["id"], b["id"], a["id"]]
    assert [f["id"] for f in plain] == [f["id"] for f in explicit]
    # 默认序与显式 filename asc 不同（证明不是恒按 id）
    assert [f["id"] for f in plain] != [f["id"] for f in _list(client, token, sort="filename", order="asc")]


# ---------- 归属隔离：keyword/sort 不破隔离 ----------

def test_ownership_isolation_with_keyword_sort(client):
    admin = _login(client)
    _create_user(client, admin, "user_a")
    _create_user(client, admin, "user_b")
    token_a = _login(client, "user_a", "pass123456")
    token_b = _login(client, "user_b", "pass123456")

    fa1 = _upload(client, token_a, "销售数据.csv")
    fa2 = _upload(client, token_a, "采购数据.csv")
    fa3 = _upload(client, token_a, "员工名单.csv")
    fb = _upload(client, token_b, "销售汇总.csv")

    # B 的 keyword 只搜自己的文件：看不到 A 的「销售数据.csv」，只命中自己的
    assert _names(client, token_b, keyword="销售") == ["销售汇总.csv"]
    # A 的 keyword 命中自己两个
    assert _names(client, token_b, keyword="采购") == []
    assert sorted(_names(client, token_a, keyword="数据")) == ["采购数据.csv", "销售数据.csv"]
    # B 的排序只作用于自己的文件
    assert _names(client, token_b, sort="filename", order="asc") == ["销售汇总.csv"]
    # 管理员全量：keyword 跨用户命中，排序也跨用户
    all_sales = _names(client, admin, keyword="销售")
    assert len(all_sales) == 2 and "销售数据.csv" in all_sales and "销售汇总.csv" in all_sales
    assert [f["id"] for f in _list(client, admin, sort="filename", order="asc")] == [
        f["id"] for f in sorted(
            [fa1, fa2, fa3, fb], key=lambda f: f["filename"]
        )
    ]


# ---------- 非法参数 / 未登录 ----------

def test_invalid_sort_order_422(client):
    token = _login(client)
    r = client.get("/api/files", params={"sort": "bogus"}, headers=_auth(token))
    assert r.status_code == 422
    r = client.get("/api/files", params={"order": "sideways"}, headers=_auth(token))
    assert r.status_code == 422
    r = client.get("/api/files", params={"sort": "created_at", "order": "bogus"}, headers=_auth(token))
    assert r.status_code == 422


def test_unauthorized_401(client):
    r = client.get("/api/files")
    assert r.status_code == 401
    r = client.get("/api/files", params={"keyword": "x", "sort": "filename", "order": "asc"})
    assert r.status_code == 401
