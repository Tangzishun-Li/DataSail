/**
 * DataSail 移动端 — 工作台纯逻辑（B1）
 *
 * 与视图解耦便于单测（同 A3 loginLogic 模式）：
 * 问候语/日期行、四宫格统计卡装配（空数据兜底「--」，验收要求）。
 * 数值全部来自 src/api/stats.ts 核对过的端点字段，此处不做二次编造。
 */

import type {StatsOverview} from '../../api/types';

/** 四宫格单格数据模型 */
export interface StatTile {
  key: 'flows' | 'runsToday' | 'successRate' | 'pendingNotifications';
  label: string;
  /** 展示值；数据缺失兜底「--」 */
  value: string;
  /** 可选单位（成功率带 %，由装配层决定展示形态） */
  unit?: string;
}

/**
 * 时段问候：5-11 早 / 11-13 午 / 13-18 下午 / 其余晚上。
 * 昵称缺省用「你」（登录后 me() 有 nickname 则传昵称）。
 */
export function greetingOf(hour: number, nickname?: string | null): string {
  let greet: string;
  if (hour >= 5 && hour < 11) {
    greet = '早上好';
  } else if (hour >= 11 && hour < 13) {
    greet = '中午好';
  } else if (hour >= 13 && hour < 18) {
    greet = '下午好';
  } else {
    greet = '晚上好';
  }
  const name = nickname && nickname.trim() ? nickname.trim() : '你';
  return `${greet}，${name}`;
}

const WEEKDAYS_CN = ['日', '一', '二', '三', '四', '五', '六'];

/** 顶部日期行：YYYY年M月D日 · 周X */
export function dateLineOf(now: Date): string {
  return (
    `${now.getFullYear()}年${now.getMonth() + 1}月${now.getDate()}日 · ` +
    `周${WEEKDAYS_CN[now.getDay()]}`
  );
}

/** 成功率展示文案：0~1 → 「92.3%」；无运行（null/undefined）→ null 由调用方兜底。 */
export function successRateText(rate: number | null | undefined): string | null {
  if (rate === null || rate === undefined || Number.isNaN(rate)) {
    return null;
  }
  const pct = Math.round(rate * 1000) / 10;
  return `${pct}%`;
}

/** 耗时格式化：ms → 「820ms」/「1.2s」/「2m30s」；空值 → null。 */
export function durationText(ms: number | null | undefined): string | null {
  if (ms === null || ms === undefined || Number.isNaN(ms)) {
    return null;
  }
  if (ms < 1000) {
    return `${Math.round(ms)}ms`;
  }
  if (ms < 60_000) {
    return `${(Math.round(ms / 100) / 10).toFixed(1)}s`;
  }
  const m = Math.floor(ms / 60_000);
  const s = Math.round((ms % 60_000) / 1000);
  return s > 0 ? `${m}m${s}s` : `${m}m`;
}

export interface BuildTilesInput {
  overview: StatsOverview | null;
  overviewLoading: boolean;
  flowCount: number | null;
  unreadCount: number | null;
}

/**
 * 装配四宫格（路线图 B1 需求 2：流程数/今日运行/成功率/待处理通知）。
 *
 * 兜底规则（验收：四宫格空数据态有兜底「--」显示）：
 * - 流程数：listFlowsForCount 未返回前为 null → 「--」；
 * - 今日运行：overview.summary.daily 最后一天（今天，上海自然日，stats.py:127-141
 *   补零连续且窗口含今天）取 runs；overview 整体缺失 → 「--」；
 * - 成功率：summary.success_rate（stats.py:169）；overview 缺失 → 「--」；
 * - 待处理通知：未读数端点未返回前 → 「--」。
 */
export function buildStatTiles(input: BuildTilesInput): StatTile[] {
  const todayRuns =
    input.overview && input.overview.daily.length > 0
      ? input.overview.daily[input.overview.daily.length - 1].runs
      : null;
  const rateText = input.overview
    ? successRateText(input.overview.summary.success_rate)
    : null;

  return [
    {
      key: 'flows',
      label: '流程数',
      value: input.flowCount === null ? '--' : String(input.flowCount),
    },
    {
      key: 'runsToday',
      label: '今日运行',
      value: todayRuns === null ? '--' : String(todayRuns),
    },
    {
      key: 'successRate',
      label: '成功率',
      value: rateText ?? '--',
      unit: rateText ? '%' : undefined,
    },
    {
      key: 'pendingNotifications',
      label: '待处理通知',
      value: input.unreadCount === null ? '--' : String(input.unreadCount),
    },
  ];
}
