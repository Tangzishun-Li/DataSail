"""表单二维码批量生成测试（Run65-P7-4）。"""
from __future__ import annotations

import io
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


def _login(client, username="admin", password="admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_form(client, token: str, name="qr_test", published: bool = True) -> int:
    r = client.post("/api/forms", json={
        "name": name, "title": f"{name} 标题", "description": "二维码测试表单",
        "definition": {"fields": [{"id": "f1", "type": "text", "label": "姓名"}],
                       "layout": {"columns": 1, "submit_text": "提交"}},
    }, headers=_auth(token))
    assert r.status_code == 201, r.text
    fid = r.json()["id"]
    if published:
        r = client.post(f"/api/forms/{fid}/publish", headers=_auth(token))
        assert r.status_code == 200, r.text
    return fid


def _is_png(data: bytes) -> bool:
    return data[:8] == b"\x89PNG\r\n\x1a\n"


def test_qrcode_png(client):
    t = _login(client)
    fid = _create_form(client, t, name="qr_png")
    r = client.get(f"/api/forms/{fid}/qrcode", headers=_auth(t))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("image/png")
    assert _is_png(r.content) and len(r.content) > 200


def test_qrcode_svg(client):
    t = _login(client)
    fid = _create_form(client, t, name="qr_svg")
    r = client.get(f"/api/forms/{fid}/qrcode?format=svg", headers=_auth(t))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("image/svg+xml")


def test_qrcode_sizes(client):
    t = _login(client)
    fid = _create_form(client, t, name="qr_size")
    def _w(d): return int.from_bytes(d[16:20], "big")
    s = client.get(f"/api/forms/{fid}/qrcode?size=small", headers=_auth(t))
    l = client.get(f"/api/forms/{fid}/qrcode?size=large", headers=_auth(t))
    assert _w(s.content) == 200 and _w(l.content) == 800


def test_qrcode_batch_zip(client):
    t = _login(client)
    f1 = _create_form(client, t, name="qr_b1")
    f2 = _create_form(client, t, name="qr_b2")
    r = client.post("/api/forms/qrcode/batch",
                    json={"form_ids": [f1, f2], "size": "medium", "format": "png", "layout": "grid"},
                    headers=_auth(t))
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/zip")
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    names = zf.namelist()
    assert "index.html" in names
    pngs = [n for n in names if n.startswith("qr/") and n.endswith(".png")]
    assert len(pngs) == 2
    for n in pngs:
        assert _is_png(zf.read(n))
    html = zf.read("index.html").decode("utf-8")
    assert "qr_b1" in html and "qr_b2" in html


def test_qrcode_batch_svg_layout_list(client):
    t = _login(client)
    f1 = _create_form(client, t, name="qr_svgl")
    r = client.post("/api/forms/qrcode/batch",
                    json={"form_ids": [f1], "format": "svg", "layout": "list"},
                    headers=_auth(t))
    assert r.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    assert len([n for n in zf.namelist() if n.endswith(".svg")]) == 1
    assert "index.html" in zf.namelist()


def test_qrcode_batch_mixed_missing(client):
    t = _login(client)
    f1 = _create_form(client, t, name="qr_mix")
    r = client.post("/api/forms/qrcode/batch", json={"form_ids": [f1, 99999]}, headers=_auth(t))
    assert r.status_code == 200
    assert r.headers.get("x-qr-missing") == "99999"
    assert r.headers.get("x-qr-count") == "1"


def test_qrcode_unpublished_form(client):
    """未发布表单生成 QR 仍可用：返回有效 PNG。"""
    t = _login(client)
    fid = _create_form(client, t, name="qr_draft", published=False)
    r = client.get(f"/api/forms/{fid}/qrcode", headers=_auth(t))
    assert r.status_code == 200 and _is_png(r.content)


def test_qrcode_unpublished_batch(client):
    """未发布表单批量 ZIP 仍可下载（index.html 含表单名）。"""
    t = _login(client)
    fid = _create_form(client, t, name="qr_draft_b", published=False)
    r = client.post("/api/forms/qrcode/batch", json={"form_ids": [fid]}, headers=_auth(t))
    assert r.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    assert "index.html" in zf.namelist()
    html = zf.read("index.html").decode("utf-8")
    assert "qr_draft_b" in html


def test_qrcode_requires_auth(client):
    assert client.get("/api/forms/1/qrcode").status_code in (401, 403)
    assert client.post("/api/forms/qrcode/batch", json={"form_ids": [1]}).status_code in (401, 403)


def test_qrcode_batch_validation(client):
    t = _login(client)
    for body in ({"form_ids": []}, {"form_ids": [1], "format": "gif"}, {"form_ids": [1], "layout": "spiral"}):
        r = client.post("/api/forms/qrcode/batch", json=body, headers=_auth(t))
        assert r.status_code == 422, f"{body} -> {r.status_code}"


def test_qrcode_ownership_isolation(client):
    t = _login(client)
    fid = _create_form(client, t, name="qr_owner")
    client.post("/api/users",
                json={"username": "qr_other", "password": "other12345", "role": "user"},
                headers=_auth(t))
    t2 = client.post("/api/auth/login",
                     json={"username": "qr_other", "password": "other12345"}).json()["access_token"]
    assert client.get(f"/api/forms/{fid}/qrcode", headers=_auth(t2)).status_code == 404
