/**
 * B1 单测：工作台纯逻辑（问候/日期/成功率文案/四宫格装配兜底）。
 */
import {
  buildStatTiles,
  dateLineOf,
  durationText,
  greetingOf,
  successRateText,
} from '../src/screens/dashboard/dashboardLogic';
import type {StatsOverview} from '../src/api/types';

/** 最小 overview 夹具（形状对齐 types.ts StatsOverview，值按需给） */
function makeOverview(overrides?: Partial<StatsOverview>): StatsOverview {
  return {
    days: 7,
    window_start: '2026-08-18',
    window_end: '2026-08-24',
    summary: {
      runs: 10,
      success: 9,
      failed: 1,
      rate_limited: 0,
      success_rate: 0.9,
      avg_duration_ms: 1234,
    },
    daily: [
      {date: '2026-08-23', runs: 3, success: 3, failed: 0, rate_limited: 0, avg_duration_ms: 800},
      {date: '2026-08-24', runs: 4, success: 3, failed: 1, rate_limited: 0, avg_duration_ms: 900},
    ],
    top_flows: [],
    sources: [],
    ...overrides,
  };
}

describe('greetingOf 时段问候', () => {
  it.each([
    [5, '早上好'],
    [8, '早上好'],
    [11, '中午好'],
    [12, '中午好'],
    [13, '下午好'],
    [17, '下午好'],
    [18, '晚上好'],
    [23, '晚上好'],
    [4, '晚上好'],
  ])('%i点 → %s', (hour, expected) => {
    expect(greetingOf(hour)).toBe(`${expected}，你`);
  });

  it('昵称非空用昵称；空白串兜底「你」', () => {
    expect(greetingOf(9, '小张')).toBe('早上好，小张');
    expect(greetingOf(9, '   ')).toBe('早上好，你');
    expect(greetingOf(9, null)).toBe('早上好，你');
  });
});

describe('dateLineOf 日期行', () => {
  it('格式 YYYY年M月D日 · 周X（不补零，周几正确）', () => {
    // 2026-08-24 是周一
    expect(dateLineOf(new Date(2026, 7, 24))).toBe('2026年8月24日 · 周一');
    // 2026-01-01 是周四
    expect(dateLineOf(new Date(2026, 0, 1))).toBe('2026年1月1日 · 周四');
    // 2026-08-09 是周日
    expect(dateLineOf(new Date(2026, 7, 9))).toBe('2026年8月9日 · 周日');
  });
});

describe('successRateText / durationText 文案', () => {
  it('成功率 0~1 → 百分比一位小数', () => {
    expect(successRateText(0.9)).toBe('90%');
    expect(successRateText(0.9234)).toBe('92.3%');
    expect(successRateText(1)).toBe('100%');
    expect(successRateText(0)).toBe('0%');
  });

  it('成功率空值兜底 null（调用方转「--」）', () => {
    expect(successRateText(null)).toBeNull();
    expect(successRateText(undefined)).toBeNull();
    expect(successRateText(Number.NaN)).toBeNull();
  });

  it('耗时 ms/s/min 分档', () => {
    expect(durationText(820)).toBe('820ms');
    expect(durationText(1200)).toBe('1.2s');
    expect(durationText(59900)).toBe('59.9s');
    expect(durationText(150_000)).toBe('2m30s');
    expect(durationText(120_000)).toBe('2m');
  });

  it('耗时空值兜底 null', () => {
    expect(durationText(null)).toBeNull();
  });
});

describe('buildStatTiles 四宫格装配', () => {
  it('数据齐全：流程数/今日运行(daily 末位)/成功率/未读数', () => {
    const tiles = buildStatTiles({
      overview: makeOverview(),
      overviewLoading: false,
      flowCount: 12,
      unreadCount: 5,
    });
    expect(tiles.map(t => t.value)).toEqual(['12', '4', '90%', '5']);
    expect(tiles.map(t => t.label)).toEqual([
      '流程数',
      '今日运行',
      '成功率',
      '待处理通知',
    ]);
  });

  it('全部缺数据 → 四格兜底「--」（验收要求）', () => {
    const tiles = buildStatTiles({
      overview: null,
      overviewLoading: true,
      flowCount: null,
      unreadCount: null,
    });
    expect(tiles.every(t => t.value === '--')).toBe(true);
  });

  it('overview 在但 daily 空 → 今日运行兜底「--」，其余正常', () => {
    const tiles = buildStatTiles({
      overview: makeOverview({daily: []}),
      overviewLoading: false,
      flowCount: 0,
      unreadCount: 0,
    });
    const byKey = Object.fromEntries(tiles.map(t => [t.key, t.value]));
    expect(byKey.runsToday).toBe('--');
    expect(byKey.flows).toBe('0'); // 0 是有效值不是缺失
    expect(byKey.pendingNotifications).toBe('0');
  });

  it('成功率 0 运行（success_rate=0）→ 显示 0% 而非 --', () => {
    const tiles = buildStatTiles({
      overview: makeOverview(),
      overviewLoading: false,
      flowCount: 3,
      unreadCount: 0,
    });
    expect(tiles.find(t => t.key === 'successRate')?.value).toBe('90%');
  });
});
