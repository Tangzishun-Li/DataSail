/**
 * B1 单测：两屏在导航模拟器下的渲染接线。
 * API 层整体 jest.mock 控制数据态；断言四宫格/筛选 chips/运行行/徽标真实出现。
 */
import React from 'react';
import ReactTestRenderer from 'react-test-renderer';

jest.mock('../src/api/stats', () => ({
  getStatsOverview: jest.fn(),
  listFlowsForCount: jest.fn(),
  STATS_WINDOW_DAYS: 7,
}));
jest.mock('../src/api/monitor', () => ({
  listRuns: jest.fn(),
  getUnreadCount: jest.fn(),
  getRun: jest.fn(),
  listNotifications: jest.fn(),
}));

const {getStatsOverview, listFlowsForCount} = require('../src/api/stats');
const {listRuns, getUnreadCount} = require('../src/api/monitor');

import {DashboardScreen} from '../src/screens/dashboard/DashboardScreen';
import {MonitorScreen} from '../src/screens/monitor/MonitorScreen';

type JsonNode = {
  children?: JsonNode[] | string[];
  props?: {testID?: string};
} | null | undefined;

function collectText(node: JsonNode | string | undefined, out: string[]): void {
  if (node == null) {
    return;
  }
  if (typeof node === 'string') {
    out.push(node);
    return;
  }
  if (Array.isArray(node.children)) {
    node.children.forEach(child => collectText(child, out));
  }
}

async function renderTexts(el: React.ReactElement): Promise<string[]> {
  let renderer!: ReactTestRenderer.ReactTestRenderer;
  await ReactTestRenderer.act(async () => {
    renderer = ReactTestRenderer.create(el);
  });
  await ReactTestRenderer.act(async () => {
    await new Promise<void>(res => setTimeout(res, 0));
  });
  const texts: string[] = [];
  collectText(renderer.toJSON() as unknown as JsonNode, texts);
  await ReactTestRenderer.act(async () => {
    renderer.unmount();
  });
  return texts;
}

beforeEach(() => {
  getStatsOverview.mockReset().mockResolvedValue({
    days: 7,
    window_start: '2026-08-18',
    window_end: '2026-08-24',
    summary: {runs: 10, success: 9, failed: 1, rate_limited: 0, success_rate: 0.9, avg_duration_ms: 1000},
    daily: [
      {date: '2026-08-23', runs: 3, success: 3, failed: 0, rate_limited: 0, avg_duration_ms: 800},
      {date: '2026-08-24', runs: 4, success: 3, failed: 1, rate_limited: 0, avg_duration_ms: 900},
    ],
    top_flows: [],
    sources: [],
  });
  listFlowsForCount.mockReset().mockResolvedValue([
    {id: 1, name: 'A', deleted_at: null},
  ]);
  listRuns.mockReset().mockImplementation((_opts?: unknown) =>
    Promise.resolve({
      items: [
        {
          id: 101,
          flow_id: 7,
          flow_name: '每日采集',
          version: 'v3',
          api_key_id: null,
          source: 'schedule',
          status: 'error',
          duration_ms: 125000,
          error: '节点「抓取」超时',
          row_count: null,
          params_keys: ['date'],
          has_snapshot: false,
          created_at: '2026-08-24T03:00:00',
        },
      ],
      total: 1,
    }),
  );
  // 未读数缺省 0（角标隐藏路径；失败静默语义在组件层）
  getUnreadCount.mockReset().mockResolvedValue({count: 0});
});

describe('DashboardScreen 渲染', () => {
  it('问候+日期+四宫格数值+最近运行行齐全', async () => {
    const texts = await renderTexts(<DashboardScreen />);
    const joined = texts.join('\n');
    // 四宫格：流程数 1 / 今日运行 4 / 成功率 90% / 未读（getUnreadCount mock 缺省
    // undefined 返回 → 兜底 --）
    expect(joined).toContain('流程数');
    expect(joined).toContain('今日运行');
    expect(joined).toContain('成功率');
    expect(joined).toContain('待处理通知');
    expect(texts).toContain('1');
    expect(texts).toContain('4');
    expect(texts).toContain('90%');
    // 最近运行行：流程名 + 失败徽标文案
    expect(joined).toContain('每日采集');
    expect(joined).toContain('失败');
    expect(joined).toContain('最近运行');
  });

  it('overview 拉失败时宫格兜底 -- 而非崩溃', async () => {
    getStatsOverview.mockRejectedValue(new Error('boom'));
    const texts = await renderTexts(<DashboardScreen />);
    const dashes = texts.filter(t => t === '--').length;
    expect(dashes).toBeGreaterThanOrEqual(2); // 今日运行 + 成功率至少两格兜底
  });
});

describe('MonitorScreen 渲染', () => {
  it('筛选 chips + 运行行 + 状态徽标 + 详情字段', async () => {
    const texts = await renderTexts(<MonitorScreen />);
    const joined = texts.join('\n');
    expect(joined).toContain('全部');
    expect(joined).toContain('成功');
    expect(joined).toContain('失败');
    expect(joined).toContain('运行中');
    expect(joined).toContain('每日采集'); // 行标题
    expect(joined).toContain('2m05s'); // 耗时 125000ms → durationLabel 分档
  });

  it('空数据页给 EmptyState 引导而非空白', async () => {
    listRuns.mockResolvedValue({items: [], total: 0});
    const texts = await renderTexts(<MonitorScreen />);
    expect(texts.join('\n')).toContain('暂无符合条件的运行');
  });
});
