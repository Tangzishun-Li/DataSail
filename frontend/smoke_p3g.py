# -*- coding: utf-8 -*-
"""P3-G 冒烟：OrgsPage/OrgDetailPage 背后的 orgs API 全交互走查（对 INTEG-P2 后端 :8211）。
覆盖：建组/列表 → 成员表 → 邀请生成(一次性链接)复制语义 → B 接受入组 →
角色下拉改角色(admin→editor) → 改/移 owner 被 403 拒 → 邀请撤销。纯 stdlib 可复跑。
"""
import json
import urllib.request

BASE = "http://127.0.0.1:8211"
results = []


def call(method, path, token=None, body=None, expect=200, record=True):
    req = urllib.request.Request(BASE + path, method=method)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    data = None
    if body is not None:
        req.add_header("Content-Type", "application/json")
        data = json.dumps(body).encode()
    try:
        with urllib.request.urlopen(req, data=data) as r:
            status, payload = r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        status, payload = e.code, e.read().decode()
    wants = expect if isinstance(expect, tuple) else (expect,)
    ok = status in wants
    if record:
        results.append((ok, method, path, status, expect))
    try:
        return json.loads(payload) if payload else None, status
    except Exception:
        return payload, status


def ensure_user(name):
    """用户存在则直接登录，不存在先建（走 admin 建号）；探测登录不记入断言。"""
    tok, _ = call("POST", "/api/auth/login", body={"username": name, "password": "pass123456"}, expect=200, record=False)
    if tok and tok.get("access_token"):
        return tok["access_token"]
    admin_tok, _ = call("POST", "/api/auth/login", body={"username": "admin", "password": "admin123"}, expect=200)
    created, st = call(
        "POST", "/api/users", token=admin_tok.get("access_token"),
        body={"username": name, "password": "pass123456", "is_admin": False}, expect=(200, 201),
    )
    if st not in (200, 201):
        raise SystemExit(f"cannot prepare user {name}: {st} {created}")
    tok2, _ = call("POST", "/api/auth/login", body={"username": name, "password": "pass123456"}, expect=200)
    return tok2["access_token"]


# ── 准备三个账号 ──
A = ensure_user("smoke_a")
B = ensure_user("smoke_b")
C = ensure_user("smoke_c")

# ── 1. A 建组（创建者自动 owner）+ 列表出现 ──
org, _ = call("POST", "/api/orgs", token=A, body={"name": "冒烟测试组", "description": "P3-G smoke"}, expect=201)
oid = org["id"]
assert org["my_role"] == "owner", org
lst, _ = call("GET", "/api/orgs", token=A)
assert any(o["id"] == oid for o in lst["orgs"])
print(f"1. create+list OK  org={oid} slug={org['slug']} role={org['my_role']}")

# ── 2. 成员表：只有 A(owner) ──
mem, _ = call("GET", f"/api/orgs/{oid}/members", token=A)
assert len(mem) == 1 and mem[0]["role"] == "owner"
owner_mid = mem[0]["id"]
print(f"2. members OK  owner_member_id={owner_mid}")

# ── 3. 邀请：B(editor) / C(viewer)，链接一次性 ──
inv_b, _ = call("POST", f"/api/orgs/{oid}/invites", token=A, body={"role": "editor"}, expect=201)
assert inv_b["invite_url"].startswith("/invite/")
print(f"3. invite created OK  url={inv_b['invite_url'][:24]}... role={inv_b['role']}")
inv_c, _ = call("POST", f"/api/orgs/{oid}/invites", token=A, body={"role": "viewer", "expires_hours": 24}, expect=201)

# 公开预览（无 token）
prev, _ = call("GET", "/api/invites/" + inv_b["invite_url"].split("/")[-1])
assert prev["org_name"] == "冒烟测试组" and prev["role"] == "editor", prev

# ── 4. B 接受邀请入组 ──
acc, _ = call("POST", "/api/invites/" + inv_b["invite_url"].split("/")[-1] + "/accept", token=B, expect=200)
assert acc == {"org_id": oid, "my_role": "editor"}, acc
mem, _ = call("GET", f"/api/orgs/{oid}/members", token=B)
b_row = next(m for m in mem if m["user"]["username"] == "smoke_b")
print(f"4. accept OK  B member_id={b_row['id']} role={b_row['role']}")

# 同一链接不能再用（已被 B 使用）
call("POST", "/api/invites/" + inv_b["invite_url"].split("/")[-1] + "/accept", token=C, expect=410)

# ── 5. 角色下拉改角色：editor → viewer（A 操作 B 行）──
upd, _ = call("PATCH", f"/api/orgs/{oid}/members/{b_row['id']}", token=A, body={"role": "viewer"})
assert upd["role"] == "viewer", upd
print("5. role change editor->viewer OK")
# 改回 editor（供后续断言）
call("PATCH", f"/api/orgs/{oid}/members/{b_row['id']}", token=A, body={"role": "editor"})

# ── 6. 红线：改/移 owner 必须被拒 ──
call("PATCH", f"/api/orgs/{oid}/members/{owner_mid}", token=A, body={"role": "admin"}, expect=403)
call("DELETE", f"/api/orgs/{oid}/members/{owner_mid}", token=A, expect=403)
print("6. owner protected OK  (PATCH/DELETE on owner -> 403)")

# viewer 无权管理（B 已是 editor，先用 C？C 还没入组=404；用 B 的 editor 身份试管理端点）
call("GET", f"/api/orgs/{oid}/invites", token=B, expect=403)

# ── 7. 撤销 C 的 pending 邀请 ──
call("DELETE", f"/api/orgs/{oid}/invites/{inv_c['id']}", token=A, expect=204)
inv_list, _ = call("GET", f"/api/orgs/{oid}/invites", token=A)
c_row = next(i for i in inv_list if i["id"] == inv_c["id"])
assert c_row["status"] == "revoked", c_row
print("7. invite revoke OK  status=revoked")

# ── 8. 详情 PATCH 改名（设置 Tab 数据源）──
patched, _ = call("PATCH", f"/api/orgs/{oid}", token=A, body={"name": "冒烟测试组2"})
assert patched["name"] == "冒烟测试组2"

bad = [r for r in results if not r[0]]
print(f"\nSMOKE RESULT: {len(results) - len(bad)}/{len(results)} assertions passed, {len(bad)} failed")
for r in bad:
    print("  FAIL:", r[:3], "got", r[3], "want", r[4])
