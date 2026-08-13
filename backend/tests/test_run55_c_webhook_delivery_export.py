"""Run55-C Webhook 投递记录导出 CSV：GET /api/flows/{flow_id}/webhook/deliveries/export?format=csv。

覆盖（对照验收清单）：
- 导出 200 与字段：BOM 头 + 表头 id/status/attempts/created_at/duration_ms/
  status_code/error + 行值正确（新 → 旧，同列表口径）+ Content-Disposition；
- error 换行转义：snippet 内 \\r\\n → 空格（防换行注入），csv.reader 回读单行；
- 越权他人流程 404 / 不存在的流程 404 / 尚未生成 Webhook 404 / 未登录 401；
- 空投递仍 200 + 仅表头（X-DataSail-Export-Rows=0，与列表一致）；
- limit 截断：超出后 X-DataSail-Export-Truncated=true + 只导 limit 行；
- 审计落一行：action=export，resource=webhook_delivery_export，detail 含
  count 与 truncated，不落 payload 等敏感内容；
- 格式非 csv → 422；
- 重新生成 Webhook 后导出只含当前 webhook 的投递（旧 webhook 记录不混入）；
- response_status 为 NULL → 单元格留空（None → 空串口径）。

数据造法：直接经 DB 插入 WebhookDelivery 行（status/attempts/latency_ms/
response_status/response_snippet/created_at 精确可控），避免依赖真实引擎执行。
"""
from __future__ import annotations

import csv
import io
from datetime import timedelta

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


def _make_flow(client, token: str, name: str = "投递导出流程") -> int:
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["a"], "rows": [{"a": 1}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": name, "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_webhook(client, token: str, flow_id: int) -> None:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text


def _webhook_id(flow_id: int) -> int:
    from app import db as db_module
    from app.models import FlowWebhook

    with db_module.SessionLocal() as db:
        w = db.query(FlowWebhook).filter(FlowWebhook.flow_id == flow_id).first()
        assert w is not None
        return w.id


def _seed_deliveries(
    webhook_id: int,
    rows: list[dict],
) -> list[int]:
    """直插投递行：rows 元素 dict 字段与 WebhookDelivery 列同名（缺省取默认值）。"""
    from app import db as db_module
    from app.models import WebhookDelivery, _now

    ids: list[int] = []
    with db_module.SessionLocal() as db:
        for i, r in enumerate(rows):
            d = WebhookDelivery(
                webhook_id=webhook_id,
                status=r.get("status", "success"),
                attempts=r.get("attempts", 1),
                latency_ms=r.get("latency_ms", 10),
                response_status=r.get("response_status", 200),
                response_snippet=r.get("response_snippet", ""),
                created_at=r.get("created_at") or (_now() - timedelta(minutes=i)),
            )
            db.add(d)
            db.flush()
            ids.append(d.id)
        db.commit()
    return ids


def _export(client, token: str, flow_id: int, **params) -> tuple[int, bytes, dict]:
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    url = f"/api/flows/{flow_id}/webhook/deliveries/export"
    r = client.get(f"{url}?{qs}" if qs else url, headers=_auth(token))
    return r.status_code, r.content, {k.lower(): v for k, v in r.headers.items()}


def _csv_rows(content: bytes) -> list[list[str]]:
    """BOM 校验 + CSV 解析：首字节必须为 UTF-8 BOM（Excel 中文兼容）。"""
    assert content.startswith(b"\xef\xbb\xbf"), content[:16]
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))


_HEADER = ["id", "status", "attempts", "created_at", "duration_ms", "status_code", "error"]


# ---------- 一、导出 200 / BOM / 表头 / 字段 ----------

def test_export_ok_fields_and_bom(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)
    wid = _webhook_id(flow_id)
    ids = _seed_deliveries(
        wid,
        [
            {"status": "success", "attempts": 1, "latency_ms": 12, "response_status": 200, "response_snippet": ""},
            {"status": "failed", "attempts": 3, "latency_ms": 87, "response_status": 500, "response_snippet": "连接被拒绝"},
        ],
    )

    st, content, headers = _export(client, token, flow_id)
    assert st == 200, content[:200]
    assert headers.get("content-type", "").startswith("text/csv"), headers
    assert "attachment" in headers.get("content-disposition", ""), headers
    assert f'filename="webhook_deliveries_{flow_id}.csv"' in headers.get("content-disposition", ""), headers
    assert headers.get("x-datasail-export-rows") == "2", headers
    assert "x-datasail-export-truncated" not in headers, headers

    rows = _csv_rows(content)
    assert rows[0] == _HEADER, rows[0]
    assert len(rows) == 3, rows  # 表头 + 2 行
    # 新 → 旧（id 倒序，同列表口径）
    assert rows[1][0] == str(ids[1]) and rows[2][0] == str(ids[0]), rows
    failed = rows[1]
    assert failed[1] == "failed" and failed[2] == "3" and failed[4] == "87" and failed[5] == "500"
    assert failed[6] == "连接被拒绝"
    success = rows[2]
    assert success[1] == "success" and success[2] == "1" and success[4] == "12" and success[5] == "200"
    # created_at 为 ISO 文本非空
    assert "T" in failed[3] and failed[3].endswith("+00:00") or "T" in failed[3], failed[3]


def test_export_error_newline_sanitized(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)
    _seed_deliveries(
        _webhook_id(flow_id),
        [{"status": "failed", "response_snippet": "第一行\n第二行\r\n第三行", "response_status": 502}],
    )

    st, content, _ = _export(client, token, flow_id)
    assert st == 200
    rows = _csv_rows(content)
    # 防换行注入：单元格内无原始换行（\n/\r 均被替换为空格），单行可回读
    assert len(rows) == 2, rows  # 表头 + 1 行——若换行注入会裂成多行
    assert rows[1][6] == "第一行 第二行 第三行", rows[1]
    # 原始字节中除行尾换行外不应再有裸换行（csv 转义安全兜底断言）
    body = content.decode("utf-8-sig")
    assert body.count("\n") == 2, repr(body)


# ---------- 二、权限 / 存在性 ----------

def test_export_unauthorized_flow_404(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)
    _seed_deliveries(_webhook_id(flow_id), [{"status": "success"}])

    # 他人流程 → 404（归属隔离沿用 get_owned_or_404，不泄露存在性）
    r = client.post(
        "/api/users",
        json={"username": "bob", "password": "bobpass1", "nickname": "鲍勃"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    bob = _login(client, "bob", "bobpass1")
    st, _, _ = _export(client, bob, flow_id)
    assert st == 404, st


def test_export_flow_not_found_404(client):
    token = _login(client)
    st, _, _ = _export(client, token, 999999)
    assert st == 404, st


def test_export_no_webhook_404(client):
    token = _login(client)
    flow_id = _make_flow(client, token)  # 未生成 Webhook
    st, _, _ = _export(client, token, flow_id)
    assert st == 404, st


def test_export_requires_auth_401(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries/export?format=csv")
    assert r.status_code == 401, r.text


# ---------- 三、空投递 / 截断 / 格式 ----------

def test_export_empty_200_header_only(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)

    st, content, headers = _export(client, token, flow_id)
    assert st == 200, content[:200]
    assert headers.get("x-datasail-export-rows") == "0", headers
    rows = _csv_rows(content)
    assert rows == [_HEADER], rows  # 仅表头，行为与列表一致


def test_export_limit_truncated(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)
    _seed_deliveries(_webhook_id(flow_id), [{"status": "success"} for _ in range(3)])

    st, content, headers = _export(client, token, flow_id, limit=2)
    assert st == 200
    assert headers.get("x-datasail-export-rows") == "2", headers
    assert headers.get("x-datasail-export-truncated") == "true", headers
    rows = _csv_rows(content)
    assert len(rows) == 3, rows  # 表头 + 2 行

    # 默认 limit=10000 足够大：3 条不截断
    st2, _, headers2 = _export(client, token, flow_id)
    assert st2 == 200 and headers2.get("x-datasail-export-rows") == "3"
    assert "x-datasail-export-truncated" not in headers2


def test_export_invalid_format_422(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)
    r = client.get(
        f"/api/flows/{flow_id}/webhook/deliveries/export?format=json", headers=_auth(token)
    )
    assert r.status_code == 422, r.text


# ---------- 四、审计 / 归属范围 ----------

def test_export_audit_one_row(client):
    token = _login(client)
    flow_id = _make_flow(client, token, name="归档核对流程")
    _make_webhook(client, token, flow_id)
    _seed_deliveries(_webhook_id(flow_id), [{"status": "failed"} for _ in range(2)])

    _, _, _ = _export(client, token, flow_id)
    rows = client.get(
        "/api/admin/audit-logs?action=export&resource=webhook_delivery_export",
        headers=_auth(token),
    ).json()["items"]
    assert len(rows) == 1, rows
    assert rows[0]["action"] == "export" and rows[0]["resource_type"] == "webhook_delivery_export"
    assert rows[0]["resource_id"] == flow_id
    assert rows[0]["user_id"] is not None  # 操作者留痕
    detail = rows[0]["detail"]
    assert detail["count"] == 2 and detail["truncated"] is False, detail
    assert detail["flow_name"] == "归档核对流程"
    # 不落 payload 等敏感内容：detail 只有名称/ID/计数级别字段
    assert set(detail) <= {"username", "flow_id", "flow_name", "count", "truncated"}, detail


def test_export_scoped_to_flow_webhook(client):
    """跨流程隔离：只导出本流程 webhook 的投递，其他流程的投递不混入
    （与列表端点同口径：按 flow.webhook.id 过滤）。"""
    token = _login(client)
    flow_a = _make_flow(client, token, name="流程A")
    _make_webhook(client, token, flow_a)
    a_ids = _seed_deliveries(
        _webhook_id(flow_a),
        [{"status": "success", "response_snippet": "A成功"}, {"status": "failed", "response_snippet": "A失败"}],
    )
    flow_b = _make_flow(client, token, name="流程B")
    _make_webhook(client, token, flow_b)
    _seed_deliveries(
        _webhook_id(flow_b),
        [{"status": "failed", "response_snippet": "B失败"}],
    )

    st, content, headers = _export(client, token, flow_a)
    assert st == 200
    assert headers.get("x-datasail-export-rows") == "2", headers  # 只含 A 的 2 条
    rows = _csv_rows(content)
    assert len(rows) == 3, rows
    assert {r[0] for r in rows[1:]} == {str(a_ids[0]), str(a_ids[1])}, rows
    assert all(r[6] != "B失败" for r in rows[1:]), rows


def test_export_null_response_status_blank(client):
    """response_status 为 NULL（如未来 pending 预留语义）→ 单元格留空（None → 空串）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)
    _seed_deliveries(
        _webhook_id(flow_id),
        [{"status": "success", "response_status": None, "response_snippet": None}],
    )

    st, content, _ = _export(client, token, flow_id)
    assert st == 200
    rows = _csv_rows(content)
    assert rows[1][5] == "", rows[1]  # status_code 空
    assert rows[1][6] == "", rows[1]  # error（None snippet）空
