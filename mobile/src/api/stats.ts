/**
 * DataSail 移动端 — 统计域 API（B1）
 *
 * 端点对照（防瞎编，轨道文本 §4.2）：
 *   GET /api/stats/overview   来源: backend/app/routers/stats.py:41-184 stats_overview()
 *                             （days 白名单 {1,7,14,30,90} 见 stats.py:31 ALLOWED_DAYS，
 *                              越界 422；响应形状 stats.py:160-184）
 *
 * 流程数端点说明（工作台「流程数」宫格）：
 *   GET /api/stats/* 无流程总数口径；后端事实契约是
 *   GET /api/flows → FlowOut[]（backend/app/routers/flows.py:194-246 list_flows()，
 *   schema backend/app/schemas/__init__.py:634-664）。取数组长度即流程总数；
 *   归属隔离与统计一致（flows.py:235-236 非 admin 只看自己）。
 */

import {request} from './client';
import type {StatsOverview} from './types';

/** 统计窗口默认近 7 天（stats.py:43 days default=7）。 */
export const STATS_WINDOW_DAYS = 7;

/**
 * 监控总览：summary + 按天序列 + Top 流程 + 来源分布。
 * 来源: backend/app/routers/stats.py:41-184 stats_overview()。
 *
 * @param days 统计窗口，仅支持 1/7/14/30/90（stats.py:31 ALLOWED_DAYS，
 *             白名单外后端 422，stats.py:52-56）
 */
export function getStatsOverview(days: number = STATS_WINDOW_DAYS): Promise<StatsOverview> {
  return request<StatsOverview>(`/api/stats/overview?days=${days}`);
}

/** 工作台「流程数」宫格消费的最小字段集。 */
export interface FlowCountItem {
  id: number;
  name: string;
  /** H6 软删除：非空 = 回收站行，不计入在册流程数（schemas/__init__.py:646） */
  deleted_at: string | null;
}

/**
 * 全量流程列表（工作台只取长度做「流程数」；C1 卡落地后 flows.ts 为权威域模块，
 * 本函数届时由 INTEG 决定去留——先在本卡内自足，不改他人文件）。
 * 来源: backend/app/routers/flows.py:194-246 list_flows()
 * （GET /api/flows，response_model=list[FlowOut]，flows.py:194）。
 */
export function listFlowsForCount(): Promise<FlowCountItem[]> {
  return request<FlowCountItem[]>('/api/flows');
}
