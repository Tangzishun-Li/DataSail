"""C2 流程导入/导出 + 只读分享链接 集成测试。

覆盖验收点：
- 导出 → 导入 → 可运行（同环境数据源引用保留）
- 导入校验 DSL 完整性；名称冲突自动加后缀；owner 为导入者
- 分享链接只读、可撤销、过期生效、token 不可枚举、重发即替换
- 带敏感字段的流程（分享视图 / 导入）不泄露凭据
"""
from __future__ import annotations

import io
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def external_db(tmp_path):
    """小型 SQLite 外部库，模拟用户要连的业务库。"""
    db_path = tmp_path / "ext.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT);
        INSERT INTO t VALUES (1, 'a'), (2, 'b');
        """
    )
    conn.commit()
    conn.close()
    return db_path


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


def _login(client, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _admin_token(client) -> str:
    return _login(client, "admin", "admin123")


def _create_user(client, token: str, username: str, password: str = "pass123456") -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": password, "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _make_ds(client, token: str, name: str, path: str) -> int:
    r = client.post(
        "/api/datasources",
        json={"name": name, "db_type": "sqlite", "options": {"path": path}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_flow_dsl(datasource_id: int | None = 1, extra_config: dict | None = None) -> dict:
    n1_cfg = {"datasource_id": datasource_id, "sql": "SELECT id, name FROM t", "params": {}}
    if extra_config:
        n1_cfg.update(extra_config)
    return {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查", "config": n1_cfg},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        "field_notes": {"name": "姓名", "id": "编号"},
    }


def _make_flow(client, token: str, name: str = "流程", datasource_id: int = 1) -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "description": "流程备注", "dsl": _make_flow_dsl(datasource_id)},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _export(client, token: str, flow_id: int) -> dict:
    r = client.get(f"/api/flows/{flow_id}/export", headers=_auth(token))
    assert r.status_code == 200, r.text
    return json.loads(r.content)


def _import_file(client, token: str, payload: dict, filename: str = "flow.json") -> tuple[int, dict]:
    r = client.post(
        "/api/flows/import",
        files={"file": (filename, io.BytesIO(json.dumps(payload, ensure_ascii=False).encode()), "application/json")},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    data = r.json()
    return data["flow"]["id"], data.get("warnings", [])


def _preview_file(client, token: str, payload: dict, filename: str = "flow.json") -> dict:
    r = client.post(
        "/api/flows/import/preview",
        files={"file": (filename, io.BytesIO(json.dumps(payload, ensure_ascii=False).encode()), "application/json")},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    return r.json()


# ---------- 导出 ----------

def test_export_returns_full_package(client):
    token = _admin_token(client)
    flow_id = _make_flow(client, token, "库存查询")
    client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))  # 产生版本说明

    pkg = _export(client, token, flow_id)
    assert pkg["format"] == "datasail-flow"
    assert pkg["format_version"] == 1
    flow = pkg["flow"]
    assert flow["name"] == "库存查询"
    assert flow["description"] == "流程备注"
    assert flow["dsl"]["field_notes"] == {"name": "姓名", "id": "编号"}  # 字段字典随包
    assert flow["current_version"] == "v1"
    assert [v["version"] for v in flow["versions"]] == ["v1"]  # 版本说明


def test_export_requires_owner(client):
    admin_t = _admin_token(client)
    admin_flow = _make_flow(client, admin_t, "管理员的流程")
    alice = _create_user(client, admin_t, "alice")
    t2 = _login(client, "alice", "pass123456")
    assert client.get(f"/api/flows/{admin_flow}/export", headers=_auth(t2)).status_code == 404
    assert client.get("/api/flows/999/export", headers=_auth(admin_t)).status_code == 404
    assert client.get(f"/api/flows/{admin_flow}/export").status_code == 401


# ---------- 导入 ----------

def test_import_creates_flow_owner_is_importer(client, external_db):
    admin_t = _admin_token(client)
    alice = _create_user(client, admin_t, "alice")
    t2 = _login(client, "alice", "pass123456")

    # alice 有自己的数据源 + 流程，导出后再导入 → owner 是 alice，引用保留
    alice_ds = _make_ds(client, t2, "alice的库", str(external_db))
    flow_id = _make_flow(client, t2, "alice的流程", datasource_id=alice_ds)
    pkg = _export(client, t2, flow_id)

    new_id, warnings = _import_file(client, t2, pkg, "alice的流程.flow.json")
    assert warnings == []
    items = client.get("/api/flows", headers=_auth(t2)).json()
    imported = [f for f in items if f["id"] == new_id][0]
    assert imported["owner_id"] == alice["id"]
    assert imported["description"] == "流程备注"

    # 字段字典随导入保留
    dsl = client.get(f"/api/flows/{new_id}/dsl", headers=_auth(t2)).json()
    assert dsl["field_notes"] == {"name": "姓名", "id": "编号"}


def test_import_name_conflict_auto_suffix(client):
    token = _admin_token(client)
    flow_id = _make_flow(client, token, "同名流程")
    pkg = _export(client, token, flow_id)

    id1, _ = _import_file(client, token, pkg)
    assert client.get(f"/api/flows/{id1}", headers=_auth(token)).json()["name"] == "同名流程（导入）"
    id2, _ = _import_file(client, token, pkg)
    assert client.get(f"/api/flows/{id2}", headers=_auth(token)).json()["name"] == "同名流程（导入2）"


def test_import_validates_dsl_completeness(client):
    token = _admin_token(client)
    # 非 JSON
    r = client.post(
        "/api/flows/import",
        files={"file": ("bad.json", io.BytesIO(b"not json {"), "application/json")},
        headers=_auth(token),
    )
    assert r.status_code == 422
    # 缺 nodes
    r = client.post(
        "/api/flows/import",
        files={"file": ("bad.json", io.BytesIO(b'{"format": "datasail-flow", "flow": {"dsl": {}}}'), "application/json")},
        headers=_auth(token),
    )
    assert r.status_code == 422
    # 边引用不存在的节点（DSL 完整性）
    bad = {"nodes": [{"id": "n1", "type": "start", "config": {}}],
           "edges": [{"id": "e1", "source": "n1", "target": "ghost"}]}
    r = client.post(
        "/api/flows/import",
        files={"file": ("bad.json", io.BytesIO(json.dumps(bad).encode()), "application/json")},
        headers=_auth(token),
    )
    assert r.status_code == 422
    # 写 SQL 被拒（只读校验）
    evil = _make_flow_dsl(1)
    evil["nodes"][0]["config"]["sql"] = "DELETE FROM t"
    r = client.post(
        "/api/flows/import",
        files={"file": ("bad.json", io.BytesIO(json.dumps(evil).encode()), "application/json")},
        headers=_auth(token),
    )
    assert r.status_code == 422


def test_export_import_roundtrip_runnable(client, external_db):
    """验收：导出 → 导入 → 可运行（同环境数据源引用保留，debug-run 直接成功）。"""
    token = _admin_token(client)
    ds_id = _make_ds(client, token, "示例库", str(external_db))
    flow_id = _make_flow(client, token, "可迁移流程", datasource_id=ds_id)

    pkg = _export(client, token, flow_id)
    new_id, warnings = _import_file(client, token, pkg)
    assert warnings == []

    # 数据源引用保留 → 直接试运行
    dsl = client.get(f"/api/flows/{new_id}/dsl", headers=_auth(token)).json()
    assert dsl["nodes"][0]["config"]["datasource_id"] == ds_id
    r = client.post(f"/api/flows/{new_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["output"]["records"] == [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]


def test_export_import_disabled_node_roundtrip(client, external_db):
    """Run32-C：导出 JSON 含 disabled 字段 → 导入 → 可再运行（禁用节点仍跳过、下游照常）。"""
    token = _admin_token(client)
    ds_id = _make_ds(client, token, "示例库", str(external_db))
    dsl = _make_flow_dsl(ds_id)
    # 中间插入禁用 transform（disabled=true，字段随 DSL 持久化）
    dsl["nodes"].append({
        "id": "n2", "type": "transform", "label": "转换（禁用）",
        "config": {"operation": "filter", "rules": [{"expr": "id > 1"}]},
        "disabled": True,
    })
    dsl["edges"].append({"id": "e2", "source": "n2", "target": "n1"})
    # 重排：n1 查询 → n2 禁用转换 → n3 输出
    dsl["edges"] = [
        {"id": "e1", "source": "n1", "target": "n2"},
        {"id": "e2", "source": "n2", "target": "n3"},
    ]
    dsl["nodes"][1]["id"] = "n3"
    r = client.post("/api/flows", json={"name": "禁用导出", "description": "", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]

    # 导出 JSON 含 disabled 字段
    pkg = _export(client, token, flow_id)
    exported = pkg["flow"]["dsl"]
    nodes = {n["id"]: n for n in exported["nodes"]}
    assert nodes["n2"].get("disabled") is True
    assert "disabled" not in nodes["n1"]  # 启用节点不写键（无噪音字段）

    # 导入后可再运行：禁用节点 skipped、下游正常
    new_id, warnings = _import_file(client, token, pkg)
    assert warnings == []
    r = client.post(f"/api/flows/{new_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["node_status"]["n2"] == "skipped"
    assert body["node_outputs"]["n2"] == {"schema": [], "records": [], "cached": False,
                                         "_truncated": False, "warning": "", "mocked": False,
                                         "skipped": True}
    assert body["node_status"]["n3"] == "ok"
    assert body["output"]["records"] == []


def test_import_resets_invisible_datasource(client):
    """导入者看不见引用里的数据源 → 置空并提示（不把别人的库带进自己的流程）。"""
    admin_t = _admin_token(client)
    admin_flow = _make_flow(client, admin_t, "管理员的流程", datasource_id=1)

    alice = _create_user(client, admin_t, "alice")
    t2 = _login(client, "alice", "pass123456")

    pkg = _export(client, admin_t, admin_flow)
    new_id, warnings = _import_file(client, t2, pkg)
    assert any("数据源" in w["message"] for w in warnings)
    dsl = client.get(f"/api/flows/{new_id}/dsl", headers=_auth(t2)).json()
    assert dsl["nodes"][0]["config"]["datasource_id"] is None


def test_import_scrubs_sensitive_config(client):
    """导入带敏感字段的流程不泄露凭据：敏感键值被擦除并提示。"""
    token = _admin_token(client)
    dsl = _make_flow_dsl(1)
    # 在 script 节点 config 里塞一个敏感键（恶意/误导出文件）
    dsl["nodes"].append({
        "id": "n3", "type": "script", "label": "脚本",
        "config": {"expressions": [{"as": "x", "expr": "1"}], "api_secret": "sk-123456", "password": "hunter2"},
    })
    dsl["edges"].append({"id": "e2", "source": "n2", "target": "n3"})

    r = client.post(
        "/api/flows/import",
        files={"file": ("pkg.json", io.BytesIO(json.dumps({"format": "datasail-flow", "flow": {"name": "带敏感", "dsl": dsl}}).encode()), "application/json")},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    data = r.json()
    assert any("api_secret" in w["message"] for w in data["warnings"])
    assert any("password" in w["message"] for w in data["warnings"])
    new_dsl = client.get(f"/api/flows/{data['flow']['id']}/dsl", headers=_auth(token)).json()
    n3 = [n for n in new_dsl["nodes"] if n["id"] == "n3"][0]
    assert n3["config"]["api_secret"] is None
    assert n3["config"]["password"] is None


def test_import_accepts_bare_dsl_and_share_payload(client):
    token = _admin_token(client)
    # 裸 DSL（无 format 包装）
    bare = _make_flow_dsl(None)
    id1, _ = _import_file(client, token, bare)
    assert client.get(f"/api/flows/{id1}", headers=_auth(token)).json()["name"] == "导入的流程"
    # 分享视图载荷（{name, description, dsl}）
    share_like = {"name": "分享来的", "description": "来自链接", "dsl": bare}
    id2, _ = _import_file(client, token, share_like)
    f = client.get(f"/api/flows/{id2}", headers=_auth(token)).json()
    assert f["name"] == "分享来的" and f["description"] == "来自链接"


# ---------- Run38-D 导入预览（dry-run） ----------

def test_import_preview_returns_full_structure(client, external_db):
    """预览 200：最终名/描述/节点数/标签/警告/数据源重映射明细字段齐全。"""
    token = _admin_token(client)
    ds_id = _make_ds(client, token, "示例库", str(external_db))
    flow_id = _make_flow(client, token, "预览来源", datasource_id=ds_id)
    pkg = _export(client, token, flow_id)
    # 包内名称与源流程不同（避免冲突后缀干扰字段断言；冲突预测另测）
    pkg["flow"]["name"] = "预览流程"
    pkg["flow"]["tags"] = ["共享", "迁移"]

    data = _preview_file(client, token, pkg)
    assert data["name"] == "预览流程"
    assert data["description"] == "流程备注"
    assert data["node_count"] == 2
    assert data["tags"] == ["共享", "迁移"]
    assert data["warnings"] == []
    # 引用可见 → 原样保留：from/to 指向同一数据源
    assert len(data["datasource_remaps"]) == 1
    r = data["datasource_remaps"][0]
    assert "示例库" in r["from"] and r["to"] == r["from"]


def test_import_preview_name_conflict_prediction(client):
    """预览预测重名后缀（同名流程已存在 → 名称（导入）），且不落库。"""
    token = _admin_token(client)
    flow_id = _make_flow(client, token, "同名流程")
    pkg = _export(client, token, flow_id)

    data = _preview_file(client, token, pkg)
    assert data["name"] == "同名流程（导入）"
    # 零副作用：预览后列表仍只有源流程
    assert len(client.get("/api/flows", headers=_auth(token)).json()) == 1
    # 确认导入后实际落库名与预览预测一致
    new_id, _ = _import_file(client, token, pkg)
    assert client.get(f"/api/flows/{new_id}", headers=_auth(token)).json()["name"] == "同名流程（导入）"


def test_import_preview_zero_side_effects(client, external_db):
    """预览多次调用零副作用：flows 表计数不变。"""
    token = _admin_token(client)
    ds_id = _make_ds(client, token, "示例库", str(external_db))
    flow_id = _make_flow(client, token, "零副作用", datasource_id=ds_id)
    pkg = _export(client, token, flow_id)

    before = len(client.get("/api/flows", headers=_auth(token)).json())
    _preview_file(client, token, pkg)
    _preview_file(client, token, pkg)
    after = len(client.get("/api/flows", headers=_auth(token)).json())
    assert after == before


def test_import_preview_then_import_works(client, external_db):
    """预览后照常导入：同环境数据源引用保留，可运行。"""
    token = _admin_token(client)
    ds_id = _make_ds(client, token, "示例库", str(external_db))
    flow_id = _make_flow(client, token, "预览再导入", datasource_id=ds_id)
    pkg = _export(client, token, flow_id)

    data = _preview_file(client, token, pkg)
    assert data["node_count"] == 2
    new_id, warnings = _import_file(client, token, pkg)
    assert warnings == []
    dsl = client.get(f"/api/flows/{new_id}/dsl", headers=_auth(token)).json()
    assert dsl["nodes"][0]["config"]["datasource_id"] == ds_id


def test_import_preview_reports_invisible_datasource_skipped(client):
    """导入者不可见的数据源引用 → 预览标注「（已跳过）」+ 警告明细（不落库）。"""
    admin_t = _admin_token(client)
    admin_flow = _make_flow(client, admin_t, "管理员的流程", datasource_id=1)
    alice = _create_user(client, admin_t, "alice")
    t2 = _login(client, "alice", "pass123456")

    pkg = _export(client, admin_t, admin_flow)
    data = _preview_file(client, t2, pkg)
    assert any("数据源" in w["message"] for w in data["warnings"])
    remaps = data["datasource_remaps"]
    assert len(remaps) == 1 and remaps[0]["to"] == "（已跳过）"
    # 预览不落库
    assert len(client.get("/api/flows", headers=_auth(t2)).json()) == 0


def test_import_preview_reports_sensitive_scrub(client):
    """预览对敏感键擦除逐条提示，且不落库（脱敏信息在确认前可见）。"""
    token = _admin_token(client)
    dsl = _make_flow_dsl(None)
    dsl["nodes"].append({
        "id": "n3", "type": "script", "label": "脚本",
        "config": {"expressions": [{"as": "x", "expr": "1"}], "api_secret": "sk-123456", "password": "hunter2"},
    })
    dsl["edges"].append({"id": "e2", "source": "n2", "target": "n3"})
    pkg = {"format": "datasail-flow", "flow": {"name": "带敏感", "dsl": dsl}}

    data = _preview_file(client, token, pkg)
    msgs = [w["message"] for w in data["warnings"]]
    assert any("api_secret" in m for m in msgs)
    assert any("password" in m for m in msgs)
    assert len(client.get("/api/flows", headers=_auth(token)).json()) == 0


def test_import_preview_validates_package(client):
    """预览对非法包与 import 同一 422 语义（非 JSON / 缺 DSL / 边引用幽灵节点 / 写 SQL）。"""
    token = _admin_token(client)
    r = client.post(
        "/api/flows/import/preview",
        files={"file": ("bad.json", io.BytesIO(b"not json {"), "application/json")},
        headers=_auth(token),
    )
    assert r.status_code == 422
    r = client.post(
        "/api/flows/import/preview",
        files={"file": ("bad.json", io.BytesIO(b'{"format": "datasail-flow", "flow": {"dsl": {}}}'), "application/json")},
        headers=_auth(token),
    )
    assert r.status_code == 422
    bad = {"nodes": [{"id": "n1", "type": "start", "config": {}}],
           "edges": [{"id": "e1", "source": "n1", "target": "ghost"}]}
    r = client.post(
        "/api/flows/import/preview",
        files={"file": ("bad.json", io.BytesIO(json.dumps(bad).encode()), "application/json")},
        headers=_auth(token),
    )
    assert r.status_code == 422
    evil = _make_flow_dsl(1)
    evil["nodes"][0]["config"]["sql"] = "DELETE FROM t"
    r = client.post(
        "/api/flows/import/preview",
        files={"file": ("bad.json", io.BytesIO(json.dumps(evil).encode()), "application/json")},
        headers=_auth(token),
    )
    assert r.status_code == 422


def test_import_preview_requires_auth(client):
    """预览鉴权与 import 相同：未登录 401。"""
    r = client.post(
        "/api/flows/import/preview",
        files={"file": ("f.json", io.BytesIO(json.dumps(_make_flow_dsl(None)).encode()), "application/json")},
    )
    assert r.status_code == 401


# ---------- 只读分享 ----------

def test_share_lifecycle(client):
    token = _admin_token(client)
    flow_id = _make_flow(client, token, "要分享的流程")

    # 生成分享
    r = client.post(f"/api/flows/{flow_id}/share", headers=_auth(token))
    assert r.status_code == 200
    data = r.json()
    token_str = data["token"]
    assert len(token_str) >= 32 and "/" not in token_str
    assert data["url"] == f"/share/{token_str}"
    assert data["expires_at"] is not None

    # 公开访问：只读视图，不含数据源引用
    r = client.get(f"/share/{token_str}")
    assert r.status_code == 200
    view = r.json()
    assert view["name"] == "要分享的流程"
    assert view["dsl"]["nodes"][0]["config"]["datasource_id"] is None  # 引用已隐藏
    assert any("数据源引用" in w["message"] for w in view["warnings"])
    assert view["dsl"]["field_notes"] == {"name": "姓名", "id": "编号"}

    # 未授权用户也看不到 token 管理端点
    assert client.post(f"/api/flows/{flow_id}/share").status_code == 401

    # 撤销后立即失效
    r = client.delete(f"/api/flows/{flow_id}/share", headers=_auth(token))
    assert r.status_code == 204
    assert client.get(f"/share/{token_str}").status_code == 404


def test_share_unknown_token_404(client):
    token = _admin_token(client)
    flow_id = _make_flow(client, token, "流程")
    client.post(f"/api/flows/{flow_id}/share", headers=_auth(token))
    # 不可枚举：随便猜的 token 一律 404
    assert client.get("/share/guess-guess-guess").status_code == 404
    # 真实 token 仍有效
    # （token 只存哈希，这里直接从 DB 拿不到明文；换 token 重发再验证即可，见下个用例）


def test_share_resend_replaces_old_link(client):
    token = _admin_token(client)
    flow_id = _make_flow(client, token, "流程")

    r1 = client.post(f"/api/flows/{flow_id}/share", headers=_auth(token)).json()
    r2 = client.post(f"/api/flows/{flow_id}/share", headers=_auth(token)).json()
    assert r1["token"] != r2["token"]
    assert client.get(f"/share/{r1['token']}").status_code == 404  # 旧链接立即失效
    assert client.get(f"/share/{r2['token']}").status_code == 200


def test_share_expired_link(client):
    token = _admin_token(client)
    flow_id = _make_flow(client, token, "流程")
    r = client.post(f"/api/flows/{flow_id}/share", headers=_auth(token)).json()

    # 直接把过期时间拨回过去（模拟 7 天到期）
    from datetime import datetime, timedelta, timezone

    from app import db as db_module
    from app.models import FlowShare

    with db_module.SessionLocal() as db:
        share = db.query(FlowShare).filter(FlowShare.flow_id == flow_id).one()
        share.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()

    assert client.get(f"/share/{r['token']}").status_code == 404


def test_share_requires_owner(client):
    admin_t = _admin_token(client)
    admin_flow = _make_flow(client, admin_t, "管理员的流程")
    alice = _create_user(client, admin_t, "alice")
    t2 = _login(client, "alice", "pass123456")

    assert client.post(f"/api/flows/{admin_flow}/share", headers=_auth(t2)).status_code == 404
    assert client.get(f"/api/flows/{admin_flow}/share", headers=_auth(t2)).status_code == 404
    assert client.delete(f"/api/flows/{admin_flow}/share", headers=_auth(t2)).status_code == 404


def test_share_info_and_revoke_idempotent(client):
    token = _admin_token(client)
    flow_id = _make_flow(client, token, "流程")

    # 未分享时 info → 404
    assert client.get(f"/api/flows/{flow_id}/share", headers=_auth(token)).status_code == 404

    r = client.post(f"/api/flows/{flow_id}/share", headers=_auth(token)).json()
    info = client.get(f"/api/flows/{flow_id}/share", headers=_auth(token)).json()
    assert info["token_prefix"] == r["token"][:8]  # 只回前缀，不回明文
    assert "token" not in info

    # 撤销幂等
    assert client.delete(f"/api/flows/{flow_id}/share", headers=_auth(token)).status_code == 204
    assert client.delete(f"/api/flows/{flow_id}/share", headers=_auth(token)).status_code == 204


def test_share_view_does_not_leak_credentials(client):
    """分享视图不泄露凭据：敏感配置键全部擦除（防御纵深，为后续 HTTP 等节点预留）。"""
    token = _admin_token(client)
    dsl = _make_flow_dsl(1)
    dsl["nodes"].append({
        "id": "n3", "type": "script", "label": "脚本",
        "config": {"expressions": [{"as": "x", "expr": "1"}], "access_token": "sk-live-abc", "db_password": "p@ss"},
    })
    dsl["edges"].append({"id": "e2", "source": "n2", "target": "n3"})
    r = client.post("/api/flows", json={"name": "敏感流程", "dsl": dsl}, headers=_auth(token))
    flow_id = r.json()["id"]

    share = client.post(f"/api/flows/{flow_id}/share", headers=_auth(token)).json()
    view = client.get(f"/share/{share['token']}").json()
    raw = json.dumps(view)
    assert "sk-live-abc" not in raw
    assert "p@ss" not in raw
    n3 = [n for n in view["dsl"]["nodes"] if n["id"] == "n3"][0]
    assert n3["config"]["access_token"] is None
    assert n3["config"]["db_password"] is None


def test_delete_flow_cascades_share(client):
    token = _admin_token(client)
    flow_id = _make_flow(client, token, "流程")
    share = client.post(f"/api/flows/{flow_id}/share", headers=_auth(token)).json()
    assert client.delete(f"/api/flows/{flow_id}", headers=_auth(token)).status_code == 204
    assert client.get(f"/share/{share['token']}").status_code == 404
