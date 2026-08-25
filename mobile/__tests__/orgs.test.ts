/**
 * orgspace P4-J 单测 — orgs.ts 端点封装 + client X-Org-Id 注入 + secureStore 组织上下文。
 *
 * 三层各测各的（mock 边界清晰，不重复 client.test.ts 的重试/401 行为）：
 *   1. orgsApi：路径/方法/体逐一对齐 backend/app/routers/orgs.py；
 *   2. request 注入：storage 有 current_org_id → 带 X-Org-Id；null → 不带；
 *      auth:false 公开端点永不带（伪造面收口）；
 *   3. getCurrentOrgId 脏值兜底：非数字/0/负数/小数一律归个人空间。
 */

import {orgsApi} from '../src/api/orgs';
import {request} from '../src/api/client';
import {
  getCurrentOrgId,
  setCurrentOrgId,
} from '../src/storage/secureStore';

jest.mock('../src/api/client', () => ({
  request: jest.fn(),
}));

jest.mock('../src/storage/secureStore', () => ({
  __esModule: true,
  DEFAULT_BASE_URL: 'http://192.168.1.100:8000',
  getToken: jest.fn().mockResolvedValue('tok-org'),
  setToken: jest.fn().mockResolvedValue(undefined),
  getBaseUrl: jest.fn().mockResolvedValue('http://10.0.0.5:8000'),
  setBaseUrl: jest.fn().mockResolvedValue(undefined),
  getCurrentOrgId: jest.fn<Promise<number | null>, []>().mockResolvedValue(null),
  setCurrentOrgId: jest.fn<Promise<void>, [number | null]>().mockResolvedValue(undefined),
}));

const mockRequest = request as jest.Mock;
const mockGetCurrentOrgId = getCurrentOrgId as jest.Mock;

beforeEach(() => {
  mockRequest.mockReset().mockResolvedValue({});
  mockGetCurrentOrgId.mockReset().mockResolvedValue(null);
});

describe('orgsApi 端点封装（对齐 routers/orgs.py）', () => {
  it('list → GET /api/orgs，响应透传 {orgs}', async () => {
    const payload = {
      orgs: [
        {
          id: 3,
          name: '研发组',
          slug: 'dev',
          description: '',
          my_role: 'editor',
          created_by: 1,
        },
      ],
    };
    mockRequest.mockResolvedValueOnce(payload);

    await expect(orgsApi.list()).resolves.toBe(payload);
    expect(mockRequest).toHaveBeenCalledWith('/api/orgs');
  });

  it('create(name, description) → POST JSON 体字段 name/description', async () => {
    mockRequest.mockResolvedValueOnce({id: 9, my_role: 'owner'});

    await orgsApi.create('市场组', '对外投放');
    expect(mockRequest).toHaveBeenCalledWith('/api/orgs', {
      method: 'POST',
      body: JSON.stringify({name: '市场组', description: '对外投放'}),
    });
  });

  it('create 描述缺省提交空串（后端 description 默认 ""）', async () => {
    await orgsApi.create('Solo 组');
    const init = mockRequest.mock.calls[0][1] as {body: string};
    expect(JSON.parse(init.body)).toEqual({name: 'Solo 组', description: ''});
  });

  it('get(orgId) → GET /api/orgs/{id}', async () => {
    await orgsApi.get(7);
    expect(mockRequest).toHaveBeenCalledWith('/api/orgs/7');
  });

  it('listResources 默认不带 query；type/mine 全给时序列化完整', async () => {
    await orgsApi.listResources(4);
    expect(mockRequest).toHaveBeenCalledWith('/api/orgs/4/resources');

    await orgsApi.listResources(4, {type: 'flow', mine: true});
    expect(mockRequest).toHaveBeenLastCalledWith('/api/orgs/4/resources?type=flow&mine=true');
  });
});

describe('request 的 X-Org-Id 注入行为（P4-J 核心契约）', () => {
  function fetchJson(): void {
    globalThis.fetch = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ok: 1}),
    }) as unknown as typeof fetch;
  }

  afterEach(() => {
    delete (globalThis as {fetch?: unknown}).fetch;
  });

  it('storage 有组织 id → Authorization 与 X-Org-Id 同请求注入', async () => {
    mockGetCurrentOrgId.mockResolvedValue(12);
    // 真实 client + 真实 storage mock：request 内部会调 getToken/getCurrentOrgId
    const real = jest.requireActual<{request: (p: string) => Promise<unknown>}>(
      '../src/api/client',
    );
    fetchJson();
    await real.request('/api/flows');
    const headers = (globalThis.fetch as jest.Mock).mock.calls[0][1]
      .headers as Record<string, string>;
    expect(headers.Authorization).toBe('Bearer tok-org');
    expect(headers['X-Org-Id']).toBe('12');
  });

  it('个人空间（null）→ 不带 X-Org-Id 头（存量行为完全不变）', async () => {
    const real = jest.requireActual<{request: (p: string) => Promise<unknown>}>(
      '../src/api/client',
    );
    fetchJson();
    await real.request('/api/flows');
    const headers = (globalThis.fetch as jest.Mock).mock.calls[0][1]
      .headers as Record<string, string>;
    expect(headers.Authorization).toBe('Bearer tok-org');
    expect(headers).not.toHaveProperty('X-Org-Id');
  });

  it('auth:false 公开端点既无 Bearer 也无 X-Org-Id', async () => {
    mockGetCurrentOrgId.mockResolvedValue(12);
    const real = jest.requireActual<{
      request: (p: string, i?: {auth: boolean}) => Promise<unknown>;
    }>('../src/api/client');
    fetchJson();
    await real.request('/form/t/captcha', {auth: false});
    const headers = (globalThis.fetch as jest.Mock).mock.calls[0][1]
      .headers as Record<string, string>;
    expect(headers).not.toHaveProperty('Authorization');
    expect(headers).not.toHaveProperty('X-Org-Id');
  });
});

describe('getCurrentOrgId 脏值兜底（伪造面收口在客户端第一道）', () => {
  /**
   * 本文件顶部把 secureStore mock 掉给注入块用；存储行为必须测真实现——
   * requireActual 绕过 mock 注册表取真实模块，其内部 AsyncStorage 仍走
   * jest.setup 的官方内存 mock。
   */
  function realSecureStore(): {
    getCurrentOrgId: () => Promise<number | null>;
    setCurrentOrgId: (orgId: number | null) => Promise<void>;
  } {
    return jest.requireActual('../src/storage/secureStore') as never;
  }

  /** async-storage-mock 是 module.exports 直出（无 .default） */
  function AsyncStorageMock(): {
    getItem: jest.Mock;
    setItem: jest.Mock;
    removeItem: jest.Mock;
  } {
    return require('@react-native-async-storage/async-storage') as never;
  }

  it('setCurrentOrgId(null) 持久化清除、正数原样存储', async () => {
    const storage = AsyncStorageMock();
    await realSecureStore().setCurrentOrgId(42);
    expect(storage.setItem).toHaveBeenCalledWith('current_org_id', '42');
    await realSecureStore().setCurrentOrgId(null);
    expect(storage.removeItem).toHaveBeenCalledWith('current_org_id');
  });

  it.each([
    ['abc', null],
    ['0', null],
    ['-3', null],
    ['1.5', null],
    ['', null],
  ])('存储脏值 %p 归个人空间 %p', async (raw, expected) => {
    const storage = AsyncStorageMock();
    storage.getItem.mockResolvedValue(raw);
    await expect(realSecureStore().getCurrentOrgId()).resolves.toBe(expected);
  });

  it('合法 id 字符串还原为 number', async () => {
    const storage = AsyncStorageMock();
    storage.getItem.mockResolvedValue('7');
    await expect(realSecureStore().getCurrentOrgId()).resolves.toBe(7);
  });

  it('存储异常兜底返回个人空间（不阻断业务）', async () => {
    const storage = AsyncStorageMock();
    storage.getItem.mockRejectedValue(new Error('boom'));
    await expect(realSecureStore().getCurrentOrgId()).resolves.toBeNull();
  });
});

describe('orgs 类型与常量导出完整性', () => {
  it('INVITE_ROLE_OPTIONS 不含 owner（所有权不经邀请流转）', () => {
    const mod = require('../src/api/orgs');
    expect(mod.INVITE_ROLE_OPTIONS).toEqual(['admin', 'editor', 'viewer']);
    expect(mod.ORG_ROLES).toEqual(['owner', 'admin', 'editor', 'viewer']);
    expect(mod.ROLE_LABELS.owner).toBe('所有者');
  });
});
