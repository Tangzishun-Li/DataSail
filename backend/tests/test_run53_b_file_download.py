"""Run53-B 文件资产下载——GET /api/files/{id}/download（单文件）+ POST /api/files/batch-download（批量 zip）。

覆盖（验收口径）：
- 单文件：200 + Content-Disposition 原文件名（含中文 filename*）+ 正确 Content-Type
  （按扩展名推断，未知类型 application/octet-stream）+ body 与上传一致；审计落库；
- 单文件越权 404（他人文件与不存在统一 404，不泄露存在性）；内容缺失（BLOB 存库
  场景的「磁盘缺失」等价语义）→ 404；
- 批量：zip 打包含 N 个文件且文件名/内容正确（ZIP_STORED 存储原字节不转码）；
  重名自动加序号后缀；重复 id 去重；空/超限 422；越权/不存在/缺失条目 skipped
  并在响应头 X-Download-Details 报告（与 Run51-D batch-delete 的 skipped 语义一致）；
  全部被跳过 → 404；审计一行 file_download_batch 带 count/skipped。
"""
from __future__ import annotations

import io
import json
import zipfile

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


def _upload(client, token: str, filename: str = "数据.csv", content: bytes | None = None) -> dict:
    r = client.post(
        "/api/files",
        files={"file": (filename, content if content is not None else _csv_bytes(), "text/csv")},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _create_user(client, token: str, username: str) -> None:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text


def _unzip(data: bytes) -> dict[str, bytes]:
    """解包 zip 字节 → {文件名: 内容}（保持 ZIP_STORED 原字节）。"""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return {info.filename: zf.read(info) for info in zf.infolist()}


def _zip_compress_types(data: bytes) -> list[int]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return [info.compress_type for info in zf.infolist()]


# ---------- 单文件下载 ----------

def test_single_download_ok(client):
    """200 + Content-Disposition 原文件名（中文走 filename*）+ Content-Type text/csv + body 一致；审计落库。"""
    token = _login(client)
    content = _csv_bytes("name,amount\n甲,1\n乙,2\n")
    fa = _upload(client, token, "订单数据.csv", content)

    r = client.get(f"/api/files/{fa['id']}/download", headers=_auth(token))
    assert r.status_code == 200
    assert r.content == content
    # Content-Disposition：attachment + 原始上传名（中文经 RFC 5987 filename* 编码）
    cd = r.headers["content-disposition"]
    assert cd.startswith("attachment")
    assert "filename*=UTF-8''" in cd
    assert "订单数据.csv" in __import__("urllib.parse").parse.unquote(cd)
    # text/* 类型 Starlette 会补 charset=utf-8，按前缀断言
    assert r.headers["content-type"].startswith("text/csv")

    # 审计：action=file_download / resource=file，resource_id=file id，detail 带文件名
    logs = client.get(
        "/api/admin/audit-logs?action=file_download&resource=file", headers=_auth(token)
    ).json()["items"]
    assert len(logs) == 1
    row = logs[0]
    assert row["resource_id"] == fa["id"]
    assert row["detail"]["filename"] == "订单数据.csv"
    assert row["detail"]["username"] == "admin"


def test_single_download_not_found_and_forbidden_404(client):
    """不存在 404；他人文件 404（与不存在统一，不泄露存在性）。"""
    admin_token = _login(client)
    _create_user(client, admin_token, "bob53b")
    bob_token = _login(client, "bob53b", "pass123456")

    r = client.get("/api/files/999999/download", headers=_auth(admin_token))
    assert r.status_code == 404

    fa = _upload(client, admin_token, "admin.csv")
    r = client.get(f"/api/files/{fa['id']}/download", headers=_auth(bob_token))
    assert r.status_code == 404


def test_single_download_missing_content_404(client):
    """内容缺失（BLOB 存库场景的「磁盘缺失」等价语义）→ 404。"""
    token = _login(client)
    fa = _upload(client, token, "A.csv")

    from app import db as db_module
    from app.models import FileAsset

    with db_module.SessionLocal() as s:
        asset = s.get(FileAsset, fa["id"])
        assert asset is not None
        # content 列 NOT NULL，用空字节模拟「内容缺失」（端点按 falsy 判定 404）
        asset.content = b""
        s.commit()

    r = client.get(f"/api/files/{fa['id']}/download", headers=_auth(token))
    assert r.status_code == 404


def test_single_download_unknown_ext_octet_stream(client):
    """未知扩展名 → application/octet-stream（直插库构造，绕过上传的扩展名白名单）。"""
    token = _login(client)

    from app import db as db_module
    from app.models import FileAsset

    with db_module.SessionLocal() as s:
        asset = FileAsset(
            filename="奇怪.bin",
            content=b"\x00\x01\x02raw-bytes",
            content_type="",
            size=11,
            sheet_names=[],
            owner_id=1,
        )
        s.add(asset)
        s.commit()
        fid = asset.id

    r = client.get(f"/api/files/{fid}/download", headers=_auth(token))
    assert r.status_code == 200
    assert r.content == b"\x00\x01\x02raw-bytes"
    assert r.headers["content-type"] == "application/octet-stream"
    assert "奇怪.bin" in __import__("urllib.parse").parse.unquote(r.headers["content-disposition"])


# ---------- 批量 zip 下载 ----------

def test_batch_download_zip_packs_all(client):
    """zip 打包含 N 个文件：文件名=原始上传名（含中文）、内容一致、ZIP_STORED 不转码；
    响应 application/zip + attachment files-<n>.zip；头 count/skipped 正确。"""
    token = _login(client)
    fa = _upload(client, token, "订单.csv", _csv_bytes("a\n1\n"))
    fb = _upload(client, token, "报表.csv", _csv_bytes("b\n2\n"))

    r = client.post(
        "/api/files/batch-download", json={"ids": [fa["id"], fb["id"]]}, headers=_auth(token)
    )
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"
    cd = r.headers["content-disposition"]
    assert cd.startswith("attachment")
    assert "files-2.zip" in __import__("urllib.parse").parse.unquote(cd)
    assert r.headers["x-download-count"] == "2"
    assert r.headers["x-download-skipped"] == "0"

    packed = _unzip(r.content)
    assert set(packed) == {"订单.csv", "报表.csv"}
    assert packed["订单.csv"] == b"a\n1\n"
    assert packed["报表.csv"] == b"b\n2\n"
    # ZIP_STORED：存储原字节不转码（压缩方式 0）
    assert _zip_compress_types(r.content) == [zipfile.ZIP_STORED, zipfile.ZIP_STORED]


def test_batch_download_duplicate_names_numbered(client):
    """zip 内重名自动加序号后缀：A.csv → A (1).csv，扩展名保持、内容不串。"""
    token = _login(client)
    fa = _upload(client, token, "A.csv", _csv_bytes("first\n"))
    fb = _upload(client, token, "A.csv", _csv_bytes("second\n"))
    fc = _upload(client, token, "A.csv", _csv_bytes("third\n"))

    r = client.post(
        "/api/files/batch-download", json={"ids": [fa["id"], fb["id"], fc["id"]]}, headers=_auth(token)
    )
    assert r.status_code == 200
    packed = _unzip(r.content)
    assert set(packed) == {"A.csv", "A (1).csv", "A (2).csv"}
    assert packed["A.csv"] == b"first\n"
    assert packed["A (1).csv"] == b"second\n"
    assert packed["A (2).csv"] == b"third\n"


def test_batch_download_duplicate_ids_dedup(client):
    """同请求重复 id 只处理一次：zip 只有 1 个条目，count=1。"""
    token = _login(client)
    fa = _upload(client, token, "A.csv")

    r = client.post(
        "/api/files/batch-download", json={"ids": [fa["id"], fa["id"], fa["id"]]}, headers=_auth(token)
    )
    assert r.status_code == 200
    assert r.headers["x-download-count"] == "1"
    assert r.headers["x-download-skipped"] == "0"
    assert set(_unzip(r.content)) == {"A.csv"}


def test_batch_download_empty_and_over_limit_422(client):
    """空数组 422；无 body 422；超过 100 个 422。"""
    token = _login(client)

    r = client.post("/api/files/batch-download", json={"ids": []}, headers=_auth(token))
    assert r.status_code == 422

    r = client.post("/api/files/batch-download", headers=_auth(token))
    assert r.status_code == 422

    r = client.post(
        "/api/files/batch-download", json={"ids": list(range(101))}, headers=_auth(token)
    )
    assert r.status_code == 422
    assert "100" in r.json()["detail"]


def test_batch_download_forbidden_and_missing_skipped(client):
    """越权/不存在的条目 skipped 且不进 zip；明细在 X-Download-Details 头报告（与 batch-delete 语义一致）；
    自己的文件正常打包。"""
    admin_token = _login(client)
    _create_user(client, admin_token, "bob53b2")
    bob_token = _login(client, "bob53b2", "pass123456")

    fa = _upload(client, admin_token, "admin.csv")
    fb = _upload(client, bob_token, "bob.csv")

    r = client.post(
        "/api/files/batch-download",
        json={"ids": [fa["id"], 999999, fb["id"]]},
        headers=_auth(bob_token),
    )
    assert r.status_code == 200
    assert r.headers["x-download-count"] == "1"
    assert r.headers["x-download-skipped"] == "2"
    assert set(_unzip(r.content)) == {"bob.csv"}

    details = json.loads(r.headers["x-download-details"])
    assert details == [
        {"id": fa["id"], "filename": "admin.csv", "reason": "forbidden"},
        {"id": 999999, "filename": None, "reason": "not_found"},
    ]


def test_batch_download_all_missing_404_with_audit(client):
    """全部被跳过 → 404（审计仍落一行 count=0 留痕）。"""
    token = _login(client)

    r = client.post("/api/files/batch-download", json={"ids": [999999, 888888]}, headers=_auth(token))
    assert r.status_code == 404

    logs = client.get(
        "/api/admin/audit-logs?action=file_download_batch&resource=file", headers=_auth(token)
    ).json()["items"]
    assert len(logs) == 1
    assert logs[0]["detail"]["count"] == 0
    assert logs[0]["detail"]["skipped"] == 2


def test_batch_download_audit_row(client):
    """审计一行 action=file_download_batch / resource=file，detail 带 count/skipped；
    单文件下载与批量下载各落一条（互不混淆）。"""
    token = _login(client)
    fa = _upload(client, token, "A.csv")
    fb = _upload(client, token, "B.csv")

    client.get(f"/api/files/{fa['id']}/download", headers=_auth(token))
    r = client.post(
        "/api/files/batch-download", json={"ids": [fa["id"], fb["id"]]}, headers=_auth(token)
    )
    assert r.status_code == 200

    single = client.get(
        "/api/admin/audit-logs?action=file_download&resource=file", headers=_auth(token)
    ).json()["items"]
    assert len(single) == 1
    assert single[0]["resource_id"] == fa["id"]

    batch = client.get(
        "/api/admin/audit-logs?action=file_download_batch&resource=file", headers=_auth(token)
    ).json()["items"]
    assert len(batch) == 1
    row = batch[0]
    assert row["resource_type"] == "file"
    assert row["detail"]["count"] == 2
    assert row["detail"]["skipped"] == 0
    assert row["detail"]["username"] == "admin"
