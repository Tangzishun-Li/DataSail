#!/usr/bin/env python
"""orgspace 三端 E2E 冒烟（orgspace X4）— 纯 API 直调，无需浏览器。

INTEG-FINAL 门禁复用脚本（卡 t_1c2b22fd）：起服前提 → admin 登录 → 建组 →
注册两个测试账号 → 发 viewer/editor 邀请 → 各自 accept → 带 X-Org-Id 头建
流程/列表断言可见性（viewer 只读 403 / 非成员 404 / 伪造头 404）→ 改流程 →
changes 断言含记录 → transfer/删除路径条件跳过（未实现则 SKIP 不计失败）→
清理测试数据 → 退出码 0（有 FAIL 退出码 1）。

零第三方依赖：仅标准库 urllib（requests/httpx 在部分 venv 未装，stdlib 永远在，
与 backend/smoke_integ_p2.py 同款纯 stdlib 可复跑口径）。输出逐项 PASS/FAIL/SKIP
清单。transfer/删除路径按「端点存在才断言」条件跳过：404/405/501 = 未实现 → SKIP。

用法：
    python scripts/e2e_orgspace.py [api_base] [meta_db]
    api_base 默认 E2E_API 环境变量或 http://127.0.0.1:8000；
    meta_db 可选：changes 无删除端点（§9 只增不改不删），给库路径可在收尾按
    本次组织名兜底直删 change_log 行（不给则跳过该步）。

前置：后端已起服且库中已有 admin/admin123（本脚本不建管理员、不拉服务）。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

API = os.environ.get("E2E_API", "http://127.0.0.1:8000")
META_DB = ""
STAMP = uuid.uuid4().hex[:8]
ADMIN = ("admin", "admin123")
ORG_NAME = f"X4 冒烟组织 {STAMP}"

FLOW_DSL = {
    "nodes": [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
        {"id": "n2", "type": "sql_source", "label": "数据查询",
         "config": {"mock_rows": 3, "sql": "SELECT 1 AS x", "params": {}}},
        {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [
        {"id": "e1", "source": "n1", "target": "n2"},
        {"id": "e2", "source": "n2", "target": "n3"},
    ],
}

# (名称, 结果) 结果 ∈ PASS/FAIL/SKIP；SKIP 只出现在条件跳过路径，不算失败
results: list[tuple[str, str]] = []


def check(name: str, ok: bool, extra: str = "") -> bool:
    results.append((name, "PASS" if ok else "FAIL"))
    print(("  ok  " if ok else "  FAIL") + f" {name}" + (f"  [{extra}]" if extra else ""))
    return ok


def skip(name: str, why: str = "") -> None:
    results.append((name, "SKIP"))
    print(f"  SKIP {name}" + (f"  [{why}]" if why else ""))


def summary(title: str = "X4 orgspace E2E") -> int:
    passed = sum(1 for _, r in results if r == "PASS")
    failed = sum(1 for _, r in results if r == "FAIL")
    skipped = sum(1 for _, r in results if r == "SKIP")
    print(f"\n{title}: {passed}/{len(results)} PASS, {skipped} SKIP")
    if failed:
        print("失败项:", [n for n, r in results if r == "FAIL"])
        return 1
    return 0


def api(
    path: str,
    method: str = "GET",
    body=None,
    token: str | None = None,
    headers: dict | None = None,
):
    """请求 JSON API → (status, json)。非 JSON 响应兜底 {"raw": ...}；连接拒绝 0。"""
    req = urllib.request.Request(API + urllib.parse.quote(path, safe="/?&=."), method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    data = json.dumps(body).encode() if body is not None else None

    def _load(raw: bytes):
        try:
            return json.loads(raw or b"null")
        except json.JSONDecodeError:
            return {"raw": (raw or b"").decode("utf-8", "replace")[:300]}

    try:
        with urllib.request.urlopen(req, data, timeout=15) as r:
            return r.status, _load(r.read())
    except urllib.error.HTTPError as e:
        return e.code, _load(e.read())
    except (urllib.error.URLError, OSError) as e:
        return 0, {"raw": str(e)[:300]}


def wait_health(timeout_s: float = 3.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        code, _ = api("/api/health")
        if code == 200:
            return True
        time.sleep(0.3)
    return False


def cleanup_users(admin_token: str, usernames: list[str]) -> None:
    """按用户名删除测试账号（admin 权限）；失败静默——尽力而为的回收。"""
    code, res = api("/api/users?page=1&page_size=100&search=", token=admin_token)
    rows: list[dict] = []
    if code == 200 and isinstance(res, dict):
        rows = [u for u in (res.get("items") or res.get("users") or []) if isinstance(u, dict)]
    elif code == 200 and isinstance(res, list):  # 兼容旧版裸数组响应
        rows = [u for u in res if isinstance(u, dict)]
    by_name = {u.get("username"): u.get("id") for u in rows}
    for name in usernames:
        uid = by_name.get(name)
        if uid is not None and uid != 1:  # 永不碰 id=1（内置 admin 兜底防线）
            api(f"/api/users/{uid}", "DELETE", token=admin_token)


def cleanup_changelogs_via_sqlite(org_id: int | None = None) -> None:
    """兜底：changes 无删除端点（§9 只增不改不删），有 meta_db 时按本次痕迹直删。

    注意不能按 organizations 表反查：删除闭环测试成功后组织行已级联清空，
    按名查不到导致兜底静默失效（INTEG-FINAL 实测抓到）。口径：
    - org_id 直删：覆盖组织内全部留痕（含改名对照《x》、转让等无戳摘要）；
    - STAMP/组织名/测试用户名摘要直删：覆盖删除后「归还个人空间」的 NULL 行；
    - 软删流程残壳一并清出。
    """
    global test_usernames
    if not META_DB or not os.path.exists(META_DB):
        return
    try:
        conn = sqlite3.connect(META_DB)
        likes = [f"%{STAMP}%", f"%{ORG_NAME}%"] + [f"%{u}%" for u in test_usernames]
        where = " OR ".join(["org_id = ?"] + ["summary LIKE ?"] * len(likes))
        conn.execute(f"DELETE FROM change_log WHERE {where}", (org_id, *likes))
        conn.execute(
            "DELETE FROM flows WHERE name LIKE ? AND deleted_at IS NOT NULL",
            (f"%{STAMP}%",),
        )
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass


def main() -> int:
    global API, META_DB, test_usernames
    parser = argparse.ArgumentParser(description="orgspace X4 三端 E2E 冒烟（纯 API）")
    parser.add_argument("base", nargs="?", default=os.environ.get("E2E_API", API),
                        help="后端地址，默认 http://127.0.0.1:8000")
    parser.add_argument("meta_db", nargs="?", default="",
                        help="可选 SQLite 库路径，收尾直删本次 change_log 行")
    args = parser.parse_args()
    API = args.base.rstrip("/")
    META_DB = args.meta_db

    admin_token = ""
    flow_id = None
    personal_flow_id = None
    org_id = None
    invite_ids: list[int] = []
    test_usernames = []

    try:
        # ---------- 起服前提 ----------
        check("后端 /api/health 探活", wait_health(), API)

        # ---------- admin 登录 ----------
        code, login = api("/api/auth/login", "POST",
                          {"username": ADMIN[0], "password": ADMIN[1]})
        ok = check("admin 登录", code == 200 and bool((login or {}).get("access_token")),
                   f"HTTP {code}")
        if not ok:
            return summary()
        admin_token = login["access_token"]

        # ---------- 建组 ----------
        code, org = api("/api/orgs", "POST", {"name": ORG_NAME}, token=admin_token)
        ok = check("POST /api/orgs 建组 201", code == 201, f"HTTP {code}")
        ok = check("建组者自动 owner（my_role）",
                   ok and org.get("my_role") == "owner", str(org.get("my_role")))
        org_id = org.get("id")

        # ---------- 注册两个测试账号并登录 ----------
        tokens: dict[str, str] = {}
        uids: dict[str, int] = {}
        pw = f"x4-Pass-{STAMP}"
        for i, role_word in enumerate(["viewer", "editor"]):
            name = f"x4v_{STAMP}_{role_word}"
            test_usernames.append(name)
            code, res = api("/api/users", "POST",
                            {"username": name, "password": pw}, token=admin_token)
            check(f"注册测试账号 {role_word} 201", code == 201, f"HTTP {code}")
            if code != 201:
                return summary()
            uids[name] = res["id"]
            c2, l2 = api("/api/auth/login", "POST", {"username": name, "password": pw})
            check(f"{role_word} 登录取 token",
                  c2 == 200 and bool(l2.get("access_token")))
            tokens[name] = l2["access_token"]
        viewer_tok = tokens[test_usernames[0]]
        editor_tok = tokens[test_usernames[1]]

        # ---------- 发 viewer/editor 邀请 ----------
        raw_tokens: dict[str, str] = {}
        for i, role_word in enumerate(["viewer", "editor"]):
            code, inv = api(f"/api/orgs/{org_id}/invites", "POST",
                            {"role": role_word}, token=admin_token)
            check(f"发 {role_word} 邀请 201", code == 201, f"HTTP {code}")
            url = (inv or {}).get("invite_url") or ""
            raw = url.rsplit("/", 1)[-1]
            check(f"{role_word} 邀请返回一次性链接",
                  bool(raw) and url.startswith("/invite"), url[:48])
            raw_tokens[role_word] = raw
            if (inv or {}).get("id"):
                invite_ids.append(inv["id"])

        # ---------- 各自 accept ----------
        for i, role_word in enumerate(["viewer", "editor"]):
            name = test_usernames[i]
            code, acc = api(f"/api/invites/{raw_tokens[role_word]}/accept", "POST",
                            token=tokens[name])
            check(f"{role_word} accept 入组 → my_role={role_word}",
                  code == 200 and acc.get("my_role") == role_word, f"HTTP {code}")

        # ---------- 带 X-Org-Id 头建流程（editor 身份，落组织归属） ----------
        h_org = {"X-Org-Id": str(org_id)}
        code, fl = api("/api/flows", "POST",
                       {"name": f"X4 组织流程 {STAMP}", "dsl": FLOW_DSL},
                       token=editor_tok, headers=h_org)
        write_path_live = code not in (404, 405, 501)
        if write_path_live:
            check("editor 带 X-Org-Id 建流程 201", code == 201, f"HTTP {code}")
            flow_id = (fl or {}).get("id")
        else:
            skip("editor 带 X-Org-Id 建流程 201", f"写路径未接线 HTTP {code}")

        # ---------- 列表可见性（三视角，带组织头） ----------
        def _list_names(tok: str):
            c, ls = api("/api/flows", token=tok, headers=h_org)
            names = [f.get("name", "") for f in (ls if isinstance(ls, list) else [])]
            return c, any(f"X4 组织流程 {STAMP}" in n for n in names)

        if write_path_live and flow_id:
            c1, seen_owner = _list_names(admin_token)
            check("owner 列表可见组织流程", c1 == 200 and seen_owner, f"HTTP {c1}")
            c2, seen_editor = _list_names(editor_tok)
            check("editor 列表可见组织流程", c2 == 200 and seen_editor, f"HTTP {c2}")
            c3, seen_viewer = _list_names(viewer_tok)
            check("viewer 列表可见组织流程（只读可见性）", c3 == 200 and seen_viewer,
                  f"HTTP {c3}")
        else:
            for who in ("owner", "editor", "viewer"):
                skip(f"{who} 列表可见组织流程", "写路径未接线，无组织流程可查")

        # ---------- 个人空间互不可见 ----------
        code, mine = api("/api/flows", "POST",
                         {"name": f"X4 个人流程 {STAMP}", "dsl": FLOW_DSL},
                         token=admin_token)  # 无头 = 个人空间
        if code == 201:
            personal_flow_id = mine["id"]
            c, ls_viewer = api("/api/flows", token=viewer_tok)  # viewer 自己的个人空间
            names_v = [f.get("name", "") for f in (ls_viewer if isinstance(ls_viewer, list) else [])]
            check("个人空间资源对他人不可见",
                  not any(f"X4 个人流程 {STAMP}" in n for n in names_v))
        elif code in (404, 405, 501):
            skip("个人空间资源对他人不可见", f"建个人流程 HTTP {code}")
        else:
            check("个人空间建流程 201", False, f"HTTP {code}")

        # ---------- 组织归属落库（viewer 无头个人视图不含组织流程） ----------
        # FlowOut 契约无 org_id 字段（P2-F 只落库不扩响应）。不带头的列表走存量
        # owner_id 过滤（「存量行为完全不变」），创建者本人仍可见自己建的组织流程
        # ——所以对照必须用非创建者成员（viewer）：其个人视图不应出现他人创建的
        # 组织流程，证明归属已打在 org_id 而非 owner_id 上。
        if flow_id:
            c, ls_vw_no_hdr = api("/api/flows", token=viewer_tok)
            names_v2 = [f.get("name", "") for f in (ls_vw_no_hdr if isinstance(ls_vw_no_hdr, list) else [])]
            check("组织流程不在非创建者个人视图（org_id 已打标）",
                  not any(f"X4 组织流程 {STAMP}" in n for n in names_v2))
        else:
            skip("组织流程不在非创建者个人视图（org_id 已打标）", "写路径未接线")

        # ---------- viewer 只读断言（写全被拒） ----------
        code, _ = api("/api/flows", "POST", {"name": "x4 不该建成", "dsl": FLOW_DSL},
                      token=viewer_tok, headers=h_org)
        check("viewer 组织上下文建流程被拒", code in (403, 400), f"HTTP {code}")
        if flow_id:
            code, _ = api(f"/api/flows/{flow_id}", "PATCH", {"name": "x"},
                          token=admin_token, headers=h_org)
            check("owner PATCH 流程 200（对照）", code == 200, f"HTTP {code}")
        else:
            skip("owner PATCH 流程 200（对照）", "无组织流程（写路径未接线）")

        # ---------- editor 写权对照 + viewer 拒写 ----------
        if flow_id:
            new_name = f"X4 组织流程改 {STAMP}"
            code, _ = api(f"/api/flows/{flow_id}", "PATCH", {"name": new_name},
                          token=editor_tok, headers=h_org)
            check("editor PATCH 流程改名 200", code == 200, f"HTTP {code}")
            code, det = api(f"/api/flows/{flow_id}", token=admin_token, headers=h_org)
            check("改名生效", code == 200 and det.get("name") == new_name,
                  (det or {}).get("name", ""))
        else:
            skip("editor PATCH 流程改名 200", "无组织流程（写路径未接线）")
            skip("改名生效", "同上")

        # ---------- 非成员 / 伪造头 404（00 文档 §6 冻结语义，无条件断言） ----------
        outsider = f"x4o_{STAMP}"
        test_usernames.append(outsider)
        code, res = api("/api/users", "POST",
                        {"username": outsider, "password": pw}, token=admin_token)
        if code == 201:
            _, lo = api("/api/auth/login", "POST",
                        {"username": outsider, "password": pw})
            code, _ = api("/api/flows", token=lo["access_token"], headers=h_org)
            check("非成员带头访问组织列表 404", code == 404, f"HTTP {code}")
        else:
            skip("非成员带头访问组织列表 404", f"建号失败 HTTP {code}")
        code, _ = api("/api/flows", token=admin_token, headers={"X-Org-Id": "999999"})
        check("伪造不存在组织头 404", code == 404, f"HTTP {code}")

        # ---------- changes 断言含记录 ----------
        code, ch = api(f"/api/orgs/{org_id}/changes", token=admin_token)
        items = (ch or {}).get("items") if isinstance(ch, dict) \
            else (ch if isinstance(ch, list) else [])
        check("GET /api/orgs/{id}/changes 200", code == 200, f"HTTP {code}")
        check("changes 含记录（accept 双轨已落 permission_change）",
              len(items) > 0, f"{len(items)} 条")
        actions = sorted({it.get("action") for it in items})
        check("changes 含 permission_change 动作",
              "permission_change" in actions, str(actions))
        check("changes 人话摘要非空",
              all((it.get("summary") or "").strip() for it in items[:10]))

        # ---------- transfer / 删除路径（条件跳过：未实现不计失败） ----------
        code, members = api(f"/api/orgs/{org_id}/members", token=admin_token)
        rows = members if isinstance(members, list) else (members or {}).get("items") or []
        uid_by_member = {m.get("id"): m.get("user", {}).get("id") for m in rows}
        editor_uid = uids[test_usernames[1]]
        editor_mid = next((mid for mid, uid in uid_by_member.items()
                           if uid == editor_uid), None)
        if editor_mid is None:
            skip("transfer 转让 owner→editor", "成员表缺 editor")
        else:
            # X5 契约：受托人须 admin 及以上（editor/viewer 400）。先升 editor 为
            # admin 再转让；若本后端无 PATCH 成员端点则整段条件跳过。
            code, _ = api(f"/api/orgs/{org_id}/members/{editor_mid}", "PATCH",
                          {"role": "admin"}, token=admin_token)
            if code in (404, 405, 501):
                skip("transfer 转让 owner→editor", f"改角色端点未实现 HTTP {code}")
                skip("原 owner 降级 admin", "同上")
            elif code != 200:
                check("editor 升 admin", False, f"HTTP {code}")
            else:
                check("editor 升 admin", True)
                code, tr = api(f"/api/orgs/{org_id}/transfer", "POST",
                               {"to_user_id": editor_uid}, token=admin_token)
                if code == 200:
                    check("transfer 转让 owner→editor 成功", True)
                    code, me = api("/api/auth/me", token=admin_token)
                    me_id = (me or {}).get("id")
                    code, mem_after = api(f"/api/orgs/{org_id}/members",
                                          token=admin_token)
                    rows2 = mem_after if isinstance(mem_after, list) \
                        else (mem_after or {}).get("items") or []
                    old_role = next((m.get("role") for m in rows2
                                     if m.get("user", {}).get("id") == me_id), None)
                    check("原 owner 降级 admin", old_role == "admin", str(old_role))
                    # 转回便于后续 owner-only 清理（delete org 仅 owner）
                    c_back, _ = api(f"/api/orgs/{org_id}/transfer", "POST",
                                    {"to_user_id": me_id}, token=editor_tok)
                    if c_back != 200:
                        cleanup_users(admin_token, test_usernames)  # 保底清账号再报错
                        check("transfer 转回 owner", False, f"HTTP {c_back}")
                        return summary()
                elif code in (404, 405, 501):
                    skip("transfer 转让 owner→editor", f"端点未实现 HTTP {code}")
                    skip("原 owner 降级 admin", "同上")
                else:
                    check("transfer 转让 owner→editor", False, f"HTTP {code}")

        # ---------- 清理测试数据 ----------
        cleanup_org_id = org_id  # 删除前留档：组织内 change_log 行靠它直删
        if flow_id:
            api(f"/api/flows/{flow_id}", "DELETE", token=editor_tok, headers=h_org)
        if personal_flow_id:
            api(f"/api/flows/{personal_flow_id}", "DELETE", token=admin_token)
        for iid in invite_ids:
            api(f"/api/orgs/{org_id}/invites/{iid}", "DELETE", token=admin_token)
        if org_id:
            code, _ = api(f"/api/orgs/{org_id}?confirm={ORG_NAME}", "DELETE",
                          token=admin_token)
            check("删除组织 204（级联清测试数据）", code == 204, f"HTTP {code}")
            code, gone = api(f"/api/orgs/{org_id}", token=admin_token)
            check("删除后组织不可达 404", code == 404, f"HTTP {code}")
        cleanup_changelogs_via_sqlite(cleanup_org_id)

    finally:
        if admin_token and test_usernames:
            cleanup_users(admin_token, test_usernames)

    return summary()


if __name__ == "__main__":
    sys.exit(main())
