"""测试用例集（Run 13）：保存参数集 + 期望输出，一键回归对比。

- GET  /api/flows/{flow_id}/testcases：用例列表
- POST /api/flows/{flow_id}/testcases：保存用例（params + expected）
- PATCH /api/testcases/{case_id}：更新（改名 / 换参数 / 换期望）
- DELETE /api/testcases/{case_id}：删除
- POST /api/testcases/{case_id}/run：跑单个用例并对比
- POST /api/flows/{flow_id}/testcases/run-all：一键回归——全部用例跑一遍，
  逐字段对比期望输出，返回每个用例 pass/fail 与差异明细
- GET  /api/testcases/{case_id}/runs：单用例运行历史（Run49-D，最近 N 次倒序）
- GET  /api/flows/{flow_id}/testcases/runs：按流程聚合运行历史（Run49-D，
  一键回归汇总条点开用，runs 带 case_name）
- GET  /api/flows/{flow_id}/testcases/export：用例集导出（Run45-C，可携带 JSON，
  跨实例迁移/备份）
- POST /api/flows/{flow_id}/testcases/import：用例集导入（Run45-C，按名 upsert，
  非法单条跳过不阻断整批）
- POST /api/flows/{flow_id}/testcases/batch-delete：批量删除（Run47-E，ids 数组，
  逐条校验归属，越权/不存在跳过并报告，审计 batch=True）
- DELETE /api/flows/{flow_id}/testcases：清空当前流程全部用例（Run47-E，
  二次确认由前端做，审计汇总一行）
- POST /api/flows/{flow_id}/testcases/{case_id}/duplicate：复制用例（Run50-D，
  复制为「{原名} 副本」，params/expected 深拷贝、created_at 刷新；重名允许）
- POST /api/testcases/{case_id}/accept-actual：采纳最近一次成功执行的实际输出
  为新期望（Run53-A，回归失败一键闭环；409 = 无可采纳记录）
- run / run-all 支持可选查询参数 include_actual=true：响应附带本次实际输出
  （Run53-A，供前端「更新期望」按钮直接采纳，无需手抄 JSON）

Run46-E：回归失败站内通知——run-all 有失败/错误用例、或单用例运行失败时，
通知当前用户（kind=testcase_failed，title 含流程名，body 汇总失败 N/总 M +
失败用例名列表；1h 同 kind+title 去重；仅站内不推外部渠道，Q1 外部推送范围外）。

对比口径：输出记录列表逐条逐字段比较（顺序敏感）；期望与实际的
「记录数」和「首条差异」都会返回，方便定位回归。
"""
from __future__ import annotations

import copy as _copy
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..audit import client_ip, write_audit
from ..services.change_log import record_change
from ..db import get_db
from ..engine.dsl import Flow as FlowModel
from ..models import Flow, FlowTestCase, FlowTestCaseRun, User
from ..notify import notify_testcase_failed
from ..runner import build_engine, build_flow_model
# P2-F：resolve_org_id 供用例 create/duplicate 接 X-Org-Id 落组织归属（经流程级联语义）
from .deps import get_current_user, get_owned_or_404, resolve_org_id

router = APIRouter(tags=["testcases"])

# Run49-D：失败原因落库截断上限（执行错误可能含完整 SQL/长堆栈；同 Run42-D 的
# 500 截断保护思路，放宽到 2000 兼顾可读性与行体积）
_RUN_ERROR_MAX = 2000


def _extract_records(output: Any) -> list | None:
    """兼容输出节点 {records, count} 与裸列表两种形状。"""
    if isinstance(output, list):
        return output
    if isinstance(output, dict) and isinstance(output.get("records"), list):
        return output["records"]
    return None


def _row(c: FlowTestCase) -> dict:
    return {
        "id": c.id,
        "flow_id": c.flow_id,
        "name": c.name,
        "params": c.params or {},
        "expected": c.expected,
        # W3：最近一次运行结果（NULL = 从未跑过）
        "last_pass": c.last_pass,
        "last_run_at": c.last_run_at.isoformat() if c.last_run_at else None,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
    }


def _load_dsl(flow: Flow) -> FlowModel:
    try:
        return build_flow_model(flow.id, flow.name, flow.dsl)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"DSL 校验失败: {exc}") from exc


def _compare(actual: list, expected: Any) -> dict:
    """逐条逐字段对比。返回 {pass, detail}。"""
    # Run58-B：行数期望——expected = {"row_count": N} 只比行数不比内容。
    # 「从运行存为测试用例」的默认期望形态：数据漂移不误报，行数变化才红；
    # 判定先于 records 提取（该形状无 records 键，落入整包对比会永远失败）。
    if isinstance(expected, dict) and "row_count" in expected and "records" not in expected:
        want = expected["row_count"]
        if not isinstance(want, int) or want < 0:
            return {"pass": False, "detail": "row_count 期望必须是 ≥0 的整数"}
        same = len(actual) == want
        detail = f"行数一致（{len(actual)} 行）" if same else f"行数不一致：实际 {len(actual)} 行 vs 期望 {want} 行"
        return {"pass": same, "detail": detail}
    exp_records = _extract_records(expected) if expected is not None else None
    if expected is not None and exp_records is None:
        # 期望不是记录列表（如标量输出）：整包 JSON 对比
        same = expected == {"records": actual, "count": len(actual)}
        return {"pass": same, "detail": "期望输出形状不支持逐行对比，按整包比较"}
    if expected is None:
        return {"pass": True, "detail": "无期望输出（仅记录实际结果）"}
    assert exp_records is not None
    assert isinstance(exp_records, list)
    if len(actual) != len(exp_records):
        return {
            "pass": False,
            "detail": f"行数不一致：实际 {len(actual)} 行 vs 期望 {len(exp_records)} 行",
        }
    for i, (a, e) in enumerate(zip(actual, exp_records)):
        if a != e:
            diff_keys = sorted(set(a.keys()) | set(e.keys()))
            diffs = [k for k in diff_keys if a.get(k) != e.get(k)]
            return {
                "pass": False,
                "detail": f"第 {i + 1} 行不一致，字段: {', '.join(diffs[:6])}",
                "row": i + 1,
                "actual": a,
                "expected": e,
            }
    return {"pass": True, "detail": f"{len(actual)} 行完全一致"}


def _run_case(db: Session, flow: Flow, params: dict) -> dict:
    """用流程当前草稿 DSL 执行一次，返回 {output, records, duration_ms, error}。"""
    f = _load_dsl(flow)
    # U2：同流程并发互斥——同一流程同时只允许一个执行实例（试运行/调度/开放端口/
    # Webhook/重跑与用例运行互斥），占用中 409。
    from ..runner import acquire_flow_run, release_flow_run

    if not acquire_flow_run(flow.id):
        raise HTTPException(status_code=409, detail="该流程正在运行中，请稍后再试")
    try:
        engine = build_engine(db)
        result = engine.run(f, params or {})
    finally:
        release_flow_run(flow.id)
    records = _extract_records(result.output)
    return {
        "output": result.output,
        "records": records,
        "duration_ms": result.duration_ms,
        "error": result.error,
    }


# ---------- Run49-D：运行历史 ----------

def _record_run(
    db: Session,
    c: FlowTestCase,
    *,
    pass_: bool,
    error: str,
    row_count: int,
    duration_ms: int,
    records: Any | None = None,
) -> None:
    """落一条运行历史（与写 last_pass 同一事务提交，成功/失败/异常均插入）。

    error 存失败原因（执行错误原文 / 对比失败的首条差异摘要），截断保护；
    params 为执行时参数快照（与用例当前 params 一致）。
    records（Run53-A）：本次实际输出记录（记录列表；标量输出存原始输出值；
    执行错误为 NULL），供 accept-actual「采纳本次实际输出为期望」读取。
    """
    db.add(
        FlowTestCaseRun(
            case_id=c.id,
            flow_id=c.flow_id,
            params=c.params or {},
            pass_=pass_,
            error=(error or "")[:_RUN_ERROR_MAX],
            row_count=row_count,
            duration_ms=duration_ms,
            records=records,
        )
    )


def _run_row(r: FlowTestCaseRun) -> dict:
    return {
        "id": r.id,
        "case_id": r.case_id,
        "flow_id": r.flow_id,
        "params": r.params or {},
        "pass": r.pass_,
        "error": r.error or "",
        "row_count": r.row_count,
        "duration_ms": r.duration_ms,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


# ---------- CRUD ----------

@router.get("/api/flows/{flow_id}/testcases")
def list_testcases(
    flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    return [_row(c) for c in flow.testcases]


@router.post("/api/flows/{flow_id}/testcases", status_code=201)
def create_testcase(
    flow_id: int,
    body: dict,
    x_org_id: str = Header(default=""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """保存用例：{name, params, expected?}。name 必填；expected 可选（空则仅记录实际结果）。

    orgspace P2-F：用例随宿主流程走——带头创建时校验头并落 org_id
    （伪造/非成员 404），不带头 NULL 个人空间存量不变。
    """
    # orgspace P2-F：先校验组织上下文（非法头 404 不泄露存在性）
    org_id = resolve_org_id(x_org_id, db, user)
    from .flows import org_write_role_or_403

    org_write_role_or_403(db, user, org_id)
    flow = get_owned_or_404(db, Flow, flow_id, user)
    name = str(body.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail="用例名称不能为空")
    params = body.get("params")
    if params is not None and not isinstance(params, dict):
        raise HTTPException(status_code=422, detail="params 必须是 JSON 对象")
    c = FlowTestCase(
        flow_id=flow.id,
        name=name,
        params=params or {},
        expected=body.get("expected"),
        owner_id=user.id,
        org_id=org_id,
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    record_change(
        db, actor=user, entity=c, action="create", entity_type="testcase",
        summary=f"{user.nickname or user.username} 在 流程《{flow.name}》 创建了 测试用例《{c.name}》",
    )
    db.commit()
    return _row(c)


@router.patch("/api/testcases/{case_id}")
def patch_testcase(
    case_id: int,
    body: dict,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    c = get_owned_or_404(db, FlowTestCase, case_id, user)
    if "name" in body:
        name = str(body.get("name") or "").strip()
        if not name:
            raise HTTPException(status_code=422, detail="用例名称不能为空")
        c.name = name
    if "params" in body:
        if body["params"] is not None and not isinstance(body["params"], dict):
            raise HTTPException(status_code=422, detail="params 必须是 JSON 对象")
        c.params = body["params"] or {}
    if "expected" in body:
        c.expected = body["expected"]
    record_change(
        db, actor=user, entity=c, action="update", entity_type="testcase",
        summary=f"{user.nickname or user.username} 更新了 测试用例《{c.name}》",
    )
    db.commit()
    db.refresh(c)
    return _row(c)


@router.delete("/api/testcases/{case_id}", status_code=204)
def delete_testcase(
    case_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    c = get_owned_or_404(db, FlowTestCase, case_id, user)
    owner_flow = db.get(Flow, c.flow_id)
    record_change(
        db, actor=user, entity=c, action="delete", entity_type="testcase",
        summary=f"{user.nickname or user.username} 删除了 测试用例《{c.name}》",
        org_id=getattr(owner_flow, "org_id", None) if owner_flow is not None else None,
    )
    db.delete(c)
    db.commit()


# ---------- Run50-D：复制用例（相似断言快速派生，同流程不同参数/期望值） ----------

@router.post("/api/flows/{flow_id}/testcases/{case_id}/duplicate", status_code=201)
def duplicate_testcase(
    flow_id: int,
    case_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run50-D 复制用例：复制为「{原名} 副本」，params/expected 深拷贝，created_at 刷新。

    - 归属隔离沿用 get_owned_or_404 路径：流程与用例均须归属当前用户，
      越权/不存在统一 404（不泄露存在性）；用例不属于该流程同样 404；
    - 副本为全新行：owner 归当前用户，last_pass/last_run_at 重置为未运行态
      （副本从未跑过），created_at/updated_at 为复制时刻；
    - 命名冲突：允许重名（与流程复制 duplicate 语义一致，不强制唯一）；
    - 审计 action=duplicate / resource=testcase，detail 记录 {case_name, new_id}
      （源 id 与 flow_id 一并记录便于追溯；params/expected 值不落审计）。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    c = get_owned_or_404(db, FlowTestCase, case_id, user)
    if c.flow_id != flow.id:
        # 用例不属于该流程：统一 404（同 batch-delete 的越权语义，不泄露存在性）
        raise HTTPException(status_code=404, detail="测试用例不存在")
    copy = FlowTestCase(
        flow_id=flow.id,
        name=f"{c.name} 副本",
        params=_copy.deepcopy(c.params or {}),
        expected=_copy.deepcopy(c.expected) if c.expected is not None else None,
        owner_id=user.id,
        # orgspace P2-F：副本继承源用例组织归属（组织内复制不逃逸到个人空间）
        org_id=c.org_id,
    )
    db.add(copy)
    db.flush()
    write_audit(
        db, user, "duplicate", "testcase", copy.id,
        {"case_name": copy.name, "new_id": copy.id, "source_id": c.id, "flow_id": flow.id},
        ip=client_ip(request),
    )
    db.commit()
    db.refresh(copy)
    return _row(copy)


class BatchTestcaseDeleteBody(BaseModel):
    """Run47-E 批量删除用例请求体：ids 数组（同请求内重复 id 只处理一次）。"""

    ids: list[int]


@router.post("/api/flows/{flow_id}/testcases/batch-delete")
def batch_delete_testcases(
    flow_id: int,
    body: BatchTestcaseDeleteBody,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run47-E 批量删除用例：ids 数组，逐条校验归属，返回 {deleted, skipped}。

    - 流程本身须归属当前用户（get_owned_or_404，他人流程统一 404 不泄露存在性）；
    - 逐条校验：不存在 → skipped(not_found)；属于其他流程 / 他人创建的用例
      → skipped(forbidden)；同请求内重复 id 只处理一次；越权/不存在静默跳过并报告；
    - 审计：每条删除落一行（action=testcase_delete / resource=testcase，
      detail 含 flow_id + batch=True，与 runs.py batch-delete 同款模式）；
    - 与 Run45-C 导入兼容：导入产生的大量用例可直接批量清理（资产治理闭环）。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if not body.ids:
        raise HTTPException(status_code=422, detail="ids 不能为空")
    seen: set[int] = set()
    deleted = 0
    skipped: list[dict[str, Any]] = []
    for case_id in body.ids:
        if case_id in seen:  # 同一请求内重复 id 只处理一次
            continue
        seen.add(case_id)
        c = db.get(FlowTestCase, case_id)
        if c is None:
            skipped.append({"id": case_id, "reason": "not_found"})
            continue
        if c.flow_id != flow.id:
            skipped.append({"id": case_id, "reason": "forbidden"})
            continue
        if not user.is_admin and c.owner_id != user.id:
            skipped.append({"id": case_id, "reason": "forbidden"})
            continue
        write_audit(
            db, user, "testcase_delete", "testcase", c.id,
            {"flow_id": flow.id, "batch": True},
            ip=client_ip(request),
        )
        db.delete(c)
        deleted += 1
    db.commit()
    return {"deleted": deleted, "skipped": skipped}


@router.delete("/api/flows/{flow_id}/testcases")
def clear_testcases(
    flow_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run47-E 清空当前流程全部用例（二次确认由前端做，避免误清空）。

    - 流程归属校验同上（他人流程统一 404）；
    - 返回 {deleted: N}；无用例返回 {deleted: 0} 不报错（幂等）；
    - 审计汇总一行（action=testcase_delete / resource=flow，detail 含
      count + batch=True + clear_all=True）。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    cases = list(flow.testcases)
    for c in cases:
        db.delete(c)
    write_audit(
        db, user, "testcase_delete", "flow", flow.id,
        {"count": len(cases), "batch": True, "clear_all": True},
        ip=client_ip(request),
    )
    db.commit()
    return {"deleted": len(cases)}


# ---------- Run45-C：用例集导出 / 导入（跨实例迁移，回归资产可携带） ----------

@router.get("/api/flows/{flow_id}/testcases/export")
def export_testcases(
    flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """导出用例集为可携带 JSON（开发→测试→生产迁移 / 备份恢复）。

    返回 {flow_id, flow_name, exported_at, schema_version: 1, cases: [...]}；
    cases 仅含业务字段（name/params/expected，expected 可空），去掉 id/flow_id/
    owner_id/created_at/last_pass 等实例态字段——导入方不依赖任何内部编号。
    无用例返回 cases: []（不 404，便于空流程备份与前端导出占位）。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    cases = [
        {
            "name": c.name,
            "params": c.params or {},
            "expected": c.expected,
        }
        for c in flow.testcases
    ]
    return {
        "flow_id": flow.id,
        "flow_name": flow.name,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "schema_version": 1,
        "cases": cases,
    }


@router.post("/api/flows/{flow_id}/testcases/import")
def import_testcases(
    flow_id: int,
    body: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """批量导入用例集（Run45-C）：import 语义 = 迁移恢复（按名 upsert）。

    - 请求体为 export 形状（含 cases 数组）或仅 {cases: [...]}，字段对齐导出；
    - 逐条校验复用 create_testcase 同款规则：name 非空（strip 后）、params 为
      JSON 对象（expected 与 create 一致接受任意 JSON 值，列表/对象均可）；
      非法单条跳过并记入 errors 说明原因，不阻断整批（对齐 Run43-D 批量导入先例）；
    - 已存在同名用例 → 覆盖更新 params/expected（参数一致则值不变，仍是恢复语义）；
      同一请求内重复名：后到覆盖先到（顺序处理）；
    - 返回 {imported, skipped, errors: [{name, reason}]}；
    - 审计 action=testcases_import / resource=flow，detail 只记数量与失败原因
      分布（安全约定：用例参数值不落审计）。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="请求体必须是 JSON 对象")
    cases = body.get("cases")
    if cases is None:
        raise HTTPException(status_code=422, detail="缺少 cases 数组")
    if not isinstance(cases, list):
        raise HTTPException(status_code=422, detail="cases 必须是数组")

    existing = {c.name: c for c in flow.testcases}
    imported = 0
    skipped = 0
    errors: list[dict[str, Any]] = []

    for item in cases:
        if not isinstance(item, dict):
            skipped += 1
            errors.append({"name": "", "reason": "用例必须是 JSON 对象"})
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            skipped += 1
            errors.append({"name": "", "reason": "用例名称不能为空"})
            continue
        params = item.get("params")
        if params is not None and not isinstance(params, dict):
            skipped += 1
            errors.append({"name": name, "reason": "params 必须是 JSON 对象"})
            continue
        row = existing.get(name)
        if row is None:
            row = FlowTestCase(
                flow_id=flow.id,
                name=name,
                params=params or {},
                expected=item.get("expected"),
                owner_id=user.id,
            )
            db.add(row)
            existing[name] = row
        else:
            # upsert：同名覆盖更新（迁移恢复语义，参数一致则值不变）
            row.params = params or {}
            row.expected = item.get("expected")
        imported += 1

    write_audit(
        db, user, "testcases_import", "flow", flow.id,
        {
            "imported": imported,
            "skipped": skipped,
            "error_reasons": [e["reason"] for e in errors],
        },
        ip=client_ip(request),
    )
    db.commit()
    return {"imported": imported, "skipped": skipped, "errors": errors}


# ---------- 运行与回归 ----------

@router.post("/api/testcases/{case_id}/run")
def run_testcase(
    case_id: int,
    include_actual: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """跑单个用例：用当前草稿 DSL 执行，与期望输出对比。结果落库（W3）。

    失败（执行错误 / 与期望不符）→ 站内通知当前用户（Run46-E，kind=testcase_failed）。
    include_actual（Run53-A）：true 时响应增加 actual 字段——本次实际输出记录列表
    （标量输出为 null），执行错误为 null；默认 false 保持既有响应形状兼容。
    """
    c = get_owned_or_404(db, FlowTestCase, case_id, user)
    flow = get_owned_or_404(db, Flow, c.flow_id, user)
    r = _run_case(db, flow, c.params or {})
    # W3：最近一次运行结果落库（异常路径也写 last_pass=False，时间始终记录）
    # Run49-D：同一事务另落一条运行历史（只增不删，可追溯）
    # Run53-A：records 存本次实际输出（执行错误 NULL；标量输出存原始输出值）
    c.last_run_at = datetime.now(timezone.utc)
    if r["error"]:
        c.last_pass = False
        _record_run(db, c, pass_=False, error=r["error"], row_count=0, duration_ms=r["duration_ms"], records=None)
        db.commit()
        # Run46-E：单用例运行失败 → 站内通知（1h 同 kind+title 去重由 notify 负责）
        notify_testcase_failed(db, flow, failed=1, total=1, failed_names=[c.name])
        db.commit()
        resp: dict[str, Any] = {
            "id": c.id, "name": c.name, "pass": False, "error": r["error"], "duration_ms": r["duration_ms"],
        }
        if include_actual:
            resp["actual"] = None
        return resp
    cmp = _compare(r["records"] or [], c.expected)
    c.last_pass = cmp["pass"]
    # 对比失败时 error 存首条差异摘要（「每次差异多少」可追溯）
    _record_run(
        db, c,
        pass_=cmp["pass"],
        error="" if cmp["pass"] else cmp["detail"],
        row_count=len(r["records"] or []),
        duration_ms=r["duration_ms"],
        records=r["records"] if r["records"] is not None else r["output"],
    )
    db.commit()
    if not cmp["pass"]:
        notify_testcase_failed(db, flow, failed=1, total=1, failed_names=[c.name])
        db.commit()
    resp = {
        "id": c.id,
        "name": c.name,
        "pass": cmp["pass"],
        "detail": cmp["detail"],
        "row_count": len(r["records"] or []),
        "duration_ms": r["duration_ms"],
    }
    if include_actual:
        resp["actual"] = r["records"]
    return resp


@router.post("/api/flows/{flow_id}/testcases/run-all")
def run_all_testcases(
    flow_id: int,
    include_actual: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """一键回归：全部用例按顺序执行并对比，返回逐用例结果 + 汇总。结果落库（W3）。

    有失败/错误用例 → 站内通知当前用户（Run46-E，kind=testcase_failed，
    body 汇总失败 N/总 M + 失败用例名列表，最多列 5 个）；全绿不通知。
    include_actual（Run53-A）：true 时每个用例结果增加 actual 字段（本次实际输出
    记录列表；标量输出为 null），执行错误为 null；默认 false 保持既有响应形状兼容。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if not flow.dsl.get("nodes"):
        raise HTTPException(status_code=400, detail="流程为空，无法回归：请先添加节点")
    results = []
    records_list: list[Any | None] = []  # 与 results 平行：本次实际输出（Run53-A 落库）
    for c in flow.testcases:
        r = _run_case(db, flow, c.params or {})
        if r["error"]:
            row: dict[str, Any] = {"id": c.id, "name": c.name, "pass": False, "error": r["error"], "duration_ms": r["duration_ms"]}
            if include_actual:
                row["actual"] = None
            results.append(row)
            records_list.append(None)
            continue
        cmp = _compare(r["records"] or [], c.expected)
        row = {
            "id": c.id,
            "name": c.name,
            "pass": cmp["pass"],
            "detail": cmp["detail"],
            "row_count": len(r["records"] or []),
            "duration_ms": r["duration_ms"],
        }
        if include_actual:
            row["actual"] = r["records"]
        results.append(row)
        records_list.append(r["records"] if r["records"] is not None else r["output"])
    # W3：汇总后逐条写回最近结果（异常路径也写 last_pass=False），一次提交
    # Run49-D：同一事务逐条另落运行历史（只增不删；error 存执行错误原文 /
    # 对比失败的首条差异摘要，成功为空串）
    # Run53-A：records 存本次实际输出（执行错误 NULL；标量输出存原始输出值）
    now = datetime.now(timezone.utc)
    for c, res, rec in zip(flow.testcases, results, records_list):
        c.last_pass = res["pass"]
        c.last_run_at = now
        _record_run(
            db, c,
            pass_=res["pass"],
            error=res.get("error") or (res.get("detail") if not res["pass"] else ""),
            row_count=res.get("row_count", 0),
            duration_ms=res.get("duration_ms", 0),
            records=rec,
        )
    db.commit()
    failed_count = sum(1 for r in results if not r["pass"])
    # Run46-E：有失败 → 站内通知当前用户（全绿 / 无用例不通知；1h 同 kind+title
    # 去重由 notify 负责，窗口内反复回归失败不刷屏）
    if failed_count > 0:
        notify_testcase_failed(
            db,
            flow,
            failed=failed_count,
            total=len(results),
            failed_names=[r["name"] for r in results if not r["pass"]],
        )
        db.commit()
    return {
        "total": len(results),
        "passed": sum(1 for r in results if r["pass"]),
        "failed": failed_count,
        "results": results,
    }


# ---------- Run53-A：采纳本次实际输出为期望（一键更新期望，免手抄 JSON） ----------

@router.post("/api/testcases/{case_id}/accept-actual")
def accept_testcase_actual(
    case_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run53-A 采纳最近一次成功执行的实际输出为新期望（回归失败一键闭环）。

    - 数据源：该用例运行历史（FlowTestCaseRun）中最近一条「成功执行」行
      （records 非 NULL = 无执行错误）的 records —— 单用例 run 与一键回归
      run-all 每次执行都会落一条（Run49-D + Run53-A records 列）；
    - 期望形态：records 为记录列表 → {"records": [...], "count": N}，与
      _compare 的行级对比期望格式一致；标量输出（records 非列表）→ 按整包
      JSON 处理：期望 = {"records": <原始输出>, "count": <len>}，与 _compare
      的「非记录列表期望 → 整包对比」判定对齐；
    - 无可用记录（从未运行 / 最近一次运行执行错误 → records 全为 NULL）→ 409
      中文 detail（提示先运行一次）；
    - 归属沿用 get_owned_or_404：越权 / 不存在统一 404（不泄露存在性）；
      未登录 401（get_current_user）；
    - 审计 action=testcase_accept_actual / resource=testcase，detail 记录
      {case_name, row_count}（期望值不落审计，同 PATCH 安全约定）；
    - 成功返回 {"updated": true, "expected": 新期望}（expected 回传供前端回显）。
    """
    c = get_owned_or_404(db, FlowTestCase, case_id, user)
    # 最近一条成功执行（无执行错误 = records 非 NULL；倒序取最新）
    last_ok = (
        db.query(FlowTestCaseRun)
        .filter(FlowTestCaseRun.case_id == c.id, FlowTestCaseRun.records.isnot(None))
        .order_by(FlowTestCaseRun.id.desc())
        .first()
    )
    if last_ok is None:
        raise HTTPException(
            status_code=409,
            detail="没有可采纳的实际输出：该用例从未运行成功，请先运行一次（最近一次运行执行出错也会导致无可用记录）",
        )
    records = last_ok.records
    if isinstance(records, list):
        # 记录列表：标准期望形态（与 _compare 行级对比一致）
        expected = {"records": records, "count": len(records)}
    else:
        # 标量输出（records 非列表）：按整包 JSON 处理——与 _compare 的期望形态
        # 判定对齐：非记录列表期望走「整包对比」（expected == {"records": actual,
        # "count": len(actual)}）。标量输出在 run 时 records 提取失败 → actual 视为
        # 空列表，故整包形态即 {"records": [], "count": 0}，采纳后重跑必 PASS。
        expected = {"records": [], "count": 0}
    c.expected = expected
    write_audit(
        db, user, "testcase_accept_actual", "testcase", c.id,
        {"case_name": c.name, "row_count": len(records) if isinstance(records, list) else 0},
        ip=client_ip(request),
    )
    db.commit()
    return {"updated": True, "expected": expected}


# ---------- Run49-D：运行历史查询 ----------

@router.get("/api/testcases/{case_id}/runs")
def testcase_run_history(
    case_id: int,
    limit: int = 20,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """单用例运行历史（最近 N 次，倒序）：时间 / 成败 / 行数 / 耗时 / 错误摘要。

    - limit 默认 20、上限 100（超限截断不报错，同 Run42-D 测试历史口径）；
    - 归属隔离沿用 get_owned_or_404：不存在 / 他人用例统一 404（不泄露存在性）；
    - 历史只增不删（无 DELETE 端点），随用例删除 ORM 级联清理；
    - 保留策略 TODO：settings_store retention 体系（Run48-B 先例）后续覆盖。
    """
    c = get_owned_or_404(db, FlowTestCase, case_id, user)
    limit = max(1, min(limit, 100))
    rows = (
        db.query(FlowTestCaseRun)
        .filter(FlowTestCaseRun.case_id == c.id)
        .order_by(FlowTestCaseRun.id.desc())
        .limit(limit)
        .all()
    )
    return [_run_row(r) for r in rows]


@router.get("/api/flows/{flow_id}/testcases/runs")
def flow_testcase_run_history(
    flow_id: int,
    limit: int = 20,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """按流程聚合的运行历史（最近 N 条，倒序）：一键回归后展示「本次 N 个用例
    通过/失败」可点开的历史列表（runs 每行带 case_name 供分组展示）。

    - 归属隔离沿用 get_owned_or_404（他人流程统一 404）；
    - 返回 {flow_id, total, runs}：total 为该流程累计历史条数（可分页），
      runs 为最近 N 条（默认 20，上限 100）；
    - 历史只增不删，随用例删除级联清理（同单用例历史端点口径）。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    limit = max(1, min(limit, 100))
    rows = (
        db.query(FlowTestCaseRun, FlowTestCase.name)
        .join(FlowTestCase, FlowTestCase.id == FlowTestCaseRun.case_id)
        .filter(FlowTestCaseRun.flow_id == flow.id)
        .order_by(FlowTestCaseRun.id.desc())
        .limit(limit)
        .all()
    )
    runs = [dict(_run_row(r), case_name=name) for r, name in rows]
    total = (
        db.query(FlowTestCaseRun)
        .filter(FlowTestCaseRun.flow_id == flow.id)
        .count()
    )
    return {"flow_id": flow.id, "total": total, "runs": runs}
