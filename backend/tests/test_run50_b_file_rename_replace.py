"""Run50-B 文件资产重命名与替换上传——引用不丢（CSV 每日更新场景）。

覆盖：
- PATCH  /api/files/{id} 重命名：成功（id 不变、列表同步）、审计 action=rename
  带 old_name/new_name；扩展名不一致 422（换后缀会改变运行期解析行为）；
  允许重名（同名文件并存，前端提示不阻断）；空名/超长 422；越权 404；
  不存在 404；未登录 401；
- POST   /api/files/{id}/replace 替换上传：成功（文件 id 不变、size/content
  更新、preview 内容变化、updated_at 刷新、审计 action=replace 带新旧大小）；
  扩展名不一致 422；内容为空/损坏 422；越权 404；不存在 404；未登录 401；
- 引用不丢端到端：excel_source 流程引用文件 → 替换后 debug-run 输出用新数据
  （文件 id 不变 → 流程节点无需改动）。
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


def _upload(client, token: str, filename: str, content: bytes) -> dict:
    r = client.post(
        "/api/files",
        files={"file": (filename, content, "text/csv")},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _rename(client, token: str, file_id: int, filename: str):
    return client.patch(f"/api/files/{file_id}", json={"filename": filename}, headers=_auth(token))


def _replace(client, token: str, file_id: int, filename: str, content: bytes):
    return client.post(
        f"/api/files/{file_id}/replace",
        files={"file": (filename, content, "text/csv")},
        headers=_auth(token),
    )


def _preview(client, token: str, file_id: int) -> dict:
    r = client.get(f"/api/files/{file_id}/preview?rows=10", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _audit_rows(client, token: str, action: str) -> list[dict]:
    r = client.get(f"/api/admin/audit-logs?action={action}&resource=file", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


def _create_user(client, token: str, username: str) -> None:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text


def _make_xlsx_bytes(sheet_name: str = "一月") -> bytes:
    """真实 xlsx 字节（上传接口先解析校验，假字节会被 422 拦截）。"""
    import io

    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = sheet_name
    ws.append(["name", "amount"])
    ws.append(["Alice", 100])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _excel_flow_dsl(file_id) -> dict:
    """excel_source → 输出 的流程 DSL。"""
    return {
        "nodes": [
            {"id": "n1", "type": "excel_source", "label": "Excel 数据", "config": {"file_id": file_id, "filename": "订单.csv"}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _debug_run_records(client, token: str, flow_id: int) -> list[dict]:
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["node_status"]["n1"] == "ok", body.get("node_errors")
    return body["node_outputs"]["n2"]["records"]


# ---------- PATCH 重命名 ----------

def test_rename_success_and_audit(client):
    """重命名成功：id 不变、文件名更新、列表同步；审计 action=rename 留痕。"""
    token = _login(client)
    f = _upload(client, token, "订单.csv", b"name,amount\nAlice,100\n")

    r = _rename(client, token, f["id"], "订单_2026-08-13.csv")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == f["id"]  # id 不变
    assert body["filename"] == "订单_2026-08-13.csv"
    assert body["size"] == f["size"]  # 内容不动

    rows = client.get("/api/files", headers=_auth(token)).json()
    assert [x["filename"] for x in rows] == ["订单_2026-08-13.csv"]
    assert rows[0]["id"] == f["id"]

    logs = _audit_rows(client, token, "rename")
    assert logs, "应有 rename 审计行"
    latest = logs[0]
    assert latest["resource_id"] == f["id"]
    assert latest["detail"]["old_name"] == "订单.csv"
    assert latest["detail"]["new_name"] == "订单_2026-08-13.csv"


def test_rename_extension_mismatch_422(client):
    """改扩展名 422：.csv → .xlsx 会改变解析路径，文件名保持原样。"""
    token = _login(client)
    f = _upload(client, token, "订单.csv", b"name,amount\nAlice,100\n")

    r = _rename(client, token, f["id"], "订单.xlsx")
    assert r.status_code == 422, r.text
    assert "扩展名" in r.json()["detail"]

    rows = client.get("/api/files", headers=_auth(token)).json()
    assert rows[0]["filename"] == "订单.csv"


def test_rename_duplicate_allowed(client):
    """允许重名（前端弹窗提示，不阻断）：两个文件可以叫同一个名字。"""
    token = _login(client)
    fa = _upload(client, token, "a.csv", b"x,y\n1,2\n")
    _upload(client, token, "b.csv", b"x,y\n3,4\n")

    r = _rename(client, token, fa["id"], "b.csv")
    assert r.status_code == 200, r.text
    names = [x["filename"] for x in client.get("/api/files", headers=_auth(token)).json()]
    assert names.count("b.csv") == 2


def test_rename_blank_and_long_422(client):
    """空名 / 超长名 422（FileRename schema 与显式空串校验双保险）。"""
    token = _login(client)
    f = _upload(client, token, "a.csv", b"x,y\n1,2\n")

    r = _rename(client, token, f["id"], "   ")
    assert r.status_code == 422
    r = _rename(client, token, f["id"], "")
    assert r.status_code == 422
    r = _rename(client, token, f["id"], "x" * 257 + ".csv")
    assert r.status_code == 422


def test_rename_ownership_404(client):
    """越权重命名他人文件 → 404（get_owned_or_404 不泄露存在性）。"""
    admin = _login(client)
    _create_user(client, admin, "user_a")
    _create_user(client, admin, "user_b")
    token_a = _login(client, "user_a", "pass123456")
    token_b = _login(client, "user_b", "pass123456")
    fa = _upload(client, token_a, "a.csv", b"x,y\n1,2\n")

    r = _rename(client, token_b, fa["id"], "b.csv")
    assert r.status_code == 404
    # 管理员可改（隔离口径：管理员全量可见）
    r = _rename(client, admin, fa["id"], "admin改.csv")
    assert r.status_code == 200


def test_rename_nonexistent_404_and_unauth_401(client):
    """不存在 404；未登录 401。"""
    token = _login(client)
    r = _rename(client, token, 99999, "x.csv")
    assert r.status_code == 404
    r = client.patch("/api/files/1", json={"filename": "x.csv"})
    assert r.status_code == 401


# ---------- POST 替换 ----------

def test_replace_success_id_unchanged_content_updated(client):
    """替换成功：文件 id 不变、size/content 更新、preview 显示新内容、
    updated_at 刷新、审计 action=replace 带新旧大小。"""
    token = _login(client)
    v1 = b"name,amount\nAlice,100\n"
    v2 = b"name,amount\nAlice,100\nCarol,300\n"  # 大小不同 + 多一行
    f = _upload(client, token, "订单.csv", v1)
    assert f["size"] == len(v1)
    assert f["updated_at"] is not None

    r = _replace(client, token, f["id"], "订单.csv", v2)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == f["id"]  # 引用不丢：id 不变
    assert body["filename"] == "订单.csv"
    assert body["size"] == len(v2)
    assert body["created_at"] == f["created_at"]  # 创建时间不变

    # preview 反映新内容
    pv = _preview(client, token, f["id"])
    assert pv["total"] == 2
    assert pv["records"][1]["name"] == "Carol"
    assert pv["records"][1]["amount"] == 300

    logs = _audit_rows(client, token, "replace")
    assert logs, "应有 replace 审计行"
    latest = logs[0]
    assert latest["resource_id"] == f["id"]
    assert latest["detail"]["old_size"] == len(v1)
    assert latest["detail"]["new_size"] == len(v2)


def test_replace_xlsx_sheet_names_reparsed(client):
    """xlsx 替换后 sheet_names 重新解析（派生数据保留逻辑：不是沿用旧值）。"""
    token = _login(client)
    f = _upload(client, token, "报表.xlsx", _make_xlsx_bytes("一月"))
    assert f["sheet_names"] == ["一月"]

    r = _replace(client, token, f["id"], "报表.xlsx", _make_xlsx_bytes("二月"))
    assert r.status_code == 200, r.text
    assert r.json()["sheet_names"] == ["二月"]


def test_replace_extension_mismatch_422(client):
    """替换文件扩展名与原文件不一致 → 422，原内容不动。"""
    token = _login(client)
    f = _upload(client, token, "订单.csv", b"name,amount\nAlice,100\n")

    r = _replace(client, token, f["id"], "订单.xlsx", b"not really xlsx")
    assert r.status_code == 422, r.text
    assert "扩展名" in r.json()["detail"]

    # 原内容不受影响
    pv = _preview(client, token, f["id"])
    assert pv["total"] == 1


def test_replace_empty_and_broken_422(client):
    """空内容 / 损坏文件 422（复用上传解析校验）。"""
    token = _login(client)
    f = _upload(client, token, "订单.csv", b"name,amount\nAlice,100\n")

    r = _replace(client, token, f["id"], "订单.csv", b"")
    assert r.status_code == 422
    assert "为空" in r.json()["detail"]

    # 损坏文件：换 .xlsx 先上传合法文件，再用垃圾字节替换（openpyxl 解析必失败）
    fx = _upload(client, token, "报表.xlsx", _make_xlsx_bytes())
    r = _replace(client, token, fx["id"], "报表.xlsx", b"\x00\x01\x02not-a-zip")
    assert r.status_code == 422, r.text
    assert "解析失败" in r.json()["detail"]


def test_replace_ownership_nonexistent_404(client):
    """越权替换他人文件 → 404；不存在 → 404；未登录 → 401。"""
    admin = _login(client)
    _create_user(client, admin, "user_a")
    _create_user(client, admin, "user_b")
    token_a = _login(client, "user_a", "pass123456")
    token_b = _login(client, "user_b", "pass123456")
    fa = _upload(client, token_a, "a.csv", b"x,y\n1,2\n")

    r = _replace(client, token_b, fa["id"], "a.csv", b"x,y\n9,9\n")
    assert r.status_code == 404
    r = _replace(client, token_a, 99999, "a.csv", b"x,y\n1,2\n")
    assert r.status_code == 404
    r = client.post("/api/files/1/replace", files={"file": ("a.csv", b"x,y\n1,2\n", "text/csv")})
    assert r.status_code == 401


# ---------- 引用不丢端到端：替换后流程跑新数据 ----------

def test_referenced_flow_runs_new_data_after_replace(client):
    """核心验收：excel_source 流程引用文件 → 替换后 debug-run 输出用新数据。"""
    token = _login(client)
    v1 = b"name,amount\nAlice,100\n"
    v2 = b"name,amount\nAlice,100\nCarol,300\nDave,400\n"
    f = _upload(client, token, "订单.csv", v1)

    r = client.post("/api/flows", json={"name": "订单流程", "dsl": _excel_flow_dsl(f["id"])}, headers=_auth(token))
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]

    # 替换前：只有 Alice
    recs = _debug_run_records(client, token, flow_id)
    assert len(recs) == 1 and recs[0]["name"] == "Alice"

    # 替换（id 不变）
    r = _replace(client, token, f["id"], "订单.csv", v2)
    assert r.status_code == 200 and r.json()["id"] == f["id"]

    # 替换后：流程无需任何改动，直接用新数据
    recs = _debug_run_records(client, token, flow_id)
    assert len(recs) == 3
    assert [x["name"] for x in recs] == ["Alice", "Carol", "Dave"]
    # 引用计数不受影响（refs 依旧命中）
    r = client.get(f"/api/files/{f['id']}/refs", headers=_auth(token))
    assert r.status_code == 200 and r.json()["total"] == 1
