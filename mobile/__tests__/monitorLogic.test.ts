/**
 * B1 单测：监控纯逻辑（验收要求：徽标颜色映射单测）+ 分页合并去重。
 */
import {
  durationLabel,
  expandedDetailOf,
  mergePage,
  runStatusLabel,
  runStatusTone,
  runTitleOf,
  sourceLabel,
  STATUS_CHIPS,
} from '../src/screens/monitor/monitorLogic';
import type {RunRow} from '../src/api/types';

function makeRun(overrides?: Partial<RunRow>): RunRow {
  return {
    id: 1,
    flow_id: 7,
    flow_name: '每日采集',
    version: 'v3',
    api_key_id: null,
    source: 'schedule',
    status: 'ok',
    duration_ms: 1234,
    error: null,
    row_count: 42,
    params_keys: [],
    has_snapshot: true,
    created_at: '2026-08-24T03:00:00',
    ...overrides,
  };
}

describe('runStatusTone 徽标色映射（B1 验收项）', () => {
  it.each([
    ['ok', 'success'], // 绿
    ['error', 'danger'], // 红
    ['running', 'warning'], // 黄
    ['rate_limited', 'warning'], // 黄
    ['cancelled', 'neutral'],
    ['canceled', 'neutral'], // 兼容拼写
    ['', 'neutral'],
    ['future-status', 'neutral'],
  ])('status=%s → tone=%s', (status, expected) => {
    expect(runStatusTone(status)).toBe(expected);
  });
});

describe('runStatusLabel / sourceLabel 中文标签', () => {
  it('状态枚举全覆盖 + 未知兜底原样', () => {
    expect(runStatusLabel('ok')).toBe('成功');
    expect(runStatusLabel('error')).toBe('失败');
    expect(runStatusLabel('rate_limited')).toBe('限流');
    expect(runStatusLabel('running')).toBe('运行中');
    expect(runStatusLabel('cancelled')).toBe('已取消');
    expect(runStatusLabel('weird')).toBe('weird');
    expect(runStatusLabel('')).toBe('未知');
  });

  it('六来源标签（stats.py:28 SOURCE_ORDER）+ 未知兜底', () => {
    expect(sourceLabel('open')).toBe('开放端口');
    expect(sourceLabel('debug')).toBe('试运行');
    expect(sourceLabel('schedule')).toBe('定时');
    expect(sourceLabel('webhook')).toBe('Webhook');
    expect(sourceLabel('rerun')).toBe('重跑');
    expect(sourceLabel('share')).toBe('分享');
    expect(sourceLabel(null)).toBe('未知来源');
  });
});

describe('durationLabel 耗时', () => {
  it('ms/s/min 分档；空值「—」', () => {
    expect(durationLabel(null)).toBe('—');
    expect(durationLabel(undefined)).toBe('—');
    expect(durationLabel(820)).toBe('820ms');
    expect(durationLabel(12_340)).toBe('12.3s');
    expect(durationLabel(125_000)).toBe('2m05s');
  });
});

describe('runTitleOf 流程名兜底', () => {
  it('有名用名；无名回退 #id；孤儿行给「未关联流程」', () => {
    expect(runTitleOf(makeRun())).toBe('每日采集');
    expect(runTitleOf(makeRun({flow_name: ''}))).toBe('#7');
    expect(runTitleOf(makeRun({flow_name: null as unknown as string}))).toBe('#7');
    expect(
      runTitleOf(makeRun({flow_name: '', flow_id: null, row_count: null})),
    ).toBe('未关联流程');
  });
});

describe('expandedDetailOf 内联详情（入参摘要/错误信息）', () => {
  it('基础字段齐全', () => {
    const rows = expandedDetailOf(makeRun({params_keys: ['date', 'region']}));
    const byLabel = Object.fromEntries(rows.map(r => [r.label, r.value]));
    expect(byLabel['触发方式']).toBe('定时');
    expect(byLabel['流程 ID']).toBe('7');
    expect(byLabel['入参摘要']).toBe('date、region');
    expect(byLabel['输出行数']).toBe('42');
    expect(byLabel['错误信息']).toBeUndefined();
  });

  it('失败行带错误信息；超长截断到 120 字符加省略号', () => {
    const long = 'x'.repeat(150);
    const rows = expandedDetailOf(makeRun({status: 'error', error: long}));
    const err = rows.find(r => r.label === '错误信息');
    expect(err).toBeDefined();
    expect(err!.value.length).toBe(121); // 120 + …
    expect(err!.value.endsWith('…')).toBe(true);
  });
});

describe('mergePage 分页合并（按 id 去重）', () => {
  it('首页：items 即页内容，hasMore 按 total 判', () => {
    const r = mergePage([], {items: [makeRun({id: 1}), makeRun({id: 2})], total: 3});
    expect(r.items.map(i => i.id)).toEqual([1, 2]);
    expect(r.hasMore).toBe(true); // 去重后 2 < 总 3
  });

  it('翻页追加且去重（刷新与加载更多竞态防重复行）', () => {
    const first = mergePage([], {items: [makeRun({id: 1}), makeRun({id: 2})], total: 4});
    const second = mergePage(
      first.items,
      {items: [makeRun({id: 2}), makeRun({id: 3})], total: 4},
    );
    expect(second.items.map(i => i.id)).toEqual([1, 2, 3]);
    expect(second.hasMore).toBe(true); // 3 < 4
  });

  it('取满 total → hasMore=false', () => {
    const first = mergePage([], {items: [makeRun({id: 1}), makeRun({id: 2})], total: 2});
    const second = mergePage(first.items, {items: [makeRun({id: 3})], total: 2});
    expect(second.hasMore).toBe(false);
  });

  it('整页重复行：翻页继续（offset 按原始页大小前进），空页才终止', () => {
    const first = mergePage([], {items: [makeRun({id: 1}), makeRun({id: 2})], total: 10});
    // 整页重复（下拉刷新与加载更多竞态的极端情形）：行不重复追加，
    // 但服务端还有未取到的数据 → hasMore 保持 true，由 offsetRef 窗口前进续拉
    const dupPage = mergePage(first.items, {
      items: [makeRun({id: 1}), makeRun({id: 2})],
      total: 10,
    });
    expect(dupPage.items.map(i => i.id)).toEqual([1, 2]);
    expect(dupPage.hasMore).toBe(true);
    // 后续窗口拉到空页 → 终止（防 onEndReached 死循环）
    const endPage = mergePage(dupPage.items, {items: [], total: 10});
    expect(endPage.hasMore).toBe(false);
  });
});

describe('STATUS_CHIPS 筛选模型', () => {
  it('路线图要求四 chips：全部/成功/失败/运行中', () => {
    expect(STATUS_CHIPS.map(c => c.label)).toEqual(['全部', '成功', '失败', '运行中']);
    expect(STATUS_CHIPS.map(c => c.key)).toEqual(['all', 'ok', 'error', 'running']);
  });
});
