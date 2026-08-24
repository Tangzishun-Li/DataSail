# -*- coding: utf-8 -*-
"""INTEG-P2 smoke: X-Org-Id list filtering + change_log recording.

Pure stdlib (urllib) so it runs on any interpreter.
Run: python smoke_integ_p2.py
"""
import json
import os
import sys
import urllib.error
import urllib.request

# 端口可经 SMOKE_BASE 覆盖（默认沿用 INTEG 约定的 :8210；多 worktree 并行时避免撞车）
BASE = os.environ.get("SMOKE_BASE", "http://127.0.0.1:8210")
SUFFIX = sys.argv[1] if len(sys.argv) > 1 else "x"


def call(method, path, token=None, body=None, headers=None, expect=None):
    req = urllib.request.Request(BASE + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=15) as r:
            code, payload = r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        code, payload = e.code, e.read().decode()
    ok = expect is None or code == expect
    print(("PASS" if ok else "FAIL") + f"  {method} {path} -> {code} (expect {expect})")
    if not ok:
        print("   body:", payload[:300])
    try:
        return code, json.loads(payload)
    except Exception:
        return code, payload


def login(username, password):
    code, data = call("POST", "/api/auth/login",
                      body={"username": username, "password": password})
    assert code == 200, "login failed"
    return data["access_token"]


# --- two users (no public register; admin creates them) ----------------------
suffix = SUFFIX + str(__import__("random").randint(1000, 9999))
u1, u2 = "smokea_" + suffix, "smokeb_" + suffix
ta = login("admin", "admin123")
call("POST", "/api/users", token=ta,
     body={"username": u1, "password": "Passw0rd!123", "is_admin": False}, expect=201)
call("POST", "/api/users", token=ta,
     body={"username": u2, "password": "Passw0rd!123", "is_admin": False}, expect=201)
t1 = login(u1, "Passw0rd!123")
t2 = login(u2, "Passw0rd!123")
print(f"users: {u1} / {u2}")

# --- create org as A, invite B, B accepts ----------------------------------
code, org = call("POST", "/api/orgs", token=t1,
                 body={"name": "P2SmokeOrg_" + suffix, "description": "integ p2"}, expect=201)
org_id = org["id"]
code, inv = call("POST", f"/api/orgs/{org_id}/invites", token=t1,
                 body={"role": "editor"}, expect=201)
raw_token = None
if isinstance(inv, dict):
    # 契约 §6：原始 token 只在创建响应出现一次（invite_url=/invite/{token}）
    url = inv.get("invite_url") or ""
    raw_token = url.rsplit("/invite/", 1)[-1] if "/invite/" in url else None
code, acc = call("POST", f"/api/invites/{raw_token}/accept", token=t2, expect=200)
print("B accepted invite ->", acc)

# --- personal resources by each user ----------------------------------------
flow_body = {"name": "", "description": "", "dsl": {"nodes": [], "edges": []}}
call("POST", "/api/flows", token=t1, body={**flow_body, "name": "A-personal-flow-" + suffix}, expect=201)
ds_body = {"name": "", "db_type": "sqlite"}
call("POST", "/api/datasources", token=t1, body={**ds_body, "name": "A-personal-ds-" + suffix}, expect=201)

# --- org-scoped resources under X-Org-Id ------------------------------------
# P2-F 起 create 直接吃 X-Org-Id 落归属——纯 API 路径闭环，不再需要 ORM 补标。
H = {"X-Org-Id": str(org_id)}
code, oflow = call("POST", "/api/flows", token=t1, headers=H,
                   body={**flow_body, "name": "ORG-flow-" + suffix}, expect=201)
code, ods = call("POST", "/api/datasources", token=t1, headers=H,
                 body={**ds_body, "name": "ORG-ds-" + suffix}, expect=201)

# --- write-path org tagging assertions (P2-F ultimate acceptance) -------------
import sys as _sys
_sys.path.insert(0, ".")
from app.db import SessionLocal
from app import models

def get_org(model_name, resource_id):
    """读库验证 create 响应背后的 org_id 落库（只读，不打标）。"""
    m = getattr(models, model_name)
    with SessionLocal() as db:
        row = db.get(m, resource_id)
        assert row is not None
        return row.org_id

assert get_org("Flow", oflow["id"]) == org_id, \
    f"ORG flow org_id != {org_id} (P2-F write path broken)"
assert get_org("DataSource", ods["id"]) == org_id, \
    f"ORG datasource org_id != {org_id} (P2-F write path broken)"
print(f"PASS  X-Org-Id create lands org_id={org_id} in DB (flow+datasource)")

# --- filtering assertions -----------------------------------------------------
# 契约（test_org_list_unions_personal_space 冻结语义）：带头 = 组织集 ∪ 自己个人集；
# 隔离红线 = 他人个人空间永不并入。
code, lst_a = call("GET", "/api/flows", token=t1, headers=H, expect=200)
names_a = [f["name"] for f in (lst_a["flows"] if isinstance(lst_a, dict) else lst_a)]
assert any(n.startswith("ORG-flow-") for n in names_a), "org flow missing from org header list"
assert any(n.startswith("A-personal-flow-") for n in names_a), "own personal set should union in"
print(f"PASS  A with X-Org-Id = org set \u222a own personal: {names_a}")

code, lst_b = call("GET", "/api/flows", token=t2, headers=H, expect=200)
names_b = [f["name"] for f in (lst_b["flows"] if isinstance(lst_b, dict) else lst_b)]
assert any(n.startswith("ORG-flow-") for n in names_b), "member B cannot see org flow"
assert not any(n.startswith("A-personal-flow-") for n in names_b), "B sees A personal flow!"
print(f"PASS  member B with X-Org-Id: org visible, A personal isolated: {names_b}")

code, ds_list = call("GET", "/api/datasources", token=t2, headers=H, expect=200)
ds_names = [d["name"] for d in (ds_list["datasources"] if isinstance(ds_list, dict) else ds_list)]
assert any(n.startswith("ORG-ds-") for n in ds_names), "B cannot see org datasource"
print(f"PASS  datasources org filter (B view): {ds_names}")

# --- mutate org flow via HOOKED paths, then read changes ----------------------
# E 的挂钩集合（合并后代码事实）：flows=create/PUT update/delete(+run/share)；
# PATCH 局部操作与 duplicate 未挂钩 —— 组织账本断言只针对已挂钩路径。
fid = oflow["id"]
call("PUT", f"/api/flows/{fid}", token=t1, headers=H,
     body={"name": "ORG-flow-" + suffix + "-v2", "description": "changed-by-integ-p2",
           "dsl": {"nodes": [], "edges": []}, "tags": []}, expect=200)

code, changes = call("GET", f"/api/orgs/{org_id}/changes", token=t1, expect=200)
rows = changes.get("items", changes.get("changes", changes)) if isinstance(changes, dict) else changes
if isinstance(rows, dict):
    rows = rows.get("items", [])
summaries = [(r.get("entity_type"), r.get("action"), r.get("summary")) for r in rows]
# PUT 落组织账本（org create/member permission_change 来自建组与邀请动作）
assert len(summaries) >= 3, f"expected >=3 org-scope change rows, got {len(summaries)}"
kinds = {(r.get("entity_type"), r.get("action")) for r in rows}
assert ("flow", "update") in kinds, f"missing flow update row: {kinds}"
assert ("org", "create") in kinds and ("member", "permission_change") in kinds, kinds
print(f"PASS  /changes returned {len(summaries)} org-scope rows:")
for et, ac, sm in summaries[:8]:
    print(f"      [{et}] {ac}: {sm}")
latest = rows[0]
print("      latest row keys:", sorted(latest.keys()))
assert latest.get("actor_username") == u1, f"actor display name missing: {latest}"
print(f"PASS  actor display name resolved: {latest.get('actor_username')} ({latest.get('actor_nickname')})")
sys.exit(0)
