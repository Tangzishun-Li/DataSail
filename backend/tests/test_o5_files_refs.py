"""O5：文件资产删除保护——refs 引用查询 + DELETE 409 拦截（excel_source 节点）。

覆盖：
- GET  /api/files/{id}/refs：命中（excel_source config.file_id 匹配）/ 未命中 /
  字符串 file_id 兼容 / 越权 404（他人文件）；
- DELETE /api/files/{id}：无引用 204；有引用 409 且 detail 含流程名；
  ?force=true 显式确认后 204；
- GET /api/files：列表携带 ref_count 引用数徽标（一个流程引用多次只计 1）。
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


def _csv_bytes(text: str = "name,amount\nAlice,100\nBob,200.5\n") -> bytes:
    return text.encode("utf-8")


def _upload(client, token: str, filename: str = "数据.csv") -> int:
    r = client.post(
        "/api/files",
        files={"file": (filename, _csv_bytes(), "text/csv")},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _excel_flow_dsl(file_id) -> dict:
    """excel_source → 输出 的流程 DSL（file_id 支持数字或字符串存法）。"""
    return {
        "nodes": [
            {"id": "n1", "type": "excel_source", "label": "Excel 数据", "config": {"file_id": file_id, "filename": "数据.csv"}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _create_user(client, token: str, username: str) -> None:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text


def test_file_refs_miss_and_delete_204(client):
    """未命中：refs 返回 total=0；DELETE 无引用直接 204。"""
    token = _login(client)
    file_id = _upload(client, token)

    r = client.get(f"/api/files/{file_id}/refs", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"total": 0, "flows": []}

    r = client.delete(f"/api/files/{file_id}", headers=_auth(token))
    assert r.status_code == 204, r.text

    # 已删除：再查 refs → 404
    r = client.get(f"/api/files/{file_id}/refs", headers=_auth(token))
    assert r.status_code == 404


def test_file_refs_hit_and_delete_409_then_force(client):
    """命中：refs 列出引用流程；DELETE 被 409 拦截且 detail 含流程名；force 后 204。"""
    token = _login(client)
    file_id = _upload(client, token)

    r = client.post("/api/flows", json={"name": "引用该文件的流程", "dsl": _excel_flow_dsl(file_id)}, headers=_auth(token))
    assert r.status_code == 201, r.text

    r = client.get(f"/api/files/{file_id}/refs", headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total"] == 1
    assert data["flows"] == [{"id": data["flows"][0]["id"], "name": "引用该文件的流程"}]

    # 无 force：409 且 detail 含流程名
    r = client.delete(f"/api/files/{file_id}", headers=_auth(token))
    assert r.status_code == 409, r.text
    assert "引用该文件的流程" in r.json()["detail"]

    # 显式确认（force=true）：删除成功，文件不再存在
    r = client.delete(f"/api/files/{file_id}?force=true", headers=_auth(token))
    assert r.status_code == 204, r.text
    r = client.get(f"/api/files/{file_id}/refs", headers=_auth(token))
    assert r.status_code == 404


def test_file_refs_other_user_404(client):
    """越权：普通用户查他人文件的 refs / 删除 → 统一 404（不泄露存在性）。"""
    admin_token = _login(client)
    _create_user(client, admin_token, "bob")
    bob_token = _login(client, "bob", "pass123456")

    file_id = _upload(client, admin_token)  # admin 的文件
    r = client.post("/api/flows", json={"name": "管理员流程", "dsl": _excel_flow_dsl(file_id)}, headers=_auth(admin_token))
    assert r.status_code == 201, r.text

    r = client.get(f"/api/files/{file_id}/refs", headers=_auth(bob_token))
    assert r.status_code == 404
    r = client.delete(f"/api/files/{file_id}", headers=_auth(bob_token))
    assert r.status_code == 404
    r = client.delete(f"/api/files/{file_id}?force=true", headers=_auth(bob_token))
    assert r.status_code == 404

    # 普通用户列表也看不到他人文件
    r = client.get("/api/files", headers=_auth(bob_token))
    assert r.status_code == 200
    assert all(f["id"] != file_id for f in r.json())


def test_file_list_ref_count_and_string_file_id(client):
    """列表引用数徽标：被引用文件 ref_count=1（字符串 file_id 兼容），未引用=0；
    非 excel_source 节点的 file_id 不计入。"""
    token = _login(client)
    ref_file = _upload(client, token, "被引用.csv")
    free_file = _upload(client, token, "游离.csv")

    # 字符串 file_id 存法（导入文件场景）+ 一个无关类型节点也带 file_id 但不计数
    dsl = {
        "nodes": [
            {"id": "n1", "type": "excel_source", "label": "Excel", "config": {"file_id": str(ref_file)}},
            {"id": "n2", "type": "http_source", "label": "HTTP", "config": {"file_id": 999999}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n3"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    r = client.post("/api/flows", json={"name": "字符串引用流程", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text

    r = client.get("/api/files", headers=_auth(token))
    assert r.status_code == 200
    by_id = {f["id"]: f for f in r.json()}
    assert by_id[ref_file]["ref_count"] == 1
    assert by_id[free_file]["ref_count"] == 0

    # refs 接口同样识别字符串存法
    r = client.get(f"/api/files/{ref_file}/refs", headers=_auth(token))
    assert r.json()["total"] == 1
    assert r.json()["flows"][0]["name"] == "字符串引用流程"
