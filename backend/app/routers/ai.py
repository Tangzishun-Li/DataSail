"""E4：AI 辅助生成流程 — 自然语言 → 可运行 DSL（旗舰体验）。

- 调 OpenAI 兼容 /chat/completions（httpx，超时 30s）；
- 返回的 DSL 必须通过现有 validator + sqlguard 只读校验：非法则带错误回退重试 1 次，
  仍非法则 422 逐条列出错误；
- 未配置 AI_API_KEY 时返回 501（前端据此隐藏入口并提示原因）。

K2：试运行失败一键归因 — POST /api/ai/explain-error（DSL 摘要 + 错误原文 → 原因分析 +
修复建议），复用 _call_chat；无 Key 503，LLM 失败/非法 JSON 回退友好文案。

配置来自 .env：AI_BASE_URL / AI_API_KEY / AI_MODEL（见 app/config.py Settings）。
"""
from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from httpx import Client, RequestError
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..engine.dsl import Edge, Flow, Node
from ..engine.sqlguard import SqlGuardError, validate_readonly_sql
from ..engine.validator import DslValidationError, validate
from ..models import Flow as FlowModel
from ..models import FlowRun, FlowVersion, User
from .deps import get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/ai", tags=["ai"])

AI_TIMEOUT = 30.0
AI_MAX_RETRIES = 1  # 校验失败回退重试次数（共 2 次调用）

# DataSail DSL 说明 + 节点谱系 + 安全约束（注入 system prompt）
SYSTEM_PROMPT = """你是 DataSail 数帆低代码平台的数据流程设计师。用户用中文描述需求，你输出一份可直接运行的流程 DSL（JSON）。

DSL 结构：
{"nodes": [{"id": "n1", "type": "...", "label": "中文名", "config": {...}}], "edges": [{"id": "e1", "source": "n1", "target": "n2"}]}

节点类型与 config 字段（节点谱系）：
- start 开始（可选）：{"params": [{"name": "city", "type": "string", "required": false, "default": null, "description": "说明"}]}，声明请求参数
- sql_source 数据查询：{"datasource_id": null, "sql": "SELECT ...", "params": {}}，从数据库读数据
- csv_source CSV 数据：{"csv_text": "列1,列2\\n值1,值2", "has_header": true}，粘贴即数据源
- constant 常量数据：{"fields": ["name", "amount"], "rows": [{"name": "A", "amount": 100}]}，手工数据
- http_source HTTP 请求：{"method": "GET", "url": "https://...", "headers": {}, "body": "", "params": {}, "data_path": ""}
- transform 数据转换：{"operation": "map|filter|aggregate|dedup|compute|sort|limit", ...}
  - map 映射选字段：{"fields": [{"field": "name", "as": "姓名"}]}
  - filter 过滤：{"rules": [{"expr": "amount > 100"}]}（expr 是 Python 表达式，可引用记录字段）
  - aggregate 聚合：{"group_by": ["product"], "aggregations": [{"field": "amount", "func": "sum", "as": "total"}]}（func: sum|avg|min|max|count|count_distinct|median|percentile|string_agg|first|last；percentile 可带 percentile_p 0-100，string_agg 可带 separator，first/last 可带 order_by）
  - dedup 去重：{"dedup_on": ["id"]}
  - compute 计算列：{"expressions": [{"as": "gross", "expr": "price * qty"}]}
  - sort 排序：{"sort_by": [{"field": "total", "order": "desc"}]}
  - limit 限量：{"limit": 10}
- join 表连接：{"left_node": "n2", "right_node": "n3", "join_type": "inner|left|right|full|cross", "left_key": "id", "right_key": "id", "right_prefix": "", "max_rows": 10000}（right 以右表为主、full 左右未命中均补 None、cross 笛卡尔积默认上限 10000 行，超出截断并提示）
- union 集合运算：{"operation": "union|intersect|except"}，多路输入合并
- script 脚本（自定义 Python 代码）：{"code": "result = []\nfor r in data:\n    result.append({**r, 'gross': r['price'] * r['qty']})\ndata = result"}。输入帧绑定变量 data（list[dict]，无上游时 data=[]），把最终结果赋给 data（必须 list[dict]）；仅白名单内置函数（len/str/int/float/sorted/zip/enumerate/round/any/all 等），禁止 import/open/exec/eval/compile 与文件/网络/OS 访问；执行超时 2 秒、输出上限 10000 行；复杂计算/循环/条件组装优先用脚本节点
- branch 条件分支：{"condition": "amount > 100"}，真/假出边分别加 {"condition": true} / {"condition": false}
- output 输出：{"fields": [{"field": "name", "as": "客户名"}]}，空数组 = 输出全部字段
- note 便签：{"text": "说明"}，仅注释不执行

硬性约束（违反会被系统拒绝）：
1. SQL 只允许单条只读 SELECT：禁止分号、禁止 INSERT/UPDATE/DELETE/DROP/ALTER/CREATE 等任何写操作；
2. 节点 id 全局唯一；edges 的 source/target 必须引用已存在的节点 id；流程不允许存在循环依赖；
3. 通常从「开始」或数据源节点出发，链到「输出」节点结束；聚合、排序等中间处理用 transform；
4. 只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字。"""


class GenerateFlowRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000, description="中文自然语言描述")
    flow_name: str | None = Field(default=None, max_length=100, description="可选：生成流程的名称")


class ExplainErrorRequest(BaseModel):
    """K2：试运行失败一键归因入参——前端把当前画布 DSL + 错误原文（可带节点）交给 AI。"""

    flow_dsl: dict = Field(description="当前流程 DSL（前端画布状态）")
    error: str = Field(min_length=1, max_length=8000, description="运行错误原文（FlowRun.error）")
    node_id: str | None = Field(default=None, max_length=200, description="可选：出错节点 id")


@router.get("/status")
def ai_status(user: User = Depends(get_current_user)):
    """AI 生成可用性探测：前端据此决定是否渲染「AI 生成」按钮。"""
    enabled = bool(settings.ai_api_key)
    return {
        "enabled": enabled,
        "model": settings.ai_model if enabled else None,
        "reason": None if enabled else "AI 未配置：请在 .env 设置 AI_API_KEY 后重启",
    }


@router.post("/generate-flow")
def generate_flow(body: GenerateFlowRequest, user: User = Depends(get_current_user)):
    """自然语言 → 校验通过的 DSL。非法时带错误回退重试 1 次，仍非法则 422 逐条列出。"""
    if not settings.ai_api_key:
        raise HTTPException(status_code=501, detail="AI 未配置：请在 .env 设置 AI_API_KEY 后重启")

    dsl, errors, warnings = _generate_valid_dsl(body.prompt, body.flow_name)
    if dsl is None:
        detail = "DSL 校验失败（AI 重试后仍不通过）：\n" + "\n".join(f"- {e}" for e in errors)
        raise HTTPException(status_code=422, detail=detail)

    nodes_summary = [
        {"name": n["id"], "type": n["type"], "label": n.get("label") or n["id"]} for n in dsl["nodes"]
    ]
    return {
        "flow_dsl": dsl,
        "nodes_summary": nodes_summary,
        "edges_count": len(dsl["edges"]),
        "warnings": warnings or None,
    }


# K2：试运行失败一键归因——DSL 摘要 + 错误原文 → 原因分析 + 修复建议（AI 能力闭环）
EXPLAIN_SYSTEM_PROMPT = """你是 DataSail 数帆低代码平台的数据工程师，负责帮用户诊断试运行失败原因并给出修复建议。

用户会提供：
- 流程 DSL 摘要（节点 id/类型/名称 与 连线，可能含 SQL/表达式/HTTP 配置）；
- 运行错误原文（可能包含 SQL 错误、Python 表达式错误、HTTP 请求失败、字段缺失等）；
- 可选：出错节点 id。

你的任务：
1. 用通俗中文解释错误原因；结合 DSL 摘要定位到具体节点，若提供了节点 id 优先分析该节点；
2. 给出 2-4 条可操作的修复建议，具体到字段名/SQL 写法/配置项，不要空话。

硬性约束：
1. 只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字；
2. JSON 结构必须是 {"analysis": "错误原因分析（中文，80-300 字）", "suggestions": ["建议1", "建议2", ...]}；
3. suggestions 为 1-5 条字符串数组，每条不超过 100 字；
4. 不要臆造 DSL 中不存在的节点或字段。"""

# LLM 调用失败 / 返回非法 JSON 时的回退文案（需求约定：友好降级，不抛错打断用户）
EXPLAIN_FALLBACK_ANALYSIS = "AI 分析暂不可用，请检查 LLM 配置"


@router.post("/explain-error")
def explain_error(body: ExplainErrorRequest, user: User = Depends(get_current_user)):
    """试运行失败一键归因：DSL 摘要 + 错误原文 → {analysis, suggestions, node_id}。

    - 复用 _call_chat（同一 LLM 配置 / 30s 超时 / OpenAI 兼容接口）；
    - LLM 调用失败或返回非法 JSON → 200 回退友好文案（不打断用户）；
    - 未配置 Key → 503（本卡验收固定 503；generate-flow 沿用 501，前端均按
      ai_status 隐藏入口，两者互不影响）。
    """
    if not settings.ai_api_key:
        raise HTTPException(status_code=503, detail="AI 未配置：请在 .env 设置 AI_API_KEY 后重启")

    summary = _dsl_summary(body.flow_dsl)
    node_hint = f"（出错节点：{body.node_id}）" if body.node_id else ""
    user_msg = (
        f"流程 DSL 摘要：\n{json.dumps(summary, ensure_ascii=False)}\n\n"
        f"运行错误原文{node_hint}：\n{body.error}"
    )
    try:
        content = _call_chat(
            [
                {"role": "system", "content": EXPLAIN_SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ]
        )
    except HTTPException:
        # AI 服务 502（超时/上游错误/响应格式异常）：回退友好文案
        return {"analysis": EXPLAIN_FALLBACK_ANALYSIS, "suggestions": [], "node_id": body.node_id}

    analysis, suggestions = _parse_explain_result(content)
    if analysis is None:
        return {"analysis": EXPLAIN_FALLBACK_ANALYSIS, "suggestions": [], "node_id": body.node_id}
    return {"analysis": analysis, "suggestions": suggestions, "node_id": body.node_id}


# ---------- Run40-B：运行调优建议（roadmap #11「调优」半：运行历史 → 优化建议） ----------

class OptimizeSuggestRequest(BaseModel):
    """AI 调优建议入参：流程 id + 可选版本（缺省 = 该流程全部版本的最近运行）。"""

    flow_id: int = Field(description="流程 id（需有运行历史，否则返回可解释空结果）")
    version: str | None = Field(
        default=None, max_length=16, description="可选：只看该版本的运行记录（如 1.0 / draft）"
    )


OPTIMIZE_SYSTEM_PROMPT = """你是 DataSail 数帆低代码平台的数据工程师，负责基于运行历史给流程做性能调优建议（健康诊断）。

用户会提供：
- 流程名称与 DSL 摘要（节点 id/类型/名称 与关键配置：SQL/运算/条件/请求地址/连接键）；
- 最近 N 次运行的记录（运行 id/来源/状态/耗时/输出行数/错误摘要/节点级耗时）。

你的任务：
1. 用通俗中文概括运行表现：成功率、平均耗时、耗时波动、瓶颈节点（对比节点级耗时）；有失败运行就结合错误摘要分析根因；
2. 给出 2-5 条可操作的调优建议，类型包括：慢节点优化（标出 node_id）、可加缓存、SQL 索引/写法建议、输出裁剪/限量、减少多余节点等，具体到节点 id/字段名/配置项，不要空话。

硬性约束：
1. 只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字；
2. JSON 结构必须是 {"analysis": "运行表现概括（中文，80-300 字）", "suggestions": [{"text": "建议内容（不超过 120 字）", "node_id": "n2"}]}；
3. suggestions 为 1-5 条，text 必填；node_id 可选，且必须来自 DSL 摘要中真实存在的节点 id（没有对应节点就省略该字段）；
4. 不要臆造 DSL 中不存在的节点或字段。"""

# LLM 调用失败 / 返回非法 JSON 时的回退文案（与 explain-error 的 FALLBACK 对齐：友好降级，不打断用户）
OPTIMIZE_FALLBACK_ANALYSIS = "AI 调优建议暂不可用，请检查 LLM 配置"

# 无运行历史时的可解释空结果（200，前端原样展示提示）
OPTIMIZE_NO_RUNS_ANALYSIS = "该流程暂无运行历史，暂无法给出调优建议。请先试运行或发布后调用几次，再回来获取基于真实耗时的建议。"

OPTIMIZE_MAX_RUNS = 10  # 喂给 LLM 的最近运行条数


@router.post("/optimize-suggest")
def optimize_suggest(
    body: OptimizeSuggestRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """运行历史 → 优化建议：慢节点 / 可加缓存 / 索引建议（roadmap #11「调优」半）。

    - 复用 _call_chat / _parse_optimize_result（同一 LLM 配置 / 30s 超时 / OpenAI 兼容接口）；
    - 无 Key → 503（与 explain-error 同口径）；流程不存在/无权 → 404（不泄露存在性）；
    - 取该流程最近 10 次运行（可选按版本过滤：状态/耗时/行数/错误/节点耗时）+
      当前发布 DSL 摘要（指定版本优先）组装 prompt；
    - LLM 失败/非法 JSON → 200 回退友好文案；无运行历史 → 200 可解释空结果；
    - 返回 {analysis, suggestions: [{text, node_id?}], node_ids, runs_analyzed}。
    """
    if not settings.ai_api_key:
        raise HTTPException(status_code=503, detail="AI 未配置：请在 .env 设置 AI_API_KEY 后重启")

    flow = get_owned_or_404(db, FlowModel, body.flow_id, user)

    q = db.query(FlowRun).filter(FlowRun.flow_id == flow.id)
    if body.version:
        q = q.filter(FlowRun.version == body.version)
    runs = q.order_by(FlowRun.created_at.desc()).limit(OPTIMIZE_MAX_RUNS).all()

    if not runs:
        return {
            "analysis": OPTIMIZE_NO_RUNS_ANALYSIS,
            "suggestions": [],
            "node_ids": [],
            "runs_analyzed": 0,
        }

    dsl = _resolve_flow_dsl(db, flow, body.version)
    user_msg = (
        f"流程名称：{flow.name}\n\n"
        f"流程 DSL 摘要：\n{json.dumps(_dsl_summary(dsl) if dsl else {}, ensure_ascii=False)}\n\n"
        f"最近 {len(runs)} 次运行记录：\n"
        f"{json.dumps([_run_optimize_summary(r) for r in runs], ensure_ascii=False)}"
    )
    try:
        content = _call_chat(
            [
                {"role": "system", "content": OPTIMIZE_SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ]
        )
    except HTTPException:
        # AI 服务 502（超时/上游错误/响应格式异常）：回退友好文案
        return {
            "analysis": OPTIMIZE_FALLBACK_ANALYSIS,
            "suggestions": [],
            "node_ids": [],
            "runs_analyzed": len(runs),
        }

    analysis, suggestions, node_ids = _parse_optimize_result(content)
    if analysis is None:
        return {
            "analysis": OPTIMIZE_FALLBACK_ANALYSIS,
            "suggestions": [],
            "node_ids": [],
            "runs_analyzed": len(runs),
        }
    return {
        "analysis": analysis,
        "suggestions": suggestions,
        "node_ids": node_ids,
        "runs_analyzed": len(runs),
    }


def _resolve_flow_dsl(db: Session, flow: FlowModel, version: str | None) -> dict:
    """调优建议的 DSL 摘要来源：指定版本 → 当前发布版本 → 当前草稿（防御性兜底）。

    优先用「分析对象」的版本快照；未指定或该版本不存在时回退当前发布版本；
    流程从未发布（无 FlowVersion）时用草稿 DSL 兜底，保证摘要总可给。
    """
    candidates: list[str | None] = [version] if version else []
    if flow.current_version:
        candidates.append(flow.current_version)
    for v in candidates:
        if not v:
            continue
        row = (
            db.query(FlowVersion)
            .filter(FlowVersion.flow_id == flow.id, FlowVersion.version == v)
            .first()
        )
        if row is not None:
            return row.dsl or {}
    return flow.dsl or {}


def _run_optimize_summary(r: FlowRun) -> dict:
    """单次运行给 LLM 的摘要：状态/耗时/行数/错误（截断）/节点级耗时。"""
    return {
        "run_id": r.id,
        "source": r.source,
        "status": r.status,
        "duration_ms": r.duration_ms,
        "row_count": r.row_count,
        "error": (r.error or "")[:300],
        "node_durations": r.node_durations or {},
    }


def _parse_optimize_result(raw: str) -> tuple[str | None, list[dict], list[str]]:
    """解析 AI 的调优建议 JSON；非法/结构不符返回 (None, [], [])，调用方回退友好文案。

    兼容两种 suggestions 形状：字符串数组（旧式）与 [{text, node_id?}] 对象数组；
    node_ids 为建议中引用到的节点 id 去重列表（保序）。
    """
    try:
        data = json.loads(_strip_code_fence(raw))
    except json.JSONDecodeError:
        return None, [], []
    if not isinstance(data, dict):
        return None, [], []
    analysis = data.get("analysis")
    if not isinstance(analysis, str) or not analysis.strip():
        return None, [], []
    suggestions: list[dict] = []
    node_ids: list[str] = []
    raw_suggestions = data.get("suggestions")
    if isinstance(raw_suggestions, list):
        for s in raw_suggestions:
            if isinstance(s, str) and s.strip():
                suggestions.append({"text": s.strip(), "node_id": None})
            elif isinstance(s, dict):
                text = s.get("text")
                if isinstance(text, str) and text.strip():
                    nid = s.get("node_id")
                    node_id = nid if isinstance(nid, str) and nid.strip() else None
                    suggestions.append({"text": text.strip(), "node_id": node_id})
                    if node_id and node_id not in node_ids:
                        node_ids.append(node_id)
    return analysis.strip(), suggestions, node_ids


# ---------- 内部实现 ----------

def _generate_valid_dsl(prompt: str, flow_name: str | None) -> tuple[dict | None, list[str], list[str]]:
    """最多 2 次调用（首次 + 校验失败回退 1 次）。返回 (dsl, errors, warnings)。"""
    last_errors: list[str] = []
    for attempt in range(AI_MAX_RETRIES + 1):
        user_msg = f"流程名称：{flow_name}\n\n{prompt}" if flow_name else prompt
        if last_errors:
            user_msg += (
                "\n\n【上一次输出的 DSL 未通过校验，错误如下】\n"
                + "\n".join(f"- {e}" for e in last_errors)
                + "\n请修正后重新输出完整的 DSL JSON。"
            )
        content = _call_chat(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ]
        )
        dsl, errors, warnings = _validate_generated_dsl(content)
        if dsl is not None:
            return dsl, [], warnings
        last_errors = errors
    return None, last_errors, []


def _call_chat(messages: list[dict]) -> str:
    """调 OpenAI 兼容 /chat/completions，返回 assistant 文本内容。"""
    url = f"{settings.ai_base_url.rstrip('/')}/chat/completions"
    payload: dict[str, Any] = {
        "model": settings.ai_model,
        "messages": messages,
        "temperature": 0.2,
    }
    try:
        with Client(timeout=AI_TIMEOUT) as client:
            resp = client.post(
                url,
                headers={"Authorization": f"Bearer {settings.ai_api_key}", "Content-Type": "application/json"},
                json=payload,
            )
        if resp.status_code >= 400:
            raise HTTPException(status_code=502, detail=f"AI 服务返回错误 {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        return data["choices"][0]["message"]["content"]
    except RequestError as exc:
        raise HTTPException(status_code=502, detail=f"AI 服务调用失败: {exc}") from exc
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"AI 服务响应格式异常: {exc}") from exc


def _strip_code_fence(text: str) -> str:
    """去掉 ```json ... ``` 围栏（部分模型习惯性输出 markdown）。"""
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if m:
        return m.group(1).strip()
    # 无围栏：截取首个 { 到最后一个 } 之间的内容
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        return text[start : end + 1]
    return text


def _validate_generated_dsl(raw: str) -> tuple[dict | None, list[str], list[str]]:
    """校验 AI 返回的 DSL：JSON 解析 → 节点/连线模型 → 拓扑/引用 → SQL 只读。

    返回 (dsl, errors, warnings)；errors 非空即非法，逐条可读。
    """
    errors: list[str] = []
    warnings: list[str] = []

    try:
        dsl = json.loads(_strip_code_fence(raw))
    except json.JSONDecodeError as exc:
        return None, [f"AI 返回的不是有效 JSON（{exc}）"], []

    if not isinstance(dsl, dict):
        return None, ["AI 返回的 JSON 顶层必须是对象 { nodes, edges }"], []
    if not isinstance(dsl.get("nodes"), list):
        return None, ["DSL 缺少 nodes 数组"], []
    if not isinstance(dsl.get("edges"), list):
        return None, ["DSL 缺少 edges 数组"], []

    # 1) 节点 / 连线模型逐条校验（收集全部错误，不中断）
    nodes: list[Node] = []
    try:
        nodes = [Node(**n) for n in dsl["nodes"]]
    except ValidationError as exc:
        for e in exc.errors():
            loc = ".".join(str(x) for x in e["loc"])
            errors.append(f"节点 {loc}: {e['msg']}")
    edges: list[Edge] = []
    try:
        edges = [Edge(**e) for e in dsl["edges"]]
    except ValidationError as exc:
        for e in exc.errors():
            loc = ".".join(str(x) for x in e["loc"])
            errors.append(f"连线 {loc}: {e['msg']}")
    if errors:
        return None, errors, []

    # 2) 拓扑 / 引用 / 环
    flow = Flow(name="AI 生成", nodes=nodes, edges=edges)
    try:
        validate(flow)
    except DslValidationError as exc:
        errors.append(str(exc))

    # 3) SQL 只读校验（每个 sql_source 都查）
    for n in nodes:
        if n.type == "sql_source":
            sql = n.config.get("sql", "")
            try:
                validate_readonly_sql(sql)
            except SqlGuardError as exc:
                errors.append(f"节点「{n.label or n.id}」SQL 非法: {exc}")
            if n.config.get("datasource_id") is None:
                warnings.append(f"节点「{n.label or n.id}」的数据源未配置，上画布后请在属性面板选择数据源")

    if errors:
        return None, errors, []

    # 4) 结构提示（不阻塞）
    if not any(n.type == "output" for n in nodes):
        warnings.append("流程没有「输出」节点，试运行将没有最终输出（可拖入「输出」节点）")
    if not any(n.type == "start" for n in nodes):
        warnings.append("流程没有「开始」节点，无法声明请求参数（如无需参数可忽略）")

    return dsl, [], warnings


def _dsl_summary(flow_dsl: dict) -> dict:
    """把 DSL 压缩成给 LLM 的摘要：节点（id/type/label + 关键配置）+ 连线。

    只挑诊断最相关的配置字段（SQL/运算/条件/请求地址/连接键），避免整份
    DSL 超 token；对缺字段/非对象节点防御性跳过。
    """
    nodes: list[dict] = []
    for n in flow_dsl.get("nodes") or []:
        if not isinstance(n, dict):
            continue
        cfg = n.get("config") or {}
        key: dict[str, Any] = {}
        if n.get("type") == "sql_source":
            key["sql"] = cfg.get("sql")
        elif n.get("type") == "transform":
            key["operation"] = cfg.get("operation")
        elif n.get("type") == "branch":
            key["condition"] = cfg.get("condition")
        elif n.get("type") == "http_source":
            key["method"] = cfg.get("method")
            key["url"] = cfg.get("url")
        elif n.get("type") == "join":
            key["join_type"] = cfg.get("join_type")
            key["left_key"] = cfg.get("left_key")
            key["right_key"] = cfg.get("right_key")
        nodes.append(
            {
                "id": n.get("id"),
                "type": n.get("type"),
                "label": n.get("label") or n.get("id"),
                **key,
            }
        )
    edges = [
        {"source": e.get("source"), "target": e.get("target")}
        for e in (flow_dsl.get("edges") or [])
        if isinstance(e, dict)
    ]
    return {"nodes": nodes, "edges": edges}


def _parse_explain_result(raw: str) -> tuple[str | None, list[str]]:
    """解析 AI 的错误分析 JSON；非法 / 结构不符返回 (None, [])，调用方回退友好文案。"""
    try:
        data = json.loads(_strip_code_fence(raw))
    except json.JSONDecodeError:
        return None, []
    if not isinstance(data, dict):
        return None, []
    analysis = data.get("analysis")
    suggestions = data.get("suggestions")
    if not isinstance(analysis, str) or not analysis.strip():
        return None, []
    if not isinstance(suggestions, list):
        suggestions = []
    clean = [s for s in suggestions if isinstance(s, str) and s.strip()]
    return analysis.strip(), clean
