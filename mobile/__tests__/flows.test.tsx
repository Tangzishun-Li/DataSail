/**
 * C1 单测：流程域纯逻辑 + API 路径核对 + 三屏渲染。
 *
 * - flowMeta / runListLogic 纯函数直打（节点映射/状态文案/分页去重/横幅）；
 * - flows.ts 用 jest.mock('../src/api/client') 捕获 request 入参断言
 *   路径与方法（防瞎编：与 routers 源码逐字对照）；
 * - 三屏用 react-test-renderer 渲染，mock api/flows 数据源；
 *   导航契约传 spy 断言卡片点击回调。
 */
import React from 'react';
import ReactTestRenderer from 'react-test-renderer';

import {
  NODE_CATEGORY_LABEL,
  formatDuration,
  runStatusLabel,
  summarizeNodes,
} from '../src/screens/flows/flowMeta';
import {
  appendRunPage,
  bannerForError,
  bannerForTrigger,
  hasMoreRuns,
} from '../src/screens/flows/runListLogic';
import {filterFlows} from '../src/screens/flows/FlowsListScreen';
import {noOpNav, type FlowsNav} from '../src/screens/flows/nav';
import type {
  DebugRunResponse,
  FlowSummary,
  RunListResponse,
} from '../src/api/types';

/* ---------------- 测试数据工厂 ---------------- */

function makeFlow(overrides: Partial<FlowSummary> = {}): FlowSummary {
  return {
    id: 1,
    name: '每日数据采集',
    description: '',
    current_version: 'v3',
    archived: false,
    starred: false,
    open_disabled: false,
    tags: [],
    deleted_at: null,
    owner_id: 1,
    created_at: '2026-08-20T08:00:00',
    updated_at: '2026-08-23T10:00:00',
    node_count: 4,
    last_run_id: null,
    last_run_status: null,
    last_run_at: null,
    ...overrides,
  };
}

const RUNS_PAGE: RunListResponse = {
  items: [
    {
      id: 12,
      flow_id: 1,
      flow_name: '每日数据采集',
      version: 'v3',
      api_key_id: null,
      source: 'debug',
      status: 'ok',
      duration_ms: 1520,
      error: null,
      row_count: 42,
      params_keys: [],
      has_snapshot: true,
      created_at: '2026-08-23T09:30:00',
    },
  ],
  total: 2,
};

/* ---------------- flowMeta ---------------- */

describe('flowMeta · 节点摘要', () => {
  it('类型→中文徽标与分组（NODE_META 口径）', () => {
    const rows = summarizeNodes([
      {id: 'n1', type: 'sql_source', label: '订单库'},
      {id: 'n2', type: 'transform', label: ''},
      {id: 'n3', type: 'unknown_type', label: '神秘节点'},
    ]);
    expect(rows[0]).toEqual({
      id: 'n1',
      label: '订单库',
      typeLabel: '数据查询',
      categoryLabel: NODE_CATEGORY_LABEL.input,
    });
    // label 缺省回退节点 id
    expect(rows[1].label).toBe('n2');
    expect(rows[1].typeLabel).toBe('数据转换');
    // 未知类型兜底「其他」
    expect(rows[2].typeLabel).toBe('其他');
  });

  it('空/非数组 DSL → 空列表（详情屏降级）', () => {
    expect(summarizeNodes(null)).toEqual([]);
    expect(summarizeNodes(undefined)).toEqual([]);
    expect(summarizeNodes([])).toEqual([]);
  });
});

describe('flowMeta · 运行状态与耗时', () => {
  it.each([
    ['ok', '成功'],
    ['error', '失败'],
    ['running', '运行中'],
    ['cancelled', '已取消'],
    ['rate_limited', '限流'],
    [null, '未知'],
    ['weird', 'weird'],
  ])('runStatusLabel(%p) → %p', (input, expected) => {
    expect(runStatusLabel(input)).toBe(expected);
  });

  it('formatDuration：毫秒/秒/空值', () => {
    expect(formatDuration(420)).toBe('420 ms');
    expect(formatDuration(1520)).toBe('1.5 s');
    expect(formatDuration(null)).toBe('—');
  });
});

/* ---------------- runListLogic ---------------- */

describe('runListLogic · 分页追加', () => {
  it('hasMoreRuns：已加载 < total 才有下一页', () => {
    expect(hasMoreRuns(20, 20)).toBe(false);
    expect(hasMoreRuns(21, 20)).toBe(true);
  });

  it('appendRunPage 首页合并 + 按 id 去重（刷新竞态不重复）', () => {
    const first = appendRunPage(null, RUNS_PAGE, 0);
    expect(first.items).toHaveLength(1);
    expect(first.hasMore).toBe(true);

    const secondPage: RunListResponse = {
      items: [{...RUNS_PAGE.items[0], id: 13}],
      total: 2,
    };
    const second = appendRunPage(first.items, secondPage, 20);
    expect(second.items.map(r => r.id)).toEqual([12, 13]);
    expect(second.hasMore).toBe(false);

    // 加载更多场景（offset>0）重复 id 不进列表（刷新竞态去重）
    const dup = appendRunPage(second.items, RUNS_PAGE, 20);
    expect(dup.items).toHaveLength(2);
  });
});

describe('runListLogic · 触发横幅', () => {
  const okRes: DebugRunResponse = {
    run_id: 7,
    output: [],
    duration_ms: 900,
    node_status: {},
    node_errors: {},
    error: null,
  };
  it('K2 口径：HTTP 200 但 error 非空 → 失败红幅', () => {
    const b = bannerForTrigger({...okRes, error: 'SQL 执行超时'});
    expect(b.tone).toBe('danger');
    expect(b.text).toContain('SQL 执行超时');
  });
  it('成功 → 绿幅含耗时与记录号', () => {
    const b = bannerForTrigger(okRes);
    expect(b.tone).toBe('success');
    expect(b.text).toContain('#7');
  });
  it('异常（如 409 并发互斥 detail）→ 失败红幅', () => {
    const b = bannerForError(new Error('该流程正在运行中，请稍后再试'));
    expect(b.tone).toBe('danger');
    expect(b.text).toContain('该流程正在运行中');
  });
});

/* ---------------- 列表过滤 ---------------- */

describe('FlowsListScreen.filterFlows（本地搜索）', () => {
  const flows = [
    makeFlow({id: 1, name: '每日数据采集', description: '订单库同步'}),
    makeFlow({id: 2, name: '周报生成', description: ''}),
  ];
  it('按名称/描述包含匹配，大小写不敏感', () => {
    expect(filterFlows(flows, '数据')).toHaveLength(1);
    expect(filterFlows(flows, '周报')).toHaveLength(1);
    expect(filterFlows(flows, '')).toHaveLength(2);
    expect(filterFlows(flows, '  ')).toHaveLength(2);
    expect(filterFlows(flows, '不存在')).toHaveLength(0);
  });
});

/* ---------------- API 路径核对（防瞎编） ---------------- */

jest.mock('../src/api/client', () => ({
  request: jest.fn(),
}));
const {request} = require('../src/api/client') as {request: jest.Mock};

describe('api/flows.ts 路由核对（routers/flows.py + runs.py 源码口径）', () => {
  let listFlows: typeof import('../src/api/flows').listFlows;
  let getFlow: typeof import('../src/api/flows').getFlow;
  let getFlowDsl: typeof import('../src/api/flows').getFlowDsl;
  let listFlowRuns: typeof import('../src/api/flows').listFlowRuns;
  let triggerFlowRun: typeof import('../src/api/flows').triggerFlowRun;

  beforeAll(() => {
    // 取真实实现（其内部依赖已被本文件的 client mock 替换），
    // 上面模块级 mock 的 jest.fn 占位仅供三屏渲染用
    const mod = jest.requireActual('../src/api/flows') as typeof import('../src/api/flows');
    listFlows = mod.listFlows;
    getFlow = mod.getFlow;
    getFlowDsl = mod.getFlowDsl;
    listFlowRuns = mod.listFlowRuns;
    triggerFlowRun = mod.triggerFlowRun;
  });

  beforeEach(() => {
    request.mockReset();
    request.mockResolvedValue([]);
  });

  it('listFlows → GET /api/flows?archived=false&trash=false（flows.py:194）', async () => {
    await listFlows();
    expect(request).toHaveBeenCalledWith('/api/flows?archived=false&trash=false');
  });

  it('getFlow/getFlowDsl → GET /api/flows/{id}[/dsl]（flows.py:365/370）', async () => {
    await getFlow(7);
    expect(request).toHaveBeenLastCalledWith('/api/flows/7');
    await getFlowDsl(7);
    expect(request).toHaveBeenLastCalledWith('/api/flows/7/dsl');
  });

  it('listFlowRuns → GET /api/runs?flow_id&limit&offset（runs.py:193）', async () => {
    await listFlowRuns(9, 40);
    const [path] = request.mock.calls[0] as [string];
    expect(path.startsWith('/api/runs?')).toBe(true);
    const qs = new URLSearchParams(path.split('?')[1]);
    expect(qs.get('flow_id')).toBe('9');
    expect(qs.get('offset')).toBe('40');
    expect(Number(qs.get('limit'))).toBeGreaterThan(0);
  });

  it('triggerFlowRun → POST /api/flows/{id}/debug-run（flows.py:1038）', async () => {
    await triggerFlowRun(5);
    expect(request).toHaveBeenCalledWith('/api/flows/5/debug-run', {
      method: 'POST',
      body: JSON.stringify({params: {}}),
    });
  });
});

/* ---------------- 三屏渲染 ---------------- */

jest.mock('../src/api/flows', () => {
  const actual = jest.requireActual('../src/api/flows');
  return {
    ...actual,
    listFlows: jest.fn(),
    getFlow: jest.fn(),
    getFlowDsl: jest.fn(),
    listFlowRuns: jest.fn(),
    triggerFlowRun: jest.fn(),
  };
});
const flowApi = require('../src/api/flows') as {
  listFlows: jest.Mock;
  getFlow: jest.Mock;
  getFlowDsl: jest.Mock;
  listFlowRuns: jest.Mock;
  triggerFlowRun: jest.Mock;
};

async function renderTexts(el: React.ReactElement): Promise<string> {
  let renderer!: ReactTestRenderer.ReactTestRenderer;
  await ReactTestRenderer.act(async () => {
    renderer = ReactTestRenderer.create(el);
  });
  const out: string[] = [];
  const walk = (node: unknown): void => {
    if (node == null || typeof node !== 'object') {
      return;
    }
    const n = node as {children?: unknown[]; props?: Record<string, unknown>};
    for (const child of n.children ?? []) {
      if (typeof child === 'string') {
        out.push(child);
      } else {
        walk(child);
      }
    }
  };
  walk(renderer.toJSON());
  renderer.unmount();
  return out.join('\n');
}

describe('三屏渲染', () => {
  beforeEach(() => {
    flowApi.listFlows.mockReset().mockResolvedValue([]);
    flowApi.getFlow.mockReset();
    flowApi.getFlowDsl.mockReset();
    flowApi.listFlowRuns.mockReset().mockResolvedValue({items: [], total: 0});
    flowApi.triggerFlowRun.mockReset();
  });

  it('列表屏：骨架屏 → 卡片网格（名称+徽标+数字）', async () => {
    flowApi.listFlows.mockResolvedValue([
      makeFlow({last_run_status: 'ok', last_run_id: 12, last_run_at: '2026-08-23T09:30:00'}),
      makeFlow({id: 2, name: '周报生成', last_run_status: 'error'}),
    ]);
    const {FlowsListScreen} = require('../src/screens/flows/FlowsListScreen') as typeof import('../src/screens/flows/FlowsListScreen');
    const texts = await renderTexts(<FlowsListScreen />);
    expect(texts).toContain('流程'); // 页标题
    expect(texts).toContain('每日数据采集');
    expect(texts).toContain('周报生成');
    expect(texts).toContain('成功'); // 最近运行徽标中文文案
    expect(texts).toContain('失败');
    expect(texts).toContain('4 节点');
  });

  it('列表屏：点击卡片 → openDetail(flowId)', async () => {
    flowApi.listFlows.mockResolvedValue([makeFlow({id: 33})]);
    const {FlowsListScreen} = require('../src/screens/flows/FlowsListScreen') as typeof import('../src/screens/flows/FlowsListScreen');
    const openDetail = jest.fn();
    let renderer!: ReactTestRenderer.ReactTestRenderer;
    await ReactTestRenderer.act(async () => {
      renderer = ReactTestRenderer.create(
        <FlowsListScreen nav={{openDetail, openRun: jest.fn(), back: jest.fn()}} />,
      );
    });
    await ReactTestRenderer.act(async () => {
      await Promise.resolve();
    });
    const card = renderer.root.find(
      node =>
        (node.props as {testID?: string}).testID === 'app-card',
    );
    await ReactTestRenderer.act(async () => {
      card.props.onPress();
    });
    expect(openDetail).toHaveBeenCalledWith(33);
    renderer.unmount();
  });

  it('列表屏空态：引导去 Web 端创建', async () => {
    const {FlowsListScreen} = require('../src/screens/flows/FlowsListScreen') as typeof import('../src/screens/flows/FlowsListScreen');
    const texts = await renderTexts(<FlowsListScreen />);
    expect(texts).toContain('还没有流程');
    expect(texts).toContain('Web 端创建');
  });

  it('详情屏：元信息卡 + 节点摘要只读 + 查看运行入口', async () => {
    flowApi.getFlow.mockResolvedValue(
      makeFlow({
        description: '订单库同步到看板',
        current_version: 'v5',
        last_run_status: 'ok',
        last_run_at: '2026-08-23T09:30:00',
      }),
    );
    flowApi.getFlowDsl.mockResolvedValue({
      nodes: [
        {id: 'a', type: 'start', label: '开始'},
        {id: 'b', type: 'sql_source', label: '订单库'},
        {id: 'c', type: 'output', label: ''},
      ],
      edges: [],
    });
    const navSpy: FlowsNav = {...noOpNav, openRun: jest.fn()};
    const {FlowDetailScreen} = require('../src/screens/flows/FlowDetailScreen') as typeof import('../src/screens/flows/FlowDetailScreen');
    const texts = await renderTexts(<FlowDetailScreen flowId={11} nav={navSpy} />);
    expect(texts).toContain('每日数据采集');
    expect(texts).toContain('v5');
    expect(texts).toContain('节点摘要');
    expect(texts).toContain('开始');
    expect(texts).toContain('数据查询'); // 类型徽标中文
    expect(texts).toContain('输出');
    expect(texts).toContain('查看运行');
  });

  it('详情屏 DSL 加载失败：降级提示不挡详情', async () => {
    flowApi.getFlow.mockResolvedValue(makeFlow());
    flowApi.getFlowDsl.mockRejectedValue(new Error('boom'));
    const {FlowDetailScreen} = require('../src/screens/flows/FlowDetailScreen') as typeof import('../src/screens/flows/FlowDetailScreen');
    const texts = await renderTexts(<FlowDetailScreen flowId={11} />);
    expect(texts).toContain('节点信息加载失败');
  });

  it('运行屏：记录行渲染 + 空态引导触发', async () => {
    const {FlowRunScreen} = require('../src/screens/flows/FlowRunScreen') as typeof import('../src/screens/flows/FlowRunScreen');
    flowApi.listFlowRuns.mockResolvedValue(RUNS_PAGE);
    const texts = await renderTexts(<FlowRunScreen flowId={1} />);
    expect(texts).toContain('#12');
    expect(texts).toContain('成功');
    expect(texts).toContain('耗时 1.5 s');
    expect(texts).toContain('42 行');
    expect(texts).toContain('手动'); // source=debug 中文标签
    expect(texts).toContain('立即运行');

    // 空态分支
    flowApi.listFlowRuns.mockResolvedValue({items: [], total: 0});
    const emptyTexts = await renderTexts(<FlowRunScreen flowId={1} />);
    expect(emptyTexts).toContain('还没有运行记录');
  });
});
