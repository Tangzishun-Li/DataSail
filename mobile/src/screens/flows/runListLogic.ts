/**
 * DataSail 移动端 — 运行记录列表纯逻辑（C1，screens/flows 私有）
 *
 * 分页追加/去重/翻页判断与触发结果横幅全部纯函数化，单测直打；
 * 来源口径：runs.py:193 list_runs 的 {"items","total"} 分页响应。
 */

import type {DebugRunResponse, RunListResponse, RunRecord} from '../../api/types';
import {RUN_PAGE_SIZE} from '../../api/flows';
import {formatDuration} from './flowMeta';

/** 是否还有下一页：已加载数 < 服务端 total。 */
export function hasMoreRuns(total: number, loadedCount: number): boolean {
  return loadedCount < total;
}

/**
 * 追加一页到已有列表（首页传 current=null）。
 * 按 id 去重（下拉刷新与加载更多竞态时不产生重复行）；
 * hasMore 以去重后的行数对比服务端 total。
 */
export function appendRunPage(
  current: RunRecord[] | null,
  page: RunListResponse,
  offset: number,
): {items: RunRecord[]; total: number; hasMore: boolean} {
  const base = offset === 0 || current === null ? [] : current;
  const seen = new Set(base.map(r => r.id));
  const merged = [...base];
  for (const r of page.items ?? []) {
    if (!seen.has(r.id)) {
      seen.add(r.id);
      merged.push(r);
    }
  }
  return {
    items: merged,
    total: page.total,
    hasMore: hasMoreRuns(page.total, merged.length),
  };
}

/** 触发结果横幅。 */
export interface TriggerBanner {
  tone: 'success' | 'danger';
  text: string;
}

/**
 * 同步执行返回体 → 横幅。
 * K2 口径（flows.py:1174-1176）：HTTP 200 但 body.error 非空 = 业务执行失败。
 */
export function bannerForTrigger(res: DebugRunResponse): TriggerBanner {
  if (res.error) {
    return {tone: 'danger', text: `运行失败：${res.error}`};
  }
  return {
    tone: 'success',
    text: `运行成功 · 耗时 ${formatDuration(res.duration_ms)} · 记录 #${res.run_id}`,
  };
}

/** 抛出的异常（409 并发互斥/网络错等）→ 红色横幅。 */
export function bannerForError(e: unknown): TriggerBanner {
  const msg = e instanceof Error ? e.message : String(e);
  return {tone: 'danger', text: `触发失败：${msg}`};
}
