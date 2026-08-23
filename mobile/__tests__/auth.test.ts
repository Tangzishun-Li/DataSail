/**
 * A2 单测 — auth.ts 域函数：login/verify2fa/logout/me 的路径、方法与 token 落库。
 */

jest.mock('../src/api/client', () => {
  const actual = jest.requireActual('../src/api/client');
  return {
    __esModule: true,
    ...actual,
    request: jest.fn(),
  };
});

import {request} from '../src/api/client';
import {login, logout, me, verify2fa} from '../src/api/auth';
import {getToken, setToken} from '../src/storage/secureStore';

const requestMock = request as jest.Mock;

beforeEach(() => {
  requestMock.mockReset();
});

describe('auth 域函数', () => {
  it('login → POST /api/auth/login，body 为 JSON 序列化的 {username,password}，auth:false', async () => {
    requestMock.mockResolvedValue({access_token: 't1', token_type: 'bearer', must_change_password: false});
    await login('admin', 'admin123');

    expect(requestMock).toHaveBeenCalledWith('/api/auth/login', {
      method: 'POST',
      // RN RequestInit.body 只收字符串体：域函数负责 JSON.stringify
      body: JSON.stringify({username: 'admin', password: 'admin123'}),
      auth: false,
    });
  });

  it('verify2fa → POST /api/auth/2fa/verify（JSON 序列化 temp_token+code）', async () => {
    requestMock.mockResolvedValue({access_token: 't2', token_type: 'bearer', must_change_password: false});
    await verify2fa('temp-9', '123456');

    expect(requestMock).toHaveBeenCalledWith('/api/auth/2fa/verify', {
      method: 'POST',
      body: JSON.stringify({temp_token: 'temp-9', code: '123456'}),
      auth: false,
    });
  });

  it('me → GET /api/auth/me（默认注入 Bearer）', async () => {
    requestMock.mockResolvedValue({id: 1, username: 'admin'});
    await me();
    expect(requestMock).toHaveBeenCalledWith('/api/auth/me');
  });

  it('logout：后端失败也清本地 token（尽力而为语义）', async () => {
    // 第一段：request 抛错（网络断）；第二段：setToken(null)
    requestMock.mockRejectedValue(new Error('offline'));
    await logout();
    await expect(getToken()).resolves.toBeNull();
    expect(requestMock).toHaveBeenCalledWith('/api/auth/logout', {method: 'POST'});
  });

  it('logout：成功路径同样清 token（auth.py:501 先调接口再清本地）', async () => {
    await setToken('will-be-cleared');
    requestMock.mockResolvedValue(undefined);
    await logout();
    await expect(getToken()).resolves.toBeNull();
  });
});
