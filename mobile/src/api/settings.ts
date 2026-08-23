/**
 * DataSail 移动端 — 设置域 API（B2）
 *
 * 路由核对来源（防瞎编，轨道文本 §4.2）：
 *   - getMeta               GET  /api/meta                backend/app/routers/meta.py:78-82
 *     → {name, version, environment}；公开端点无需登录，但 B2 仅在已登录的
 *       设置页消费，走默认带 auth 的请求即可
 *   - getNotifyPreferences  GET  /api/me/notify-preferences
 *     backend/app/routers/me.py:138-146 → {quiet_start_min, quiet_end_min}
 */

import {request} from './client';

/** GET /api/meta 响应。来源: backend/app/routers/meta.py:79-82 */
export interface MetaInfo {
  name: string;
  version: string;
  environment: string;
}

/** GET /api/me/notify-preferences 响应。来源: backend/app/routers/me.py:141-144 */
export interface NotifyPreferences {
  /** 一天内分钟数；null = 关闭 */
  quiet_start_min: number | null;
  quiet_end_min: number | null;
}

/** 应用元信息（关于区：后端版本对照）。来源: meta.py:78-82 */
export function getMeta(): Promise<MetaInfo> {
  return request<MetaInfo>('/api/meta');
}

/**
 * 当前用户通知免打扰时段（只读展示，B2 不提供修改）。
 * 来源: me.py:138-146。
 */
export function getNotifyPreferences(): Promise<NotifyPreferences> {
  return request<NotifyPreferences>('/api/me/notify-preferences');
}
