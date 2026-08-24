/**
 * A2 单测 — client.ts：重试序列 / 401 登出事件 / 错误归一 / 204。
 * mock fetch 计数断言退避次数（卡需求 7）。
 */

import {
  ApiError,
  authEvents,
  configureClient,
  NETWORK_TIMEOUT_MSG,
  NETWORK_UNREACHABLE_MSG,
  request,
} from '../src/api/client';
import {getToken} from '../src/storage/secureStore';

jest.mock('../src/storage/secureStore', () => ({
  // 直接内存实现（避免拉入 AsyncStorage 原生模块）
  __esModule: true,
  DEFAULT_BASE_URL: 'http://192.168.1.100:8000',
  getToken: jest.fn<Promise<string | null>, []>().mockResolvedValue('tok-123'),
  setToken: jest.fn<Promise<void>, [string | null]>().mockResolvedValue(undefined),
  getBaseUrl: jest.fn<Promise<string>, []>().mockResolvedValue('http://10.0.0.5:8000'),
  setBaseUrl: jest.fn<Promise<void>, [string]>().mockResolvedValue(undefined),
  // orgspace P4-J：组织上下文注入面（request 内部现读；缺省 null=个人空间不带 X-Org-Id）
  getCurrentOrgId: jest.fn<Promise<number | null>, []>().mockResolvedValue(null),
  setCurrentOrgId: jest.fn<Promise<void>, [number | null]>().mockResolvedValue(undefined),
}));

// 重试退避真实等待 → 压成 0，测试提速且不改变调用次数
jest.spyOn(globalThis, 'setTimeout').mockImplementation(((
  cb: (...args: unknown[]) => void,
) => {
  cb();
  return 0 as unknown as ReturnType<typeof setTimeout>;
}) as typeof setTimeout);

function jsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

beforeEach(() => {
  configureClient({baseUrl: 'http://10.0.0.5:8000'});
  (getToken as jest.Mock).mockClear();
});

afterEach(() => {
  jest.clearAllMocks();
});

describe('request 基础行为', () => {
  it('成功响应解析 JSON 并注入 Bearer 头', async () => {
    const fetchMock = jest.fn().mockResolvedValue(jsonResponse(200, {ok: 1}));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await expect(request<{ok: number}>('/api/ping')).resolves.toEqual({ok: 1});
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.5:8000/api/ping');
    expect((init as RequestInit).headers).toMatchObject({
      Authorization: 'Bearer tok-123',
    });
  });

  it('auth:false 不注入 Authorization', async () => {
    const fetchMock = jest
      .fn()
      .mockResolvedValue(jsonResponse(200, {}));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await request('/api/auth/login', {method: 'POST', body: '{}', auth: false});
    expect((fetchMock.mock.calls[0][1] as RequestInit).headers).not.toHaveProperty(
      'Authorization',
    );
  });

  it('204 空体返回 undefined 而不解析 JSON', async () => {
    globalThis.fetch = jest
      .fn()
      .mockResolvedValue({ok: true, status: 204} as unknown as Response);
    await expect(
      request<void>('/api/auth/logout', {method: 'POST'}),
    ).resolves.toBeUndefined();
  });

  it('字符串 body 自动带 Content-Type', async () => {
    const fetchMock = jest.fn().mockResolvedValue(jsonResponse(200, {}));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await request('/api/x', {method: 'POST', body: '{"a":1}'});
    const init = fetchMock.mock.calls[0][1] as RequestInit & {
      headers: Record<string, string>;
    };
    expect(init.body).toBe('{"a":1}');
    expect(init.headers['Content-Type']).toBe('application/json');
  });
});

describe('重试与退避序列（429/5xx ×2）', () => {
  it('503→429→200：前两次失败第 3 次成功，共调 3 次（1+2 重试）', async () => {
    const fetchMock = jest
      .fn()
      .mockResolvedValueOnce(jsonResponse(503, {detail: '维护中'}))
      .mockResolvedValueOnce(jsonResponse(429, {detail: '限流'}))
      .mockResolvedValueOnce(jsonResponse(200, {value: 42}));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await expect(request<{value: number}>('/api/flaky')).resolves.toEqual({value: 42});
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('连续 3 次 500 后抛 ApiError(kind=server)，总尝试次数=3', async () => {
    const fetchMock = jest
      .fn()
      .mockImplementation(async () => jsonResponse(500, {detail: 'boom'}));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    const err = (await request('/api/broken').catch(e => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.kind).toBe('server');
    expect(err.status).toBe(500);
    expect(err.message).toBe('boom');
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('404 等非可重试状态码不重试，只调 1 次', async () => {
    const fetchMock = jest.fn().mockResolvedValue(jsonResponse(404, {detail: 'nope'}));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    const err = (await request('/api/missing').catch(e => e)) as ApiError;
    expect(err.kind).toBe('client');
    expect(err.status).toBe(404);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('网络层失败（连不上）退避重试 ×2 后抛 network 错误', async () => {
    const fetchMock = jest
      .fn()
      .mockRejectedValue(new TypeError('Network request failed'));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    const err = (await request('/api/x').catch(e => e)) as ApiError;
    expect(err.kind).toBe('network');
    expect(err.message).toBe(NETWORK_UNREACHABLE_MSG);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('超时（AbortError）归一为 network + 超时文案', async () => {
    const abortErr = Object.assign(new Error('Aborted'), {name: 'AbortError'});
    globalThis.fetch = jest.fn().mockRejectedValue(abortErr) as unknown as typeof fetch;

    const err = (await request('/api/slow').catch(e => e)) as ApiError;
    expect(err.kind).toBe('network');
    expect(err.message).toBe(NETWORK_TIMEOUT_MSG);
  });
});

describe('401 与全局登出事件', () => {
  it('401 触发 authEvents 登出回调并 reject ApiError(kind=auth)', async () => {
    globalThis.fetch = jest
      .fn()
      .mockResolvedValue(jsonResponse(401, {detail: 'Token 无效或已过期'}));
    const onLogout = jest.fn();
    authEvents.onLogout(onLogout);

    const err = (await request('/api/auth/me').catch(e => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.kind).toBe('auth');
    expect(err.status).toBe(401);
    expect(onLogout).toHaveBeenCalledTimes(1);
  });

  it('onLogout 返回的取消函数生效', async () => {
    globalThis.fetch = jest
      .fn()
      .mockResolvedValue(jsonResponse(401, {detail: 'expired'}));
    const onLogout = jest.fn();
    const off = authEvents.onLogout(onLogout);
    off();

    await request('/api/auth/me').catch(() => undefined);
    expect(onLogout).not.toHaveBeenCalled();
  });

  it('公开端点（auth:false）遇 401 只抛错不触发登出事件', async () => {
    globalThis.fetch = jest
      .fn()
      .mockResolvedValue(jsonResponse(401, {detail: '用户名或密码错误'}));
    const onLogout = jest.fn();
    authEvents.onLogout(onLogout);

    const err = (await request('/api/auth/login', {
      method: 'POST',
      auth: false,
    }).catch(e => e)) as ApiError;
    expect(err.kind).toBe('auth');
    expect(onLogout).not.toHaveBeenCalled();
  });
});

describe('错误归一细节', () => {
  it('JSON 解析失败归 ApiError(server)', async () => {
    globalThis.fetch = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => {
        throw new SyntaxError('bad json');
      },
    } as unknown as Response);
    const err = (await request('/api/x').catch(e => e)) as ApiError;
    expect(err.kind).toBe('server');
    expect(err.status).toBe(200);
  });

  it('登录锁定 423 的 detail 与 retry_after_seconds 进 ApiError', async () => {
    globalThis.fetch = jest
      .fn()
      .mockResolvedValue(
        jsonResponse(423, {detail: '尝试过于频繁', retry_after_seconds: 60}),
      );
    const err = (await request('/api/auth/login', {
      method: 'POST',
      auth: false,
    }).catch(e => e)) as ApiError;
    expect(err.status).toBe(423);
    expect(err.message).toBe('尝试过于频繁');
    expect(err.retryAfterSeconds).toBe(60);
  });

  it('configureClient 覆盖 storage 的 baseUrl 且去掉尾部斜杠', async () => {
    const fetchMock = jest.fn().mockResolvedValue(jsonResponse(200, {}));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    configureClient({baseUrl: 'http://10.0.0.9:8000///'});
    await request('/api/y');
    expect(fetchMock.mock.calls[0][0]).toBe('http://10.0.0.9:8000/api/y');
  });

  it('ApiError.isUnreachable 仅对「连不上」文案为真', () => {
    const unreachable = new ApiError(NETWORK_UNREACHABLE_MSG, 'network');
    const timeout = new ApiError(NETWORK_TIMEOUT_MSG, 'network');
    const server = new ApiError('x', 'server', 500);
    expect(unreachable.isUnreachable).toBe(true);
    expect(timeout.isUnreachable).toBe(false);
    expect(server.isUnreachable).toBe(false);
  });
});
