/**
 * DataSail 移动端 — 核心 HTTP 层（A2）
 *
 * 冻结签名：docs/iterations/android-app/02-轨道文本.md §4.1（一字不差）。
 * 行为规格：01-完整架构设计.md §6 ——
 *   - Bearer 注入（storage.getToken()）；auth:false 跳过
 *   - 15s 超时 AbortController；429/5xx 指数退避重试 ×2
 *   - 401 → authEvents 触发全局登出 + reject ApiError('auth')
 *   - 网络错误区分「连不上」与「超时」；JSON 解析失败归 ApiError('server')
 */

import {getCurrentOrgId, getBaseUrl, getToken} from '../storage/secureStore';

export type ApiErrorKind = 'network' | 'auth' | 'server' | 'client';

/** 归一化 API 错误。冻结导出：轨道文本 §4.1 */
export class ApiError extends Error {
  kind: ApiErrorKind;
  status?: number;
  /** 登录锁定 423 附带的剩余秒数（来源: backend/app/routers/auth.py:163-170） */
  retryAfterSeconds?: number;

  constructor(message: string, kind: ApiErrorKind = 'client', status?: number) {
    super(message);
    this.name = 'ApiError';
    this.kind = kind;
    this.status = status;
  }

  /** 连不上服务器（ECONNREFUSED/DNS 失败类）——UI 提示检查服务器地址 */
  get isUnreachable(): boolean {
    return this.kind === 'network' && this.message === NETWORK_UNREACHABLE_MSG;
  }
}

const TIMEOUT_MS = 15_000;
const RETRYABLE_STATUS = new Set([429, 500, 502, 503, 504]);
const RETRY_BACKOFF_BASE_MS = 500;
const MAX_RETRIES = 2;

export const NETWORK_UNREACHABLE_MSG = '无法连接服务器，请检查服务器地址';
export const NETWORK_TIMEOUT_MSG = '连接超时，请稍后重试';

/* ---------------- 全局登出事件（冻结导出：轨道文本 §4.1） ---------------- */

type LogoutListener = () => void;
const logoutListeners = new Set<LogoutListener>();

/** 401 时由 request() 触发；A3 的 RootNavigator 订阅它回登录页。 */
export const authEvents = {
  onLogout(cb: LogoutListener): () => void {
    logoutListeners.add(cb);
    return () => {
      logoutListeners.delete(cb);
    };
  },
  emitLogout(): void {
    logoutListeners.forEach(cb => {
      try {
        cb();
      } catch (e) {
        // 监听器异常不阻断其他监听器
        if (__DEV__) {
          console.warn('[client] logout listener error', e);
        }
      }
    });
  },
};

/* ---------------- 配置 ---------------- */

let baseUrlOverride: string | null = null;

/** 冻结签名：configureClient(opts: { baseUrl: string }): void */
export function configureClient(opts: {baseUrl: string}): void {
  baseUrlOverride = opts.baseUrl.replace(/\/+$/, '');
}

/** 解析本次请求的 baseUrl：显式 configureClient > storage 持久值 > 默认占位 */
async function resolveBaseUrl(): Promise<string> {
  if (baseUrlOverride) {
    return baseUrlOverride;
  }
  return getBaseUrl();
}

/* ---------------- 重试等待 ---------------- */

function delay(ms: number): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, ms));
}

/* ---------------- 核心请求（冻结签名：轨道文本 §4.1） ---------------- */

interface RequestOptions {
  method?: string;
  /** 调用侧负责序列化（RN RequestInit.body 只收字符串体）；有值时默认 POST */
  body?: string;
  headers?: Record<string, string>;
  /** 默认 true：注入 Bearer；公开端点（表单填答等）传 false */
  auth?: boolean;
}

/**
 * request<T>(path, init?): Promise<T>
 *
 * init 兼容 RequestInit 形状（method/headers/body），另扩展 auth 开关；
 * path 以 /api/... 相对路径传入，自动拼接 baseUrl。
 */
export async function request<T>(
  path: string,
  init?: RequestInit & {auth?: boolean},
): Promise<T> {
  const opts: RequestOptions & {headers?: Record<string, string>} = {
    auth: true,
    ...(init as (RequestOptions & {auth?: boolean}) | undefined),
  };
  const base = await resolveBaseUrl();
  const url = `${base}${path}`;

  const headers: Record<string, string> = {...opts.headers};
  if (opts.body !== undefined) {
    headers['Content-Type'] = opts.headers?.['Content-Type'] ?? 'application/json';
  }
  if (opts.auth) {
    const token = await getToken();
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    // orgspace P4-J：统一注入 X-Org-Id 组织上下文头（storage 持久 current_org_id）。
    // 缺省/个人空间不带该头（后端语义：无头=个人空间，存量行为完全不变）；
    // 业务代码不感知——三域列表过滤、资源归属都由后端按此头裁决（00 文档 §7）。
    // 与 Bearer 同生命周期：伪造 id 后端每次请求实查成员资格，统一 404。
    const orgId = await getCurrentOrgId();
    if (orgId !== null) {
      headers['X-Org-Id'] = String(orgId);
    }
  }

  let lastError: ApiError | null = null;
  for (let attempt = 0; attempt <= MAX_RETRIES; attempt++) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
    let res: Response;
    try {
      res = await fetch(url, {
        method: opts.method ?? (opts.body !== undefined ? 'POST' : 'GET'),
        headers,
        body: opts.body as string | undefined,
        signal: controller.signal,
      });
    } catch (e) {
      clearTimeout(timer);
      const aborted =
        e instanceof Error &&
        (e.name === 'AbortError' || /abort/i.test(String(e.message)));
      // 网络/超时错误参与退避重试
      lastError = new ApiError(
        aborted ? NETWORK_TIMEOUT_MSG : NETWORK_UNREACHABLE_MSG,
        'network',
      );
      if (attempt < MAX_RETRIES) {
        await delay(RETRY_BACKOFF_BASE_MS * 2 ** attempt);
        continue;
      }
      throw lastError;
    }
    clearTimeout(timer);

    if (res.ok) {
      if (res.status === 204) {
        return undefined as T;
      }
      try {
        return (await res.json()) as T;
      } catch {
        throw new ApiError('响应解析失败', 'server', res.status);
      }
    }

    // 401：受保护端点触发全局登出事件；错误统一归 auth 类（登录凭据错也是 auth），
    // 文案取后端 detail（如「用户名或密码错误」），无 detail 用默认过期文案
    if (res.status === 401) {
      const err401 = await toApiError(res);
      err401.kind = 'auth';
      if (err401.message.startsWith('请求失败')) {
        err401.message = opts.auth ? '登录已过期，请重新登录' : '认证失败';
      }
      if (opts.auth) {
        authEvents.emitLogout();
      }
      throw err401;
    }

    const err = await toApiError(res);
    lastError = err;
    if (RETRYABLE_STATUS.has(res.status) && attempt < MAX_RETRIES) {
      await delay(RETRY_BACKOFF_BASE_MS * 2 ** attempt);
      continue;
    }
    throw err;
  }
  // 循环必经 throw，此处仅类型兜底
  throw lastError ?? new ApiError('未知错误', 'network');
}

/** 非 2xx 响应 → ApiError（提取 FastAPI detail / 登录锁定 retry_after_seconds）。 */
async function toApiError(res: Response): Promise<ApiError> {
  let detail = `请求失败（${res.status}）`;
  let extra: Record<string, unknown> = {};
  try {
    const data = await res.json();
    if (data && typeof data === 'object') {
      extra = data as Record<string, unknown>;
      const d = (data as {detail?: unknown}).detail;
      if (typeof d === 'string' && d) {
        detail = d;
      }
    }
  } catch {
    // 无 JSON 体（纯文本/空体）：保留默认文案
  }
  const kind: ApiErrorKind = res.status >= 500 ? 'server' : 'client';
  const err = new ApiError(detail, kind, res.status);
  const retryAfter = extra.retry_after_seconds;
  if (typeof retryAfter === 'number') {
    err.retryAfterSeconds = retryAfter; // 登录锁定剩余秒数（auth.py:163-170）
  }
  return err;
}
