/**
 * DataSail 移动端 — 监控/通知域 API（B1）
 *
 * 端点对照（防瞎编，轨道文本 §4.2；行号为当前源码真实位置）：
 *   GET /api/runs               来源: backend/app/routers/runs.py:193-318 list_runs()
 *                               （响应形状 {"items", "total"} 见 runs.py:315/318，
 *                                行序列化 _row 见 runs.py:99-114）
 *   GET /api/runs/<id>          来源: backend/app/routers/runs.py:321-344 get_run()
 *                               （详情在 _row 基础上加 params/node_outputs 等，runs.py:325-343）
 *   GET /api/notifications      来源: backend/app/routers/notifications.py:77-118 list_notifications()
 *                               （游标分页 has_more 取 limit+1 判截断，notifications.py:116-118）
 *   GET /api/notifications/unread-count
 *                               来源: backend/app/routers/notifications.py:121-135 unread_count()
 */

import {request} from './client';
import type {
  NotificationListResponse,
  RunListResponse,
  RunRow,
} from './types';

/** 运行列表单页条数（后端上限 500，runs.py:228 limit le=500） */
const RUN_PAGE_SIZE = 20;

/** 运行状态筛选白名单。runs.py:203 文档列 ok/error/rate_limited；
 *  实现为普通等值过滤（runs.py:254-255），running 行真实存在（L2 取消机制），
 *  监控屏「运行中」chip 据此传 status=running。 */
export type RunStatusFilter = 'all' | 'ok' | 'error' | 'rate_limited' | 'running';

/**
 * 运行列表（时间倒序，runs.py:144-155 默认 id desc = 时间倒序）。
 *
 * @param status  状态筛选；'all' 不传参（后端 None = 不过滤，runs.py:254-255）
 * @param offset  分页偏移（runs.py:229 offset ge=0）
 * 来源: backend/app/routers/runs.py:193-318 list_runs()
 */
export function listRuns(opts?: {
  status?: RunStatusFilter;
  limit?: number;
  offset?: number;
}): Promise<RunListResponse> {
  const status = opts?.status ?? 'all';
  const limit = opts?.limit ?? RUN_PAGE_SIZE;
  const offset = opts?.offset ?? 0;
  let path = `/api/runs?limit=${limit}&offset=${offset}`;
  if (status !== 'all') {
    // runs.py:254-255：status 非空才 filter（ok / error / rate_limited）
    path += `&status=${encodeURIComponent(status)}`;
  }
  return request<RunListResponse>(path);
}

/**
 * 单次运行详情（入参摘要 / 节点输出等扩展字段）。
 * 来源: backend/app/routers/runs.py:321-344 get_run() ——
 * 详情字段：params(runs.py:331)、node_outputs(runs.py:325)、error(基座 _row)。
 * 手机端「点行展开内联详情」优先用列表行自带的 error/params_keys 渲染，
 * 仅在需要完整入参时才拉本端点（首版内联展开不额外请求，保留函数备用）。
 */
export function getRun(runId: number): Promise<RunRow & {
  /** 完整入参快照。来源: runs.py:331 row["params"] = r.params */
  params: Record<string, unknown> | null;
}> {
  return request(`/api/runs/${runId}`);
}

/**
 * 未读通知数（Tab 角标红点用）。
 * 来源: backend/app/routers/notifications.py:121-135 unread_count()
 * （响应 {"count": <int>}，notifications.py:135）。
 */
export function getUnreadCount(): Promise<{count: number}> {
  return request<{count: number}>('/api/notifications/unread-count');
}

/**
 * 通知列表（新→旧，只读展示场景取最新一页即可）。
 * 来源: backend/app/routers/notifications.py:77-118 list_notifications()
 * （unread_only=1 只返回未读，notifications.py:80/101-102）。
 */
export function listNotifications(opts?: {
  limit?: number;
  unreadOnly?: boolean;
}): Promise<NotificationListResponse> {
  const limit = opts?.limit ?? 20;
  const unread = opts?.unreadOnly ? 1 : 0;
  return request<NotificationListResponse>(
    `/api/notifications?limit=${limit}&unread_only=${unread}`,
  );
}
