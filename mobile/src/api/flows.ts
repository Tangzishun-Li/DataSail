/**
 * DataSail 移动端 — 流程域 API（C1）
 *
 * 路由核对来源（backend/app/routers/flows.py prefix="/api/flows" flows.py:76；
 * backend/app/routers/runs.py prefix="/api/runs" runs.py:51）：
 *   - listFlows      GET  /api/flows                    flows.py:194
 *   - getFlow        GET  /api/flows/{id}               flows.py:365
 *   - getFlowDsl     GET  /api/flows/{id}/dsl           flows.py:370（返回裸 DSL JSON）
 *   - listFlowRuns   GET  /api/runs?flow_id=            runs.py:193（{"items","total"}）
 *   - triggerFlowRun POST /api/flows/{id}/debug-run     flows.py:1038
 *
 * 触发语义（防瞎编备注）：后端没有异步 run 端点——debug-run 是**同步执行**，
 * 响应体自带 error 字段（K2：执行失败不抛 400，flows.py:1174-1176）；
 * 同流程并发互斥返回 409「该流程正在运行中」（flows.py:1049-1055）。
 */

import {request} from './client';
import type {
  DebugRunResponse,
  FlowDSL,
  FlowSummary,
  RunListResponse,
} from './types';

/** 运行列表单页大小（runs.py:228 limit 上限 500；移动端取小页）。 */
export const RUN_PAGE_SIZE = 20;

/**
 * 流程列表。来源: flows.py:194 list_flows()
 * 移动端固定 archived=false & trash=false（正常列表；归档/回收站仅 Web 端管理）。
 */
export function listFlows(): Promise<FlowSummary[]> {
  return request<FlowSummary[]>('/api/flows?archived=false&trash=false');
}

/** 单个流程元信息。来源: flows.py:365 get_flow()。 */
export function getFlow(flowId: number): Promise<FlowSummary> {
  return request<FlowSummary>(`/api/flows/${flowId}`);
}

/** 流程画布 DSL。来源: flows.py:370 get_flow_dsl() —— 直接返回 DSL JSON 本体。 */
export function getFlowDsl(flowId: number): Promise<FlowDSL> {
  return request<FlowDSL>(`/api/flows/${flowId}/dsl`);
}

/**
 * 某流程的运行记录（时间倒序分页）。来源: runs.py:193 list_runs()
 * sort 缺省即 id desc（runs.py:151）；status/source 不传 = 全部。
 */
export function listFlowRuns(
  flowId: number,
  offset = 0,
): Promise<RunListResponse> {
  const params = new URLSearchParams({
    flow_id: String(flowId),
    limit: String(RUN_PAGE_SIZE),
    offset: String(offset),
  });
  return request<RunListResponse>(`/api/runs?${params.toString()}`);
}

/**
 * 手动触发运行（同步试运行）。来源: flows.py:1038 debug_run()
 * 成功时检查 body.error：非空 = 业务执行失败（HTTP 仍 200）；
 * 409 并发互斥由 client 归一为 ApiError('client', 409)，文案取后端 detail。
 */
export function triggerFlowRun(
  flowId: number,
): Promise<DebugRunResponse> {
  return request<DebugRunResponse>(`/api/flows/${flowId}/debug-run`, {
    method: 'POST',
    // debug_run 必须有 body（DebugRunRequest.params 默认 {}）——空对象即可
    body: JSON.stringify({params: {}}),
  });
}
