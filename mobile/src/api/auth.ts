/**
 * DataSail 移动端 — 认证域 API（A2）
 *
 * 路由核对来源（backend/app/routers/auth.py，prefix="/api/auth" auth.py:72）：
 *   - login       POST /api/auth/login       auth.py:138
 *   - verify2fa   POST /api/auth/2fa/verify  auth.py:243
 *   - logout      POST /api/auth/logout      auth.py:501（204 空体）
 *   - me          GET  /api/auth/me          auth.py:517（UserOut）
 */

import {request} from './client';
import type {
  LoginRequest,
  LoginResponse,
  TwoFAVerifyRequest,
  TokenResponse,
  UserOut,
} from './types';
import {setBaseUrl, setToken, setCurrentOrgId} from '../storage/secureStore';

/**
 * 登录。返回联合响应：TokenResponse（成功）| TwoFARequiredResponse（需 2FA 换发）。
 * 登录锁定（423）以 ApiError 抛出，携带 retryAfterSeconds（auth.py:163-170）。
 */
export function login(
  username: string,
  password: string,
): Promise<LoginResponse> {
  const body: LoginRequest = {username, password};
  return request<LoginResponse>('/api/auth/login', {
    method: 'POST',
    // RN RequestInit.body 只收字符串体；序列化由调用侧完成
    body: JSON.stringify(body),
    // 登录本身无需 Bearer；401=凭据错误不应触发全局登出事件
    auth: false,
  });
}

/** 2FA 换发：temp_token + 验证码 → 正式 token。来源: auth.py:243 */
export function verify2fa(
  temp_token: string,
  code: string,
): Promise<TokenResponse> {
  const body: TwoFAVerifyRequest = {temp_token, code};
  return request<TokenResponse>('/api/auth/2fa/verify', {
    method: 'POST',
    body: JSON.stringify(body),
    auth: false,
  });
}

/**
 * 登出：先调后端留痕+删会话行（尽力而为，失败不阻断），再清本地 token。
 * 来源: auth.py:501-516「前端先调本接口再清本地 token」。
 */
export async function logout(): Promise<void> {
  try {
    await request<void>('/api/auth/logout', {method: 'POST'});
  } catch {
    // 后端不可达/token 已失效也照常清本地登录态
  }
  await setToken(null);
  // orgspace：组织上下文随登录态一起清（防 A 账号选中组织泄漏进 B 账号的请求头，
  // 对齐 Web clearCurrentOrgId 语义）
  await setCurrentOrgId(null);
}

/** 当前用户信息。来源: auth.py:517 me() → UserOut */
export function me(): Promise<UserOut> {
  return request<UserOut>('/api/auth/me');
}

/** 登录成功后的落库动作：token + baseUrl 一并持久化（A3 LoginScreen 消费）。 */
export async function persistLoginSession(
  token: string,
  baseUrl: string,
): Promise<void> {
  await setBaseUrl(baseUrl);
  await setToken(token);
}
