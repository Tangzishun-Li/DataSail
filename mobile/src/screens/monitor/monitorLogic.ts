/**
 * DataSail 移动端 — 监控屏纯逻辑（B1）
 *
 * 与视图解耦便于单测（同 A3 loginLogic 模式）：
 * 筛选 chips 模型、运行状态 → 徽标色调映射（验收：徽标颜色映射单测）、
 * 运行行副标题/耗时文案、分页游标推进。
 * 色调只产 'success'|'warning'|'danger'|'neutral' 语义值，色值由
 * components/StatusBadge 的 TONE_COLORS 承担（theme token，架构 §5.2）。
 */

import type {RunRow} from '../../api/types';

export type BadgeToneName = 'success' | 'warning' | 'danger' | 'neutral';

/** 状态筛选 chips（路线图 B1 需求 3：全部/成功/失败/运行中）。 */
export interface StatusChip {
  key: 'all' | 'ok' | 'error' | 'running';
  label: string;
}

export const STATUS_CHIPS: StatusChip[] = [
  {key: 'all', label: '全部'},
  {key: 'ok', label: '成功'},
  {key: 'error', label: '失败'},
  {key: 'running', label: '运行中'},
];

/**
 * 运行状态中文标签（后端枚举 runs.py cancel/stats 口径：
 * ok / error / rate_limited / running / cancelled）。
 */
export function runStatusLabel(status: string): string {
  switch (status) {
    case 'ok':
      return '成功';
    case 'error':
      return '失败';
    case 'rate_limited':
      return '限流';
    case 'running':
      return '运行中';
    case 'cancelled':
    case 'canceled':
      return '已取消';
    default:
      return status || '未知';
  }
}

/**
 * 运行状态 → 徽标色调（theme token 语义；验收要求单测覆盖）。
 * 口径对齐 stats.py:100-111 三桶 + running/cancelled 特例：
 *   ok→success 绿 / error→danger 红 / running→warning 黄 /
 *   rate_limited→warning 黄 / cancelled→neutral 灰 / 其余 neutral。
 */
export function runStatusTone(status: string): BadgeToneName {
  switch (status) {
    case 'ok':
      return 'success';
    case 'error':
      return 'danger';
    case 'running':
      return 'warning';
    case 'rate_limited':
      return 'warning';
    case 'cancelled':
    case 'canceled':
      return 'neutral';
    default:
      return 'neutral';
  }
}

/** 运行来源中文标签（stats.py:28 SOURCE_ORDER 六来源）。 */
export function sourceLabel(source: string | null): string {
  switch (source) {
    case 'open':
      return '开放端口';
    case 'debug':
      return '试运行';
    case 'schedule':
      return '定时';
    case 'webhook':
      return 'Webhook';
    case 'rerun':
      return '重跑';
    case 'share':
      return '分享';
    default:
      return source || '未知来源';
  }
}

/** 耗时展示：<1s「820ms」/<1min「12.3s」/≥1min「2m05s」；空 → 「—」。 */
export function durationLabel(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) {
    return '—';
  }
  if (ms < 1000) {
    return `${Math.round(ms)}ms`;
  }
  if (ms < 60_000) {
    return `${(Math.round(ms / 100) / 10).toFixed(1)}s`;
  }
  const m = Math.floor(ms / 60_000);
  const s = Math.floor((ms % 60_000) / 1000);
  return `${m}m${String(s).padStart(2, '0')}s`;
}

/** 运行行主标题：流程名兜底 `#<flow_id>`（同 stats.py:125 口径）。 */
export function runTitleOf(row: RunRow): string {
  const name = (row.flow_name ?? '').trim();
  if (name) {
    return name;
  }
  return row.flow_id !== null ? `#${row.flow_id}` : '未关联流程';
}

/**
 * 点行展开的内联详情行（键值对；路线图 B1 需求 3：入参摘要/错误信息）。
 * 只用列表行自带字段渲染，不额外请求。
 */
export function expandedDetailOf(row: RunRow): Array<{label: string; value: string}> {
  const rows: Array<{label: string; value: string}> = [];
  rows.push({label: '触发方式', value: sourceLabel(row.source)});
  if (row.flow_id !== null) {
    rows.push({label: '流程 ID', value: String(row.flow_id)});
  }
  const keys = row.params_keys ?? [];
  rows.push({
    label: '入参摘要',
    value: keys.length > 0 ? keys.join('、') : '无入参',
  });
  rows.push({label: '输出行数', value: row.row_count === null ? '—' : String(row.row_count)});
  if (row.error && row.error.trim()) {
    // 失败原因可能很长（后端详情页截 120 字符，stats.py:234 同口径），手机端同样截断防爆版
    const err = row.error.trim();
    rows.push({label: '错误信息', value: err.length > 120 ? `${err.slice(0, 120)}…` : err});
  }
  return rows;
}

export interface PageState<T> {
  items: T[];
  /** 后端 total（runs.py:316 query.count()），用于判断还有没有下一页 */
  total: number;
}

/**
 * 分页追加：把新一页并入已有列表（按 id 去重，防下拉刷新与加载更多竞态重复行）。
 * hasMore 判定：去重后总量 < 后端 total 且本页非空
 * （total 为过滤后总数 runs.py:316；空页兜底防 onEndReached 死循环；
 *  注意 offset 由调用方按「原始页大小」累进而非去重后长度，
 *  否则整页重复行时窗口永不前进会造成活锁）。
 */
export function mergePage<T extends {id: number}>(
  current: T[],
  page: PageState<T>,
): {items: T[]; hasMore: boolean} {
  const seen = new Set(current.map(r => r.id));
  const appended = current.concat(page.items.filter(r => !seen.has(r.id)));
  return {
    items: appended,
    hasMore: appended.length < page.total && page.items.length > 0,
  };
}
