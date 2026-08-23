/**
 * B1 单测：stats.ts / monitor.ts 端点拼装与响应透传。
 * request 用 jest.mock 拦截（client 的重试/401 行为已有 A2 client.test.ts 覆盖，
 * 这里只验证 B1 层的路径/参数/泛型接线正确）。
 */

jest.mock('../src/api/client', () => ({
  request: jest.fn(),
  authEvents: {onLogout: jest.fn(() => jest.fn())},
}));
const {request} = require('../src/api/client') as {request: jest.Mock};

import {
  getStatsOverview,
  listFlowsForCount,
  STATS_WINDOW_DAYS,
} from '../src/api/stats';
import {
  getRun,
  getUnreadCount,
  listNotifications,
  listRuns,
} from '../src/api/monitor';

beforeEach(() => {
  request.mockReset();
});

describe('stats.getStatsOverview', () => {
  it('默认 days=7 打到 /api/stats/overview?days=7', async () => {
    request.mockResolvedValue({days: 7, summary: {}, daily: [], top_flows: [], sources: []});
    await getStatsOverview();
    expect(request).toHaveBeenCalledTimes(1);
    expect(request).toHaveBeenCalledWith('/api/stats/overview?days=7');
  });

  it('窗口值原样传递（1/7/14/30/90 白名单由后端裁决 stats.py:31）', async () => {
    request.mockResolvedValue({days: 90, summary: {}, daily: [], top_flows: [], sources: []});
    await getStatsOverview(90);
    expect(request).toHaveBeenCalledWith('/api/stats/overview?days=90');
    expect(STATS_WINDOW_DAYS).toBe(7);
  });
});

describe('stats.listFlowsForCount', () => {
  it('GET /api/flows 返回数组透传（流程数取 length）', async () => {
    request.mockResolvedValue([
      {id: 1, name: 'A', deleted_at: null},
      {id: 2, name: 'B', deleted_at: '2026-08-01T00:00:00'},
    ]);
    const flows = await listFlowsForCount();
    expect(request).toHaveBeenCalledWith('/api/flows');
    // 注意：deleted_at 非空是回收站行——工作台流程数口径是否剔除由装配层决定，
    // 这里只断言 API 层不丢字段
    expect(flows).toHaveLength(2);
    expect(flows[1].deleted_at).not.toBeNull();
  });
});

describe('monitor.listRuns', () => {
  it('默认参数：limit=20 offset=0 无 status 过滤', async () => {
    request.mockResolvedValue({items: [], total: 0});
    await listRuns();
    expect(request).toHaveBeenCalledWith('/api/runs?limit=20&offset=0');
  });

  it("'all' 不带 status 参数；具体状态编码进 query", async () => {
    request.mockResolvedValue({items: [], total: 0});
    await listRuns({status: 'all'});
    expect(request).toHaveBeenCalledWith('/api/runs?limit=20&offset=0');

    await listRuns({status: 'error'});
    expect(request).toHaveBeenCalledWith(
      '/api/runs?limit=20&offset=0&status=error',
    );
  });

  it('分页参数：offset/limit 原样拼接', async () => {
    request.mockResolvedValue({items: [], total: 100});
    await listRuns({status: 'ok', limit: 5, offset: 40});
    expect(request).toHaveBeenCalledWith(
      '/api/runs?limit=5&offset=40&status=ok',
    );
  });

  it('响应透传给调用方（分页合并逻辑在 monitorLogic 另测）', async () => {
    const page = {
      items: [{id: 9, status: 'error', flow_name: 'X'}],
      total: 55,
    };
    request.mockResolvedValue(page);
    await expect(listRuns()).resolves.toBe(page);
  });

  it('getRun 打详情端点 /api/runs/<id>', async () => {
    request.mockResolvedValue({id: 9, params: null});
    await getRun(9);
    expect(request).toHaveBeenCalledWith('/api/runs/9');
  });
});

describe('monitor.notifications 只读消费', () => {
  it('getUnreadCount 打 unread-count 并透传 count', async () => {
    request.mockResolvedValue({count: 3});
    await expect(getUnreadCount()).resolves.toEqual({count: 3});
    expect(request).toHaveBeenCalledWith('/api/notifications/unread-count');
  });

  it('listNotifications 默认最新一页、含未读', async () => {
    request.mockResolvedValue({items: [], has_more: false});
    await listNotifications();
    expect(request).toHaveBeenCalledWith(
      '/api/notifications?limit=20&unread_only=0',
    );
    await listNotifications({unreadOnly: true, limit: 5});
    expect(request).toHaveBeenCalledWith(
      '/api/notifications?limit=5&unread_only=1',
    );
  });
});
