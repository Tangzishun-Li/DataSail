"""测试用例集（Run 13）：保存参数集 + 期望输出，一键回归对比。

- GET  /api/flows/{flow_id}/testcases：用例列表
- POST /api/flows/{flow_id}/testcases：保存用例（params + expected）
- PATCH /api/testcases/{case_id}：更新（改名 / 换参数 / 换期望）
- DELETE /api/testcases/{case_id}：删除
- POST /api/testcases/{case_id}/run：跑单个用例并对比
- POST /api/flows/{flow_id}/testcases/run-all：一键回归——全部用例跑一遍，
  逐字段对比期望输出，返回每个用例 pass/fail 与差异明细

对比口径：输出记录列表逐条逐字段比较（顺序敏感）；期望与实际的
「记录数」和「首条差异」都会返回，方便定位回归。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..engine.dsl import Flow as FlowModel
from ..models import Flow, FlowTestCase, User
from ..runner import build_engine, build_flow_model
from .deps import get_current_user, get_owned_or_404

router = APIRouter(tags=["testcases"])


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
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """保存用例：{name, params, expected?}。name 必填；expected 可选（空则仅记录实际结果）。"""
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
    )
    db.add(c)
    db.commit()
    db.refresh(c)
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
    db.commit()
    db.refresh(c)
    return _row(c)


@router.delete("/api/testcases/{case_id}", status_code=204)
def delete_testcase(
    case_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    c = get_owned_or_404(db, FlowTestCase, case_id, user)
    db.delete(c)
    db.commit()


# ---------- 运行与回归 ----------

@router.post("/api/testcases/{case_id}/run")
def run_testcase(
    case_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """跑单个用例：用当前草稿 DSL 执行，与期望输出对比。结果落库（W3）。"""
    c = get_owned_or_404(db, FlowTestCase, case_id, user)
    flow = get_owned_or_404(db, Flow, c.flow_id, user)
    r = _run_case(db, flow, c.params or {})
    # W3：最近一次运行结果落库（异常路径也写 last_pass=False，时间始终记录）
    c.last_run_at = datetime.now(timezone.utc)
    if r["error"]:
        c.last_pass = False
        db.commit()
        return {"id": c.id, "name": c.name, "pass": False, "error": r["error"], "duration_ms": r["duration_ms"]}
    cmp = _compare(r["records"] or [], c.expected)
    c.last_pass = cmp["pass"]
    db.commit()
    return {
        "id": c.id,
        "name": c.name,
        "pass": cmp["pass"],
        "detail": cmp["detail"],
        "row_count": len(r["records"] or []),
        "duration_ms": r["duration_ms"],
    }


@router.post("/api/flows/{flow_id}/testcases/run-all")
def run_all_testcases(
    flow_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """一键回归：全部用例按顺序执行并对比，返回逐用例结果 + 汇总。结果落库（W3）。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if not flow.dsl.get("nodes"):
        raise HTTPException(status_code=400, detail="流程为空，无法回归：请先添加节点")
    results = []
    for c in flow.testcases:
        r = _run_case(db, flow, c.params or {})
        if r["error"]:
            results.append({"id": c.id, "name": c.name, "pass": False, "error": r["error"], "duration_ms": r["duration_ms"]})
            continue
        cmp = _compare(r["records"] or [], c.expected)
        results.append({
            "id": c.id,
            "name": c.name,
            "pass": cmp["pass"],
            "detail": cmp["detail"],
            "row_count": len(r["records"] or []),
            "duration_ms": r["duration_ms"],
        })
    # W3：汇总后逐条写回最近结果（异常路径也写 last_pass=False），一次提交
    now = datetime.now(timezone.utc)
    for c, res in zip(flow.testcases, results):
        c.last_pass = res["pass"]
        c.last_run_at = now
    db.commit()
    return {
        "total": len(results),
        "passed": sum(1 for r in results if r["pass"]),
        "failed": sum(1 for r in results if not r["pass"]),
        "results": results,
    }
