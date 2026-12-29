// API 客户端：JWT 管理 + fetch 封装（默认 15s 超时 / 调用方可取消 / GET 幂等请求失败重试 1 次 / 统一网络错误提示）
import type {
  ApiKeyItem,
  AuditLogItem,
  BackupExportPayload,
  BackupImportPreview,
  BackupImportResult,
  DataSource,
  FileAsset,
  FileBatchDeleteResult,
  FileRefs,
  FileReplacementPreview,
  FileStats,
  Flow,
  FlowDSL,
  FlowRun,
  FlowVersionKeepSettings,
  ImportPreview,
  NotificationCleanupResult,
  NotificationList,
  RetentionCleanupResult,
  RetentionSettings,
  RowChangeThresholdSettings,
  RunDiff,
  ScheduleItem,
  FormListItem,
  FormTemplateItem,
  MarketplaceListResponse,
  TemplateDetailResponse,
  PublishTemplateResponse,
  InstallTemplateResponse,
  FormTrashItem,
  FormResponseItem,
  FormStatsResponse,
  FormUsageResponse,
  AnalyticsTrendsResponse,
  AnalyticsFieldsResponse,
  AnalyticsExportResponse,
  FormApiKeyItem,
  FormApiKeyCreated,
  WebhookConfigItem,
  FormAuditLogItem,
  ApprovalChainItem,
  ApprovalStepItem,
  ApprovalDetailItem,
  PendingApprovalItem,
  SecuritySettings,
  SessionSettings,
  ScheduleRun,
  UserRateLimitSettings,
  StatsErrorItem,
  StatsNodeFailureItem,
  DurationBucket,
  ScheduleStats,
  StatsOverview,
  StatsTrendItem,
  ApiKeyUsageItem,
  ApiKeyRunList,
  DeliveryList,
  WebhookDeliveryDetail,
  WebhookStats,
  LoginResponse,
  TotpSetup,
  UserSessionItem,
  BackupCodesOut,
  BackupCodesStatus,
  ScheduleCalendar,
  FlowStats,
  ScheduleImportResult,
} from '../types'
import type { ImportSpec, PreparedFile, PrepareRequest } from '../lib/fileImport'
import { isIOSDevice } from '../lib/mobile'
import { parseServerTime } from '../lib/time'

const TOKEN_KEY = 'datasail_token'

// API 地址解析优先级：
// 1. 桌面端（Tauri）：Rust 侧 get_api_base 命令（DATASAIL_API_BASE 环境变量 > ~/Library/Application Support 下的 config.json > 默认 http://127.0.0.1:8000）
// 2. Web 构建：VITE_API_BASE 环境变量
// 3. 默认：同源相对路径（nginx / vite dev 代理）
let apiBase = (import.meta.env.VITE_API_BASE as string | undefined) ?? ''

/** Run47：取 Tauri invoke 函数（非桌面端返回 null）。 */
function getTauriInvoke(): ((cmd: string, args?: Record<string, unknown>) => Promise<unknown>) | null {
  return (
    (window as unknown as {
      __TAURI__?: { core?: { invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> } }
    }).__TAURI__?.core?.invoke ?? null
  )
}

/**
 * Run47-A：桌面端后端自愈失败原因（ensure_backend 出错时记录）。
 * 后续网络错误提示会附带该原因，避免「只说连不上不说为什么」。
 */
let desktopBootstrapError = ''
/**
 * Run47-B：中央 API 是否走 Rust 直连通道（api_fetch）。
 * WKWebView 的原生 fetch 走 macOS 系统代理，Clash 切换节点瞬间会劫持发往
 * 127.0.0.1 的请求造成瞬态「网络连接失败」；Rust 侧 ureq 不读系统代理。
 * 仅当请求无外部取消信号时启用（带 signal 的调用方回退原生 fetch）。
 */
let desktopChannel = false

const apiReady: Promise<void> = (async () => {
  try {
    const invoke = getTauriInvoke()
    if (invoke) {
      const base = await invoke('get_api_base')
      if (typeof base === 'string' && base) apiBase = base.replace(/\/+$/, '')
      desktopChannel = true
      // 本机后端自愈：没跑就拉起 backend/.venv 并等健康检查通过（远端地址由 Rust 侧直接放行）
      try {
        await invoke('ensure_backend')
      } catch (err) {
        desktopBootstrapError = typeof err === 'string' ? err : '后端自动启动失败'
      }
    }
  } catch {
    /* 非 Tauri 环境：保持默认地址 */
  }
})()
export { apiReady }

/** 统一的网络失败文案：带上实际请求地址与自愈失败原因（Run47）。 */
function networkFailMessage(): string {
  const where = apiBase || window.location.origin
  const hint = desktopBootstrapError ? `（后端自启失败：${desktopBootstrapError}）` : ''
  return `无法连接后端 ${where}${hint}`
}

export function getApiBase(): string {
  return apiBase
}

/** Run34-B：是否运行在 Tauri 桌面端（Web 构建无 __TAURI__ 全局，返回 false） */
export function isTauri(): boolean {
  return !!(window as unknown as { __TAURI__?: { core?: unknown } }).__TAURI__?.core
}

/** Run34-B：保存后端地址到桌面端 <app_config_dir>/config.json（Rust set_api_base 命令，重启应用生效）。
 *  Web 端无 Tauri 优雅降级返回 false；桌面端校验/写盘失败抛 ApiError 携带具体原因（供 UI 红色反馈）。 */
export async function setApiBase(base: string): Promise<boolean> {
  const tauri = (
    window as unknown as {
      __TAURI__?: { core?: { invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> } }
    }
  ).__TAURI__
  if (!tauri?.core?.invoke) return false
  try {
    await tauri.core.invoke('set_api_base', { base })
    return true
  } catch (err) {
    // Tauri v2 invoke 失败：err 为 Rust 侧 Err 字符串（或包装对象）
    const msg =
      typeof err === 'string'
        ? err
        : (err as { message?: string } | undefined)?.message || '保存后端地址失败'
    throw new ApiError(0, msg, 'network')
  }
}

/** Tauri invoke 失败信息提取：err 为 Rust 侧 Err 字符串或包装对象，统一成可展示文案。 */
function invokeErrMsg(err: unknown, fallback: string): string {
  return typeof err === 'string'
    ? err
    : (err as { message?: string } | undefined)?.message || fallback
}

/** Run39-D：读取桌面端开机自启状态（Rust get_autostart 命令，tauri-plugin-autostart 的 is_enabled）。
 *  Web 端无 Tauri 优雅降级返回 null；桌面端读取失败抛 ApiError（供 UI toast）。 */
export async function getAutostart(): Promise<boolean | null> {
  const tauri = (
    window as unknown as {
      __TAURI__?: { core?: { invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> } }
    }
  ).__TAURI__
  if (!tauri?.core?.invoke) return null
  try {
    return (await tauri.core.invoke('get_autostart')) as boolean
  } catch (err) {
    throw new ApiError(0, invokeErrMsg(err, '读取开机自启状态失败'), 'network')
  }
}

/** Run39-D：设置桌面端开机自启（Rust set_autostart 命令，enable/disable 写盘后回读真实状态）。
 *  Web 端无 Tauri 优雅降级返回 null；桌面端失败抛 ApiError（供 UI toast）。 */
export async function setAutostart(enabled: boolean): Promise<boolean | null> {
  const tauri = (
    window as unknown as {
      __TAURI__?: { core?: { invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> } }
    }
  ).__TAURI__
  if (!tauri?.core?.invoke) return null
  try {
    return (await tauri.core.invoke('set_autostart', { enabled })) as boolean
  } catch (err) {
    throw new ApiError(0, invokeErrMsg(err, '切换开机自启失败'), 'network')
  }
}

/** 开放端口调用地址（跨 Web/桌面端一致）：{base}/api/open/{flowId}/{version} */
export function openApiUrl(flowId: number, version: string): string {
  return `${apiBase || window.location.origin}/api/open/${flowId}/${version}`
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}

export function setToken(token: string) {
  localStorage.setItem(TOKEN_KEY, token)
}

export function clearToken() {
  localStorage.removeItem(TOKEN_KEY)
}

/** 默认请求超时（毫秒）。按请求可用 api(path, { timeoutMs }) 覆盖；传 0 关闭超时。 */
export const DEFAULT_TIMEOUT_MS = 15000
/** GET 幂等请求失败后的重试次数（指数退避 500ms 起步；非 GET 不重试） */
const GET_RETRY_COUNT = 1
const RETRY_BASE_MS = 500

/**
 * 请求选项 = RequestInit + 增强字段：
 * - timeoutMs：超时毫秒（默认 DEFAULT_TIMEOUT_MS；0 = 不超时）
 * - signal：外部取消信号（与内部超时控制器合并，abort 后立即中断并抛原始 AbortError，不归为网络错误）
 */
export interface ApiOptions extends RequestInit {
  timeoutMs?: number
  /** Run45-D：显式 Bearer token 覆盖（默认取 localStorage 登录态；绑定临时票据等
   *  非登录态凭证经此传入，优先级高于 getToken()） */
  tokenOverride?: string
}

/** 错误分类：timeout=超时 / network=网络断 / http=服务端返回非 2xx */
export type ApiErrorKind = 'timeout' | 'network' | 'http'

// 服务端校验可能同时返回多项错误。只展示字段位置和提示，保留原响应给特定界面处理。
const FIELD_LABELS: Record<string, string> = {
  file: '文件', filename: '文件名', sheet: '工作表', encoding: '编码', import_spec: '字段映射',
  columns: '字段', source: '源列', target: '目标列', type: '类型', index: '列位置',
  name: '名称', description: '描述', start_date: '开始日期', end_date: '结束日期',
  q: '搜索词', nodes: '节点', config: '配置', params: '参数', password: '密码', username: '用户名',
}

function apiErrorMessage(status: number, detail: unknown): string {
  const fallback = status >= 500 ? `服务异常（${status}）` : `请求失败（${status}）`
  if (typeof detail === 'string') return detail.trim() || fallback
  if (Array.isArray(detail)) {
    const issues = detail.slice(0, 3).map((item) => {
      if (typeof item === 'string') return item
      if (!item || typeof item !== 'object') return ''
      const path = (Array.isArray(item.loc) ? item.loc : [])
        .filter((key: unknown) => typeof key === 'number' || (typeof key === 'string' && !['body', 'path', 'query'].includes(key)))
        .map((key: number | string) => typeof key === 'number' ? `第 ${key + 1} 项` : FIELD_LABELS[key] ?? key)
        .join(' › ')
      const message = item.type === 'missing' ? '请填写此项'
        : item.type === 'int_parsing' ? '请输入整数'
        : item.type === 'float_parsing' ? '请输入数字'
        : item.type === 'string_too_long' && Number.isSafeInteger(item.ctx?.max_length) ? `最多 ${item.ctx.max_length} 个字符`
        : typeof item.msg === 'string' ? item.msg.replace(/^Value error, /, '') : '请检查填写内容'
      return path ? `${path} · ${message}` : message
    }).filter(Boolean)
    if (issues.length) return issues.join('；') + (detail.length > 3 ? `（共 ${detail.length} 项）` : '')
  }
  if (detail && typeof detail === 'object') {
    const { message, error, msg } = detail as Record<string, unknown>
    for (const text of [message, error, msg]) if (typeof text === 'string' && text.trim()) return text
  }
  return fallback
}

/** 网络/超时/HTTP 错误统一携带友好中文 message（页面 toast.error(err.message) 即展示统一提示） */
export class ApiError extends Error {
  status: number
  kind: ApiErrorKind
  /** Run45-D：原始响应体（detail 之外的前端识别字段，如 403 2fa_required 的
   *  code/temp_token；无 body 时 undefined） */
  body?: unknown
  constructor(status: number, message: unknown, kind: ApiErrorKind = 'http') {
    super(apiErrorMessage(status, message))
    this.status = status
    this.kind = kind
  }
}

/** 可重试错误：超时 / 网络断 / 服务端 5xx（调用方主动取消与 4xx 不重试） */
function isRetryable(err: unknown): boolean {
  return err instanceof ApiError && (err.kind === 'timeout' || err.kind === 'network' || err.status >= 500)
}

/** Run47-B：把各类 Headers 形态拍平成 [k, v] 二元组（供 Rust 通道）。 */
function flattenHeaders(headers: HeadersInit | undefined): string[][] {
  if (!headers) return []
  if (headers instanceof Headers) return [...headers.entries()]
  if (Array.isArray(headers)) return headers.map(([k, v]) => [k, v])
  return Object.entries(headers as Record<string, string>)
}

/** Run47-B：base64 → 字节（Rust 通道的二进制响应体）。 */
function base64ToBytes(b64: string): Uint8Array {
  const bin = atob(b64)
  const bytes = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i)
  return bytes
}

/**
 * Run47-B：经 Rust api_fetch 直连执行单次请求并重建标准 Response。
 * 错误映射：__TIMEOUT__ → kind='timeout'；其余传输错误 → kind='network'
 * （文案带实际后端地址与自愈原因）。
 */
async function rustFetch(
  invoke: (cmd: string, args?: Record<string, unknown>) => Promise<unknown>,
  init: RequestInit,
  path: string,
  timedOutFlag: () => boolean,
  isAborted: () => boolean,
): Promise<Response> {
  try {
    const raw = await invoke('api_fetch', {
      method: init.method ?? 'GET',
      path,
      headers: flattenHeaders(init.headers),
      body: typeof init.body === 'string' ? init.body : undefined,
    })
    if (isAborted()) throw new DOMException('The operation was aborted.', 'AbortError')
    const r = raw as {
      status: number
      contentType?: string | null
      bodyText?: string | null
      bodyBase64?: string | null
    }
    // 让 Response.json()/text() 在 status 204 等空体场景保持原生行为
    if (r.status === 204 || r.status === 205 || r.status === 304) {
      return new Response(null, { status: r.status })
    }
    // 两个分支都是精确长度的新建 buffer，视图即全量数据，直接以 buffer 作 BodyInit
    const bytes = r.bodyBase64 != null ? base64ToBytes(r.bodyBase64) : new TextEncoder().encode(r.bodyText ?? '')
    const res = new Response(bytes.buffer as ArrayBuffer, {
      status: r.status,
      headers: r.contentType ? { 'Content-Type': r.contentType } : {},
    })
    return res
  } catch (err) {
    if (isAborted()) throw err
    if (timedOutFlag()) throw new ApiError(0, '请求超时，请稍后重试', 'timeout')
    const msg = typeof err === 'string' ? err : ''
    if (msg === '__TIMEOUT__') throw new ApiError(0, '请求超时，请稍后重试', 'timeout')
    if (msg === '__NETWORK__') throw new ApiError(0, networkFailMessage(), 'network')
    if (!msg.startsWith('__')) throw new ApiError(0, msg, 'http')
    throw new ApiError(0, networkFailMessage(), 'network')
  }
}

/** 单次请求：内部超时控制器与调用方取消信号合并。超时抛 kind='timeout'；网络失败抛 kind='network'。
 *  Run47-B：桌面端且无外部取消信号、body 为空或字符串（非 FormData）时走 Rust 直连。 */
async function fetchOnce(url: string, init: RequestInit, timeoutMs: number, callerSignal?: AbortSignal): Promise<Response> {
  const controller = new AbortController()
  const onCallerAbort = () => controller.abort()
  if (callerSignal) {
    if (callerSignal.aborted) controller.abort()
    else callerSignal.addEventListener('abort', onCallerAbort, { once: true })
  }
  let timedOut = false
  let timer: ReturnType<typeof setTimeout> | undefined
  if (timeoutMs > 0) {
    timer = setTimeout(() => {
      timedOut = true
      controller.abort()
    }, timeoutMs)
  }
  const isAborted = () => callerSignal?.aborted === true
  try {
    const invoke = getTauriInvoke()
    const bodyChannelSafe = init.body == null || typeof init.body === 'string'
    const path = apiBase && url.startsWith(apiBase) ? url.slice(apiBase.length) : ''
    if (desktopChannel && invoke && !callerSignal && bodyChannelSafe && path.startsWith('/')) {
      return await rustFetch(invoke, init, path, () => timedOut, isAborted)
    }
    return await fetch(url, { ...init, signal: controller.signal })
  } catch (err) {
    // 调用方主动取消：原样抛（DOMException AbortError），调用方自行处理
    if (isAborted()) throw err
    throw new ApiError(0, timedOut ? '请求超时，请稍后重试' : networkFailMessage(), timedOut ? 'timeout' : 'network')
  } finally {
    if (timer) clearTimeout(timer)
    if (callerSignal) callerSignal.removeEventListener('abort', onCallerAbort)
  }
}

export async function api<T = any>(path: string, options: ApiOptions = {}): Promise<T> {
  await apiReady
  const headers: Record<string, string> = {
    ...(options.headers as Record<string, string>),
  }
  // multipart（FormData）由浏览器自动带 boundary，不能手动设 Content-Type
  if (!(options.body instanceof FormData)) headers['Content-Type'] = 'application/json'
  // Run45-D：tokenOverride 显式凭证优先（绑定临时票据等），否则取登录态
  const tokenOverride = options.tokenOverride
  const token = tokenOverride ?? getToken()
  if (token) headers['Authorization'] = `Bearer ${token}`

  // orgspace P3-F：统一注入 X-Org-Id 组织上下文头（localStorage.current_org_id）。
  // 缺省/个人空间不带该头（后端语义：无头=个人空间，存量行为完全不变）；
  // 业务代码不感知——列表过滤、资源归属都由后端按此头裁决。
  const orgId = getCurrentOrgId()
  if (orgId != null) headers['X-Org-Id'] = String(orgId)

  const { timeoutMs = DEFAULT_TIMEOUT_MS, signal: callerSignal, ...fetchInit } = options
  const method = (fetchInit.method ?? 'GET').toUpperCase()
  // GET 幂等请求失败默认重试 1 次（指数退避 500ms 起步）；非 GET 不重试
  const maxAttempts = method === 'GET' ? GET_RETRY_COUNT + 1 : 1

  let lastErr: unknown = null
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    try {
      const res = await fetchOnce(apiBase + path, { ...fetchInit, headers }, timeoutMs, callerSignal ?? undefined)
      // Run41-A：2FA 换发/绑定接口的 401（验证码错误等）停留在登录/设置流程本身，
      // 不走「登录态失效」全局兜底（不强制清 token 跳登录页）
      if (res.status === 401 && !path.startsWith('/api/auth/login') && !path.startsWith('/api/auth/2fa')) {
        // 登录态失效（token 过期 / 账号被禁用）：清除并回到登录页
        clearToken()
        clearMe()
        // orgspace：组织上下文随登录态一起清（防串账号残留 X-Org-Id）
        clearCurrentOrgId()
        if (!window.location.hash.startsWith('#/login')) window.location.hash = '#/login'
      }
      if (!res.ok) {
        let data: unknown = null
        try {
          data = await res.json()
        } catch {
          /* ignore */
        }
        const message = data && typeof data === 'object' && 'detail' in data ? data.detail : data
        // Run45-D：错误携带原始响应体（登录页识别 403 2fa_required 的 code/temp_token）
        const err = new ApiError(res.status, message)
        err.body = data
        throw err
      }
      if (res.status === 204) return undefined as T
      try {
        return (await res.json()) as T
      } catch {
        // 响应体读取中断（网络在响应中途断开）
        throw new ApiError(0, networkFailMessage(), 'network')
      }
    } catch (err) {
      lastErr = err
      if (attempt < maxAttempts && isRetryable(err)) {
        // 指数退避：500ms * 2^(attempt-1)
        await new Promise((r) => setTimeout(r, RETRY_BASE_MS * 2 ** (attempt - 1)))
        continue
      }
      throw err
    }
  }
  throw lastErr
}

// ---------- 登录态（当前用户） ----------

const ME_KEY = 'datasail_me'

/** 登录态缓存形状：与 /api/auth/me 对齐（昵称/邮箱为 S1 设置页新增，向后兼容缺省） */
export interface MeInfo {
  id: number
  username: string
  nickname?: string | null
  email?: string | null
  is_admin: boolean
  /** 账号启用状态（后端 UserOut 恒返回；旧缓存缺失时 getMe() 兜底为 true） */
  is_active: boolean
}

export function getMe(): MeInfo | null {
  try {
    const raw = localStorage.getItem(ME_KEY)
    if (!raw) return null
    const me = JSON.parse(raw) as MeInfo
    // 旧缓存缺 is_active：按启用兜底（后端 UserOut 默认 true），避免 UI 误判
    return { ...me, is_active: me.is_active ?? true }
  } catch {
    return null
  }
}

export function setMe(me: MeInfo) {
  localStorage.setItem(ME_KEY, JSON.stringify(me))
}

export function clearMe() {
  localStorage.removeItem(ME_KEY)
}

// ---------- 组织上下文（orgspace P3-F） ----------

/** 当前组织 id 的 localStorage 键（orgspace 契约：api() 每次请求现读注入 X-Org-Id） */
const CURRENT_ORG_KEY = 'current_org_id'

/** 当前选中组织 id；null = 个人空间（不带 X-Org-Id 头，后端按个人空间裁决）。
 *  脏值/非数字一律视为个人空间（localStorage 手改不产生伪造头——后端仍会校验成员资格）。 */
export function getCurrentOrgId(): number | null {
  const raw = localStorage.getItem(CURRENT_ORG_KEY)
  if (!raw) return null
  const n = Number(raw)
  return Number.isInteger(n) && n > 0 ? n : null
}

/** 切换组织：写入后刷新页面数据（OrgSwitcher 负责 window.location.reload()，
 *  让所有已挂载页面以新上下文重新拉取；与移动端「切组织=改存储+清缓存刷新」同语义）。 */
export function setCurrentOrgId(orgId: number | null) {
  if (orgId == null) localStorage.removeItem(CURRENT_ORG_KEY)
  else localStorage.setItem(CURRENT_ORG_KEY, String(orgId))
}

/** 登出/切账号时清理组织上下文（防止 A 账号的选中组织泄漏进 B 账号的请求头） */
export function clearCurrentOrgId() {
  localStorage.removeItem(CURRENT_ORG_KEY)
}

/** O4：登录响应 TokenResponse（must_change_password=true 时前端强制引导首登改密） */
export interface TokenResponse {
  access_token: string
  token_type: string
  must_change_password: boolean
}

/** O4：强制改密标志本地缓存——登录响应写入，改密成功后清除；供设置页常驻横幅（刷新后仍恢复） */
const MUST_CHANGE_PASSWORD_KEY = 'datasail_must_change_password'
export function getMustChangePassword(): boolean {
  return localStorage.getItem(MUST_CHANGE_PASSWORD_KEY) === '1'
}
export function setMustChangePassword(v: boolean) {
  if (v) localStorage.setItem(MUST_CHANGE_PASSWORD_KEY, '1')
  else localStorage.removeItem(MUST_CHANGE_PASSWORD_KEY)
}

/** 资料更新后通知顶栏 UserChip 等消费方重新拉取 /api/auth/me（设置页保存后即时刷新） */
export const ME_UPDATED_EVENT = 'datasail:me-updated'
export function notifyMeUpdated() {
  window.dispatchEvent(new Event(ME_UPDATED_EVENT))
}

export const authApi = {
  login: (username: string, password: string) =>
    api<LoginResponse>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
  /** Run41-A：2FA 换发——临时票据 + 验证码 → 正式 token（成功后与 login 响应同构） */
  verify2fa: (temp_token: string, code: string) =>
    api<LoginResponse>('/api/auth/2fa/verify', {
      method: 'POST',
      body: JSON.stringify({ temp_token, code }),
    }),
  /** Run41-A：2FA 绑定第一步——生成 secret + otpauth URI（secret 仅此一次返回）。
   *  Run45-D：token 可选——强制 2FA 拦截后的绑定临时票据（未登录态）经此传入 */
  setup2fa: (token?: string) =>
    api<TotpSetup>('/api/auth/2fa/setup', { method: 'POST', tokenOverride: token }),
  /** Run41-A：2FA 绑定第二步——验证码确认后生效（token 可选，同 setup2fa） */
  enable2fa: (code: string, token?: string) =>
    api<{ ok: boolean }>('/api/auth/2fa/enable', {
      method: 'POST',
      body: JSON.stringify({ code }),
      tokenOverride: token,
    }),
  /** Run41-A：2FA 解绑——需验证当前验证码 */
  disable2fa: (code: string) =>
    api<{ ok: boolean }>('/api/auth/2fa/disable', {
      method: 'POST',
      body: JSON.stringify({ code }),
    }),
  /** Run42-B：恢复码状态——只给数量与是否生成过（哈希不可逆，明文不可再查） */
  backupCodesStatus: () => api<BackupCodesStatus>('/api/auth/2fa/backup-codes'),
  /** Run42-B：生成一次性恢复码——8 个明文码仅此一次返回；重新生成会作废旧码 */
  generateBackupCodes: () =>
    api<BackupCodesOut>('/api/auth/2fa/backup-codes', { method: 'POST' }),
  /** Run41-A：我的活跃会话（含当前设备标记） */
  sessions: () => api<UserSessionItem[]>('/api/auth/sessions'),
  /** Run41-A：下线本人指定设备（删会话行，该设备 token 立即失效） */
  revokeSession: (id: number) =>
    api<{ ok: boolean }>(`/api/auth/sessions/${id}/revoke`, { method: 'POST' }),
  me: () =>
    api<{
      id: number
      username: string
      nickname: string | null
      email: string | null
      is_admin: boolean
      is_active: boolean
      totp_enabled: boolean
      /** Run45-D 强制 2FA 策略状态（设置页安全区提示条数据源） */
      require_2fa: boolean
      /** Run46-D 密码复杂度策略（改密页/建号表单动态提示数据源） */
      password_min_length: number
      password_require_complex: boolean
    }>('/api/auth/me'),
  /** 首次启动判断：系统尚无任何用户（登录页据此仅在首启时提示默认账号） */
  firstRun: () => api<{ first_run: boolean }>('/api/auth/first-run'),
  /** 登出留痕（尽力而为：失败不影响前端清理本地登录态） */
  logout: () => api('/api/auth/logout', { method: 'POST' }),
}

/** S1 设置页：当前用户修改个人资料 / 修改密码（仅能改自己） */
export const meApi = {
  update: (body: { nickname?: string | null; email?: string | null }) =>
    api<{ id: number; username: string; nickname: string | null; email: string | null; is_admin: boolean; is_active: boolean }>('/api/me', {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  changePassword: (old_password: string, new_password: string) =>
    api<{ ok: boolean }>('/api/me/password', {
      method: 'POST',
      body: JSON.stringify({ old_password, new_password }),
    }),
  /** Run41-F 通知按流程订阅：当前用户的 flow_id 数组（空数组 = 兼容语义全收） */
  getNotifySubscriptions: () => api<{ flow_ids: number[] }>('/api/me/notify-subscriptions'),
  setNotifySubscriptions: (flow_ids: number[]) =>
    api<{ flow_ids: number[] }>('/api/me/notify-subscriptions', {
      method: 'PUT',
      body: JSON.stringify({ flow_ids }),
    }),
  /** Run52-E 通知免打扰时段：起止分钟数（一天内 [0,1439]，null = 关闭；start>end = 跨午夜） */
  getNotifyPreferences: () =>
    api<{ quiet_start_min: number | null; quiet_end_min: number | null }>('/api/me/notify-preferences'),
  setNotifyPreferences: (body: { quiet_start_min: number | null; quiet_end_min: number | null }) =>
    api<{ quiet_start_min: number | null; quiet_end_min: number | null }>('/api/me/notify-preferences', {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
}

/** J1 全量备份/恢复：设置页数据导出导入（导出仅含密码密文，无 API Key/用户密码明文） */
export const backupApi = {
  /** 导出全量备份（流程+版本历史/数据源/定时任务/偏好），返回 JSON 由前端下载为文件 */
  export: () => api<BackupExportPayload>('/api/backup/export', { method: 'POST', timeoutMs: 0 }),
  /** dry_run 预览：校验备份文件并返回「将新建 X 流程 / Y 数据源」+ 名称冲突清单（不落库） */
  preview: (data: unknown) =>
    api<BackupImportPreview>('/api/backup/import', {
      method: 'POST',
      body: JSON.stringify({ data, dry_run: true, mode: 'error' }),
      timeoutMs: 0,
    }),
  /** 正式导入：mode=error 名称冲突报 409 / mode=overwrite 覆盖同名资源 */
  import: (data: unknown, mode: 'error' | 'overwrite' = 'error') =>
    api<BackupImportResult>('/api/backup/import', {
      method: 'POST',
      body: JSON.stringify({ data, dry_run: false, mode }),
      timeoutMs: 0,
    }),
}

/** Run22-B：数据保留策略（设置页「数据保留」区块，仅管理员可见） */
export const settingsApi = {
  /** 当前生效的保留策略（含回落默认：audit 90 / runs、notifications 0） */
  getRetention: () => api<RetentionSettings>('/api/settings/retention'),
  /** 部分更新保留天数（只提交出现的键）；0 = 不清理 */
  updateRetention: (body: Partial<RetentionSettings>) =>
    api<RetentionSettings>('/api/settings/retention', {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  /** 立即按当前策略清理三类历史数据，返回各项删除数量 */
  cleanup: () =>
    api<RetentionCleanupResult>('/api/settings/retention/cleanup', { method: 'POST' }),
  /** Run47-D：当前生效的流程版本保留数（仅管理员；默认 50，最小 10） */
  getFlowVersionKeep: () => api<FlowVersionKeepSettings>('/api/settings/flow-version-keep'),
  /** 更新流程版本保留数（低于 10 后端 422 不落库；下次发布/回滚发布即生效） */
  updateFlowVersionKeep: (count: number) =>
    api<FlowVersionKeepSettings>('/api/settings/flow-version-keep', {
      method: 'PUT',
      body: JSON.stringify({ flow_version_keep_count: count }),
    }),
  /** Run28-D：当前生效的登录会话时长（分钟；仅管理员，含回落默认 1440） */
  getSession: () => api<SessionSettings>('/api/settings/session'),
  /** 更新登录会话时长（值域白名单 [15,60,480,1440,10080]；非法值后端回退不落库） */
  updateSession: (minutes: number) =>
    api<SessionSettings>('/api/settings/session', {
      method: 'PUT',
      body: JSON.stringify({ session_ttl_minutes: minutes }),
    }),
  /** Run29-A：当前生效的登录失败锁定阈值（仅管理员；默认 5 次 / 10 分钟） */
  getSecurity: () => api<SecuritySettings>('/api/settings/security'),
  /** 更新登录失败锁定阈值（部分更新；值域白名单校验，非法值后端回退不落库） */
  updateSecurity: (values: Partial<SecuritySettings>) =>
    api<SecuritySettings>('/api/settings/security', {
      method: 'PUT',
      body: JSON.stringify(values),
    }),
  /** Run41-C：当前生效的开放端口用户维度限流阈值（次/分钟；仅管理员，默认 60） */
  getUserRateLimit: () => api<UserRateLimitSettings>('/api/settings/user-rate-limit'),
  /** 更新开放端口用户限流（值域 [1,10000]；非法值 422 由后端拦截不落库） */
  updateUserRateLimit: (value: number) =>
    api<UserRateLimitSettings>('/api/settings/user-rate-limit', {
      method: 'PUT',
      body: JSON.stringify({ user_rate_limit_per_minute: value }),
    }),
  /** Run41-E：当前生效的行数差异告警阈值（%；仅管理员；默认 50，0 = 关闭） */
  getRowChangeThreshold: () => api<RowChangeThresholdSettings>('/api/settings/row-change-threshold'),
  /** 更新行数差异告警阈值（0 = 关闭差异告警；负数后端 422） */
  updateRowChangeThreshold: (percent: number) =>
    api<RowChangeThresholdSettings>('/api/settings/row-change-threshold', {
      method: 'PUT',
      body: JSON.stringify({ row_change_threshold_percent: percent }),
    }),
}

export const usersApi = {
  list: () =>
    api<
      {
        id: number
        username: string
        is_admin: boolean
        is_active: boolean
        created_at: string | null
        /** W2 用户零登录追踪：null = 从未登录 */
        last_login_at: string | null
        /** Run30-D 最后登录来源 IP：null = 从未登录 */
        last_login_ip: string | null
        /** Run41-A 两步验证：是否已启用（管理员列表据此显示 2FA 徽标与重置入口） */
        totp_enabled: boolean
      }[]
    >('/api/users'),
  create: (body: { username: string; password: string; is_admin?: boolean }) =>
    api('/api/users', { method: 'POST', body: JSON.stringify(body) }),
  patch: (id: number, body: { password?: string; is_admin?: boolean; is_active?: boolean }) =>
    api(`/api/users/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  /** Run30-A 删除用户：级联删除其流程/数据源/API Key/定时任务/分享/测试用例（运行历史与审计日志保留） */
  remove: (id: number) => api(`/api/users/${id}`, { method: 'DELETE' }),
  /** Run23-D 批量启停：{updated, skipped}（skipped 逐条注明 not_found / self_lock 原因） */
  batchDisable: (ids: number[]) =>
    api<{ updated: number; skipped: { id: number; reason: string }[] }>('/api/users/batch-disable', {
      method: 'POST',
      body: JSON.stringify({ ids }),
    }),
  batchEnable: (ids: number[]) =>
    api<{ updated: number; skipped: { id: number; reason: string }[] }>('/api/users/batch-enable', {
      method: 'POST',
      body: JSON.stringify({ ids }),
    }),
  /** Run36-A 管理员强制下线：目标用户全部登录会话立即失效（token_version+1，旧 token 下次请求 401） */
  revokeSessions: (id: number) =>
    api<{ ok: boolean; token_version: number }>(`/api/users/${id}/revoke-sessions`, {
      method: 'POST',
    }),
  /** Run42-A 管理员重置两步验证：清除目标用户 TOTP + 清空其全部会话（幂等，恢复单步登录） */
  reset2fa: (id: number) =>
    api<{ ok: boolean; was_enabled: boolean }>(`/api/users/${id}/reset-2fa`, {
      method: 'POST',
    }),
  /** Run50-C 资产移交预览：源用户可移交资产计数（弹窗打开时展示；与 transfer 响应同口径） */
  assets: (id: number) =>
    api<{ user_id: number; username: string; counts: import('../types').UserAssetCounts }>(
      `/api/users/${id}/assets`
    ),
  /** Run50-C 用户资产移交（仅管理员）：源用户全部资产（流程/数据源/Key/文件/分享/调度…）转给目标用户 */
  transfer: (id: number, targetUserId: number) =>
    api<import('../types').UserTransferResult>(`/api/users/${id}/transfer`, {
      method: 'POST',
      body: JSON.stringify({ target_user_id: targetUserId }),
    }),
  /** Run43-D 批量导入（仅管理员）：rows JSON 数组（前端负责 CSV 解析），逐行独立校验、
   *  单行失败不阻断整批；password 缺省由服务端生成随机串，明文仅本响应返回一次 */
  batchImport: (rows: { username: string; password?: string; nickname?: string; is_admin?: boolean; is_active?: boolean }[]) =>
    api<import('../types').BatchImportResult>('/api/users/batch-import', {
      method: 'POST',
      body: JSON.stringify({ rows }),
    }),
  /** Run46-B 用户列表导出（CSV，仅管理员；账号盘点/审计）。沿用当前筛选态
   * （keyword/role/status 与列表页前端筛选链同口径，不传=全量），返回原始
   * Response 供 blob 下载；文件名为 users_YYYYMMDD_HHMMSS.csv（UTF-8 BOM，Excel 直接打开） */
  exportCsv: async (params: { keyword?: string; role?: string; status?: string }) => {
    await apiReady
    const qs = new URLSearchParams()
    if (params.keyword) qs.set('keyword', params.keyword)
    if (params.role) qs.set('role', params.role)
    if (params.status) qs.set('status', params.status)
    const q = qs.toString()
    const headers: Record<string, string> = {}
    const token = getToken()
    if (token) headers['Authorization'] = `Bearer ${token}`
    const res = await fetch(`${apiBase}/api/users/export${q ? `?${q}` : ''}`, { headers })
    if (!res.ok) {
      let detail = res.statusText
      try {
        detail = (await res.json()).detail || detail
      } catch {
        /* ignore */
      }
      throw new ApiError(res.status, detail)
    }
    return res
  },
}

// 独立部署时可能先更新前端。只有旧端点不存在或把静态路径当作编号解析时才回退。
async function withListFallback<T>(path: string, legacy: () => Promise<T>): Promise<T> {
  try {
    return await api<T>(path)
  } catch (err) {
    if (err instanceof ApiError && [404, 405, 422].includes(err.status)) return legacy()
    throw err
  }
}

export const dataSourceApi = {
  summary: () => withListFallback('/api/datasources/summary', async () => {
    const all = await api<DataSource[]>('/api/datasources')
    return { total: all.length, failed: all.filter(row => row.last_test_ok === false).length }
  }),
  list: () => api<DataSource[]>('/api/datasources'),
  create: (body: any) => api('/api/datasources', { method: 'POST', body: JSON.stringify(body) }),
  patch: (id: number, body: any) => api(`/api/datasources/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  remove: (id: number) => api(`/api/datasources/${id}`, { method: 'DELETE' }),
  /** Run31-F：复制数据源（快速克隆）——全量非敏感配置复制、密码留空待重填；name 可选覆盖（缺省自动加「（副本）」后缀） */
  duplicate: (id: number, body?: { name?: string }) =>
    api<DataSource>(`/api/datasources/${id}/duplicate`, { method: 'POST', body: JSON.stringify(body ?? {}) }),
  /** Run24-D：批量删除——后端逐条校验归属（越权/不存在跳过），{deleted, skipped} 精确反馈 */
  batchDelete: (ids: number[]) => api<{ deleted: number; skipped: { id: number; reason: string }[] }>('/api/datasources/batch-delete', { method: 'POST', body: JSON.stringify({ ids }) }),
  test: (id: number) => api(`/api/datasources/${id}/test`, { method: 'POST' }),
  /** Run42-D：最近 N 次测试历史（倒序；默认 20，上限 100）——时间/结果/失败错误摘要/来源 IP */
  testHistory: (id: number, limit = 20) => api<import('../types').DataSourceTestLog[]>(`/api/datasources/${id}/test-history?limit=${limit}`),
  /** B3：删除前查询引用该数据源的流程（后端扫描 flows.dsl 的 datasource_id） */
  refs: (id: number) => api<{ total: number; flows: { id: number; name: string }[] }>(`/api/datasources/${id}/refs`),
  referencingFlows: (id: number) => api<{ id: number; name: string }[]>(`/api/datasources/${id}/flows`),
  tables: (id: number) =>
    api<{ tables: import('../types').TableSchema[]; mask_fields?: string[] }>(`/api/datasources/${id}/tables`),
  /** Run52-B：表数据预览（前 limit 行 + 总行数；纯查询不落运行历史）；Run53-D：keyword 可选全列 LIKE 过滤（%/_/\\ 转义按字面量） */
  previewTable: (id: number, table: string, limit = 50, keyword?: string) => {
    const qs = new URLSearchParams({ limit: String(limit) })
    if (keyword) qs.set('keyword', keyword)
    return api<import('../types').TablePreview>(
      `/api/datasources/${id}/tables/${encodeURIComponent(table)}/preview?${qs}`,
    )
  },
  /** Run52-A：SQL 执行计划 EXPLAIN——sqlite QUERY PLAN / pg / mysql 原生计划；mssql 与非法 SQL 422；不落运行历史 */
  explain: (id: number, body: { sql: string; limit?: number }) =>
    api<{ columns: string[]; rows: unknown[][] }>(`/api/datasources/${id}/explain`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  // ---------- Run58-A 数据源定义导出 / 导入 JSON（迁移完整性——密码密文不随包） ----------
  /** 导出数据源定义 JSON（datasources.json）——连接参数全量，密码/密文绝不随包，password_configured 仅记「有没有」 */
  exportDatasources: async () => {
    const res = await fetch(`${getApiBase()}/api/datasources/export`, {
      headers: getToken() ? { Authorization: `Bearer ${getToken()}` } : {},
    })
    if (!res.ok) {
      let detail = res.statusText
      try {
        detail = (await res.json()).detail || detail
      } catch {
        /* ignore */
      }
      throw new ApiError(res.status, detail)
    }
    const blob = await res.blob()
    await downloadFileCompat(blob, 'datasources.json')
  },
  /** 导入数据源定义 JSON（接受 export 形状或 {datasources:[...]}）：逐条重建、名称冲突加「（导入）」后缀、密码不落库 */
  importDatasources: (payload: unknown) =>
    api<{ imported: number; skipped: { name: string; reason: string }[]; warnings: { name: string; reason: string }[] }>(
      '/api/datasources/import',
      { method: 'POST', body: JSON.stringify(payload) },
    ),
}

type FileListOptions = { keyword?: string; sort?: 'filename' | 'created_at' | 'size'; order?: 'asc' | 'desc' }
function fileListParams(params?: FileListOptions) {
  const qs = new URLSearchParams()
  if (params?.keyword) qs.set('keyword', params.keyword)
  if (params?.sort) qs.set('sort', params.sort)
  if (params?.order) qs.set('order', params.order)
  return qs
}

/** Run 13：Excel/CSV 文件资产（excel_source 节点数据来源） */
export const filesApi = {
  upload: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return api<FileAsset>('/api/files', {
      method: 'POST',
      body: fd,
    })
  },
  preview: (id: number, sheet = '', hasHeader = true, encoding = 'auto') =>
    api<{ schema: { name: string; type: string }[]; records: any[]; total: number }>(
      `/api/files/${id}/preview?rows=5&sheet=${encodeURIComponent(sheet)}&has_header=${hasHeader}&encoding=${encodeURIComponent(encoding)}`
    ),
  prepare: (
    id: number,
    body: PrepareRequest,
    signal?: AbortSignal,
  ) =>
    api<PreparedFile>(`/api/files/${id}/prepare`, {
      method: 'POST',
      body: JSON.stringify(body),
      timeoutMs: 60000,
      signal,
    }),
  downloadIssues: async (id: number, body: Pick<PrepareRequest, 'sheet' | 'encoding' | 'issue_filter'> & { import_spec: ImportSpec }, signal?: AbortSignal) => {
    await apiReady
    if (signal?.aborted) return
    const token = getToken()
    const org = getCurrentOrgId()
    const url = `${getApiBase()}/api/files/${id}/issues.csv`
    const init: RequestInit = {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(org != null ? { 'X-Org-Id': String(org) } : {}),
      },
      body: JSON.stringify(body),
    }
    // 下载的取消信号和超时要覆盖响应体，不能在收到响应头时提前解除。
    const controller = new AbortController()
    const abort = () => controller.abort()
    signal?.addEventListener('abort', abort, { once: true })
    const timeoutMs = 60000
    const timer = setTimeout(abort, timeoutMs)
    let blob: Blob
    try {
      // 与 fetchOnce 保持一致，桌面端无外部取消信号时沿用 Rust 直连。
      const res = desktopChannel && !signal
        ? await fetchOnce(url, init, timeoutMs)
        : await fetch(url, { ...init, signal: controller.signal })
      if (!res.ok) {
        const error = await res.json().catch(() => null)
        throw new ApiError(res.status, error?.detail || '下载问题清单失败')
      }
      blob = await res.blob()
      // 桌面直连可能在计时器结束后才一次性返回已缓冲的响应。
      if (controller.signal.aborted) throw new DOMException('Aborted', 'AbortError')
    } catch (err) {
      if (signal?.aborted) return
      if (controller.signal.aborted) throw new ApiError(0, '请求超时，请稍后重试', 'timeout')
      if (err instanceof ApiError) throw err
      throw new ApiError(0, networkFailMessage(), 'network')
    } finally {
      clearTimeout(timer)
      signal?.removeEventListener('abort', abort)
    }
    if (signal?.aborted || token !== getToken() || org !== getCurrentOrgId()) return
    await downloadFileCompat(blob, `问题清单-${id}.csv`)
  },
  list: (params?: FileListOptions & { includeRefs?: boolean }) => {
    const qs = fileListParams(params)
    if (params?.includeRefs === false) qs.set('include_refs', 'false')
    const q = qs.toString()
    return api<FileAsset[]>(`/api/files${q ? `?${q}` : ''}`)
  },
  inventory: async (params: FileListOptions) => {
    const qs = fileListParams(params)
    qs.set('include_stats', 'true')
    const result = await api<{ items: FileAsset[]; stats: FileStats } | FileAsset[]>(`/api/files?${qs}`)
    // 兼容仍将列表和统计分开返回的旧服务器。
    return Array.isArray(result) ? { items: result, stats: await api<FileStats>('/api/files/stats') } : result
  },
  /** total 按直接引用的流程去重，其他可见影响由新服务端在 impact 中返回。 */
  refs: (id: number, signal?: AbortSignal) => api<FileRefs>(`/api/files/${id}/refs`, { signal }),
  /** O5：force=true 为弹窗显式确认后的强制删除（有引用时默认 409 拦截） */
  remove: (id: number, force = false, expectedRevision?: string) => {
    const params = new URLSearchParams()
    if (force) params.set('force', 'true')
    if (expectedRevision) params.set('expected_revision', expectedRevision)
    const query = params.toString()
    return api(`/api/files/${id}${query ? `?${query}` : ''}`, { method: 'DELETE' })
  },
  /** Run50-B：重命名（扩展名须与原文件一致，后端 422 拦截；允许重名、前端提示） */
  rename: (id: number, filename: string) =>
    api<FileAsset>(`/api/files/${id}`, { method: 'PATCH', body: JSON.stringify({ filename }) }),
  replacementPreview: (id: number, file: File, signal?: AbortSignal) => {
    const fd = new FormData()
    fd.append('file', file)
    return api<FileReplacementPreview>(`/api/files/${id}/replacement-preview`, {
      method: 'POST', body: fd, signal, timeoutMs: 60000,
    })
  },
  replace: (id: number, file: File, expectedRevision: string) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('expected_revision', expectedRevision)
    return api<FileAsset>(`/api/files/${id}/replace`, { method: 'POST', body: fd, timeoutMs: 60000 })
  },
  /** Run48-E：存储统计（文件数 / 总占用 / 无引用数；归属隔离：普通用户仅自己的文件） */
  stats: () => api<FileStats>('/api/files/stats'),
  /** Run48-E：批量清理无引用文件（管理员传 allUsers=true 清全量；无孤儿幂等返回 deleted=0） */
  cleanupOrphans: (allUsers = false) =>
    api<{ deleted: number }>(`/api/files/cleanup-orphans${allUsers ? '?all_users=true' : ''}`, { method: 'POST' }),
  /** Run51-D：批量删除（ids 数组非空 ≤100；逐条归属/引用检查，被引用或他人文件跳过并在 details 报告；force 同单删语义） */
  batchDelete: (ids: number[], force = false) =>
    api<FileBatchDeleteResult>('/api/files/batch-delete', {
      method: 'POST',
      body: JSON.stringify({ ids, force }),
    }),
  /** Run53-B：单文件下载——带鉴权 fetch 拿 blob，浏览器保存原始上传名；失败抛 ApiError */
  download: async (id: number, filename: string) => {
    const res = await fetch(`${getApiBase()}/api/files/${id}/download`, {
      headers: getToken() ? { Authorization: `Bearer ${getToken()}` } : {},
    })
    if (!res.ok) {
      let detail = res.statusText
      try {
        detail = (await res.json()).detail || detail
      } catch {
        /* ignore */
      }
      throw new ApiError(res.status, detail)
    }
    await downloadFileCompat(await res.blob(), filename)
  },
  /** Run53-B：批量 zip 下载——POST ids → zip blob 触发浏览器下载；count/skipped 走响应头（body 是二进制没法带 JSON） */
  batchDownload: async (ids: number[]) => {
    const res = await fetch(`${getApiBase()}/api/files/batch-download`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(getToken() ? { Authorization: `Bearer ${getToken()}` } : {}),
      },
      body: JSON.stringify({ ids }),
    })
    if (!res.ok) {
      let detail = res.statusText
      try {
        detail = (await res.json()).detail || detail
      } catch {
        /* ignore */
      }
      throw new ApiError(res.status, detail)
    }
    const blob = await res.blob()
    const count = Number(res.headers.get('x-download-count') ?? 0)
    const skipped = Number(res.headers.get('x-download-skipped') ?? 0)
    await downloadFileCompat(blob, `files-${count}.zip`)
    return { count, skipped }
  },
}

/** 触发浏览器保存 Blob（createObjectURL + 临时 <a>，用完即 revoke；flowApi.download 同款） */
export function triggerBlobDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

/**
 * M4 全站统一下载入口（下载兼容层，轨道 §四契约 / 架构 §P4 iOS 分级策略）：
 * - 非 iOS：走现有 triggerBlobDownload 原路径（a[download]），行为与 main 完全一致；
 * - iOS Safari 对 blob+a[download] 兼容差（打开新标签而非弹保存框）：
 *   Web Share Level 2 可用时弹系统分享面板（可存到「文件」App / 转发），否则兜底 window.open 新标签。
 * - 失败抛错由调用方 toast；分享面板点「取消」（AbortError）视为用户主动放弃，不报错。
 * 注意：分享面板持有 file 引用期间不能 revoke objectURL，兜底路径同样交由浏览器会话结束回收。
 */
export async function downloadFileCompat(blob: Blob, filename: string): Promise<void> {
  if (!isIOSDevice()) {
    triggerBlobDownload(blob, filename)
    return
  }
  const file = new File([blob], filename, { type: blob.type || 'application/octet-stream' })
  let canShare = false
  try {
    canShare = typeof navigator.canShare === 'function' && navigator.canShare({ files: [file] })
  } catch {
    canShare=false // 个别实现 canShare 抛错时按不支持处理
  }
  if (canShare) {
    try {
      await navigator.share({ files: [file] })
      return
    } catch (err) {
      // 用户在分享面板点「取消」不是错误（AbortError）；其余异常继续走兜底而不是让下载直接失败
      if ((err as DOMException)?.name === 'AbortError') return
    }
  }
  window.open(URL.createObjectURL(blob), '_blank')
}

/** E4：AI 辅助生成流程（自然语言 → DSL，OpenAI 兼容接口；未配置时后端 501） */
export const aiApi = {
  /** 可用性探测：无 Key 时 enabled=false，前端据此隐藏「AI 生成」按钮 */
  status: () => api<{ enabled: boolean; model: string | null; reason: string | null }>('/api/ai/status'),
  generateFlow: (prompt: string, flow_name?: string) =>
    api<{
      flow_dsl: FlowDSL
      nodes_summary: { name: string; type: string; label: string }[]
      edges_count: number
      warnings?: string[] | null
    }>('/api/ai/generate-flow', {
      method: 'POST',
      body: JSON.stringify({ prompt, flow_name }),
    }),
  /** K2：试运行失败一键归因——当前画布 DSL + 错误原文（可带节点）→ 原因分析 + 修复建议 */
  explainError: (body: { flow_dsl: FlowDSL; error: string; node_id?: string }) =>
    api<{ analysis: string; suggestions: string[]; node_id?: string | null }>('/api/ai/explain-error', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  /** Run40-B：AI 运行调优建议——最近 N 次运行历史 → 慢节点/可加缓存/索引建议（无 Key 503；无历史返回可解释空结果） */
  optimizeSuggest: (body: { flow_id: number; version?: string }) =>
    api<{
      analysis: string
      suggestions: { text: string; node_id?: string | null }[]
      node_ids: string[]
      runs_analyzed: number
    }>('/api/ai/optimize-suggest', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
}

/** P10-1：AI 生成表单（自然语言 → 表单 definition；复用 /api/ai/status 探测可用性） */
export interface FormAiFieldsSummary {
  type: string
  label: string
}

export const formAiApi = {
  aiGenerateForm: (
    prompt: string,
    title?: string,
  ) =>
    api<{
      definition: {
        description?: string
        fields: Record<string, any>[]
        layout: Record<string, any>
      }
      fields_summary: FormAiFieldsSummary[]
      warnings?: string[] | null
    }>('/api/forms/ai/generate', {
      method: 'POST',
      body: JSON.stringify({ prompt, form_title: title }),
    }),

  /** P10-3：按表单主题推荐字段；existing_fields 传编辑器已有字段（同 label 后端不再推荐）。
   * degraded=true 表示 LLM 失败后的友好降级（suggested_fields 为空）。 */
  suggestFields: (topic: string, existingFields?: { type: string; label: string }[]) =>
    api<FormAiSuggestResponse>('/api/forms/ai/suggest-fields', {
      method: 'POST',
      body: JSON.stringify({
        topic,
        existing_fields: (existingFields || []).map((f) => ({ type: f.type, label: f.label })),
      }),
    }),
}

/** P10-3：智能推荐字段（按主题推荐；degraded=true 表示 LLM 失败后的友好降级） */
export interface FormAiSuggestedField {
  type: string
  label: string
  required: boolean
  reason?: string
  config?: Record<string, any>
}

export interface FormAiSuggestResponse {
  suggested_fields: FormAiSuggestedField[]
  tips?: string | null
  degraded: boolean
}

export type FlowChoice = Pick<Flow, 'id' | 'name'> &
  Partial<Pick<Flow, 'updated_at' | 'current_version' | 'tags' | 'description'>>

type EditorState = {
  flow: Flow
  dsl: FlowDSL
  draft_revision?: string
  can_write?: boolean
  versions: { version: string; created_at: string | null; note?: string | null }[]
}

export type VersionOptions = {
  current_version: string
  versions: EditorState['versions']
  can_bind?: boolean
}

export type VersionCall = {
  version: string
  total: number
  successful: number
  last_at: string
  last_id: number
  status: string
  duration_ms: number
  row_count: number
}

export type PublishPlan = {
  current_version: string | null
  next_version: string
  source_version: string | null
  keep_count: number
  protected_versions: { version: string; reasons: string[] }[]
  trim_versions: string[]
  trim_calls?: VersionCall[] | null
  changes: {
    added: string[]
    removed: string[]
    modified: string[]
    edges_added: number
    edges_removed: number
    edges_modified: number
    outputs_added: string[]
    outputs_removed: string[]
    outputs_dynamic: boolean
  }
  schedules: { id: number; name: string; version: string; enabled: boolean }[]
  downstream_schedules: { id: number; name: string; enabled: boolean }[]
  share_active: boolean
  webhook_enabled: boolean
  open_disabled: boolean
  archived: boolean
  subflows: { node_id: string; label: string; target_version: string | null }[]
  plan_revision: string
}

export const flowApi = {
  versionUsage: (id: number, days: number) =>
    api<VersionCall[]>(`/api/flows/${id}/version-usage?days=${days}`),
  versionOptions: async (id: number): Promise<VersionOptions> => {
    let data: VersionOptions
    try {
      data = await api<VersionOptions>(`/api/flows/${id}/version-options`)
    } catch (err) {
      if (!(err instanceof ApiError) || err.status !== 404) throw err
      // 旧服务仍可选定时任务版本，未声明 can_bind 时禁用子流程固定版本。
      const [flow, versions] = await Promise.all([
        api<Flow>(`/api/flows/${id}`), api<EditorState['versions']>(`/api/flows/${id}/versions`),
      ])
      data = { current_version: flow.current_version, versions }
    }
    data.versions.sort((a, b) => b.version.localeCompare(a.version, 'en', { numeric: true }))
    return data
  },
  editor: async (id: number): Promise<EditorState> => {
    try {
      return await api<EditorState>(`/api/flows/${id}/editor`)
    } catch (err) {
      if (!(err instanceof ApiError) || err.status !== 404) throw err
      // 连接旧版独立后端时沿用原接口。
      const flow = await api<Flow>(`/api/flows/${id}`)
      const [dsl, versions] = await Promise.all([
        api<FlowDSL>(`/api/flows/${id}/dsl`),
        api<EditorState['versions']>(`/api/flows/${id}/versions`),
      ])
      return { flow, dsl, versions }
    }
  },
  choices: (search = false) => withListFallback(
    `/api/flows/choices${search ? '?search=true' : ''}`, () => api<FlowChoice[]>('/api/flows'),
  ),
  /** H6：trash=1 拉回收站（软删除，deleted_at 倒序）；Run31-D：tag 可传单个或多个（后端多值 AND） */
  list: (archived = false, trash = false, tag?: string | string[]) => {
    const p = new URLSearchParams()
    if (trash) p.set('trash', '1')
    else if (archived) p.set('archived', 'true')
    if (tag) (Array.isArray(tag) ? tag : [tag]).forEach((t) => p.append('tag', t))
    const qs = p.toString()
    return api<Flow[]>(`/api/flows${qs ? `?${qs}` : ''}`)
  },
  create: (body: any) => api<Flow>('/api/flows', { method: 'POST', body: JSON.stringify(body) }),
  get: (id: number) => api<Flow>(`/api/flows/${id}`),
  getDsl: (id: number) => api<FlowDSL>(`/api/flows/${id}/dsl`),
  /** Run44-D：流程级运行统计（次数/成功率/平均耗时/最近 N 次状态）；source 过滤可选 */
  stats: (id: number, source?: string, recent = 10) => {
    const p = new URLSearchParams({ recent: String(recent) })
    if (source) p.set('source', source)
    return api<FlowStats>(`/api/flows/${id}/stats?${p.toString()}`)
  },
  /** B5 子流程引用黑名单：引用这些流程会构成环（含自身），属性面板下拉禁用 */
  subflowExclude: (id: number) => api<{ excluded: number[] }>(`/api/flows/${id}/subflow-exclude`),
  update: (id: number, body: any) => api<Flow & { draft_revision?: string }>(`/api/flows/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  patch: (id: number, body: any) => api<Flow>(`/api/flows/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  /** F9：星标收藏 / 取消收藏（列表置顶） */
  star: (id: number, starred: boolean) => api<Flow>(`/api/flows/${id}/star`, { method: 'PATCH', body: JSON.stringify({ starred }) }),
  /** H6：删除 = 移入回收站（软删除，可恢复） */
  remove: (id: number) => api(`/api/flows/${id}`, { method: 'DELETE' }),
  /** H6：回收站恢复（清空 deleted_at，原样可用） */
  restore: (id: number) => api<Flow>(`/api/flows/${id}/restore`, { method: 'POST' }),
  /** H6：彻底删除（仅回收站内，级联清理且不可恢复） */
  permanentRemove: (id: number) => api(`/api/flows/${id}/permanent`, { method: 'DELETE' }),
  /** Run49-C：复制流程可携带配套资产（测试用例/Webhook/定时任务，默认全 false 保持旧行为） */
  duplicate: (id: number, body?: { include_testcases?: boolean; include_webhook?: boolean; include_schedules?: boolean }) =>
    api<Flow>(`/api/flows/${id}/duplicate`, { method: 'POST', body: JSON.stringify(body ?? {}) }),
  publishPreview: (id: number, body: { dsl?: FlowDSL; source_version?: string; expected_revision?: string }) =>
    api<PublishPlan>(`/api/flows/${id}/publish-preview`, { method: 'POST', body: JSON.stringify(body) }),
  publish: (id: number, note?: string, expected_revision?: string, expected_plan?: string) =>
    api(`/api/flows/${id}/publish`, { method: 'POST', body: JSON.stringify({ note: note ?? null, expected_revision, expected_plan }) }),
  /** Run27-E：下架开放端口（触发路径 409）／恢复开放（原 URL 立即可用），均返回 Flow */
  openDisable: (id: number) => api<Flow>(`/api/flows/${id}/open-disable`, { method: 'POST' }),
  openEnable: (id: number) => api<Flow>(`/api/flows/${id}/open-enable`, { method: 'POST' }),
  versions: (id: number) => api(`/api/flows/${id}/versions`),
  /** C4：取任意历史版本的 DSL（只读，版本回滚预览用） */
  versionDsl: (id: number, version: string) => api(`/api/flows/${id}/versions/${version}/dsl`),
  /** C4：版本对比——diff 从 against（默认 current 草稿）到 version 的 DSL 变更 */
  diffVersion: (id: number, version: string, against = 'current') =>
    api(`/api/flows/${id}/versions/${encodeURIComponent(version)}/diff?against=${encodeURIComponent(against)}`),
  /** 回滚并发布会用历史版本的 DSL 覆盖当前草稿，并立即发布新版本。 */
  rollback: (id: number, version: string, note?: string, expected_revision?: string, expected_plan?: string) =>
    api(`/api/flows/${id}/rollback/${encodeURIComponent(version)}`, {
      method: 'POST',
      body: JSON.stringify({ note: note ?? null, expected_revision, expected_plan }),
    }),
  debugRun: (id: number, params: any, expected_revision?: string) =>
    api(`/api/flows/${id}/debug-run`, { method: 'POST', body: JSON.stringify({ params, expected_revision }) }),
  // ---------- C2 导入 / 导出 / 只读分享 ----------
  /** 导出完整流程包（.flow.json），走带鉴权的 fetch 下载；Run57-A：include_assets 默认携带配套资产 */
  download: async (id: number, name: string, includeAssets = true) => {
    const res = await fetch(`${getApiBase()}/api/flows/${id}/export?include_assets=${includeAssets}`, {
      headers: getToken() ? { Authorization: `Bearer ${getToken()}` } : {},
    })
    if (!res.ok) {
      let detail = res.statusText
      try {
        detail = (await res.json()).detail || detail
      } catch {
        /* ignore */
      }
      throw new ApiError(res.status, detail)
    }
    const blob = await res.blob()
    await downloadFileCompat(blob, `${name || 'flow'}.flow.json`)
  },
  /** 导入流程包：multipart 上传，返回 {flow, warnings, assets}；Run57-A：assets 为恢复的配套资产计数 */
  import: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return api<{ flow: any; warnings: { node_id: string; message: string }[]; assets?: { testcases: number; webhook: boolean; schedules: number } }>('/api/flows/import', {
      method: 'POST',
      body: fd,
    })
  },
  /** Run38-D 导入预览（dry-run）：与 import 同一解析/脱敏/重映射/校验管线但不落库，
   *  返回最终名（含重名后缀预测）/节点数/完整警告列表/数据源重映射明细，供确认导入前展示 */
  importPreview: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return api<ImportPreview>('/api/flows/import/preview', {
      method: 'POST',
      body: fd,
    })
  },
  /** K1 批量删除：逐条校验归属，越权/不存在跳过，返回 {deleted, skipped} */
  batchDelete: (ids: number[]) =>
    api<{ deleted: number; skipped: { id: number; reason: string; message?: string }[] }>('/api/flows/batch-delete', {
      method: 'POST',
      body: JSON.stringify({ ids }),
    }),
  /** Run34-D 批量打标签/移除标签：逐条校验归属，越权/不存在跳过；
   * mode add=合并去重 / remove=移除指定 / set=整体覆盖（空数组即清空）；返回 {updated, skipped} */
  batchTags: (ids: number[], tags: string[], mode: 'add' | 'remove' | 'set') =>
    api<{ updated: number; skipped: { id: number; reason: string }[] }>('/api/flows/batch-tags', {
      method: 'POST',
      body: JSON.stringify({ ids, tags, mode }),
    }),
  /** Run44-E 全量标签聚合清单：[{tag, count}] 按 count 降序（管理员全量 / 普通用户自己的） */
  tags: () => api<{ tag: string; count: number }[]>('/api/flows/tags'),
  /** Run44-E 全局重命名标签：old→new，new 已存在则合并去重；old 不存在 404；返回 {updated} */
  renameTag: (oldTag: string, newTag: string) =>
    api<{ updated: number }>('/api/flows/tags/rename', {
      method: 'POST',
      body: JSON.stringify({ old: oldTag, new: newTag }),
    }),
  /** Run44-E 全局删除标签：从所有可见流程移除该标签；tag 不存在 404；返回 {removed} */
  deleteTag: (tag: string) =>
    api<{ removed: number }>('/api/flows/tags/delete', {
      method: 'POST',
      body: JSON.stringify({ tag }),
    }),
  /** K1 批量导出：逐条拉取单流程导出包（复用 /export 逻辑），打包为单个 JSON 下载
   * （flows 数组内每项即标准 .flow.json 包，可单独再导入） */
  batchExport: async (items: { id: number; name: string }[]) => {
    const parts: unknown[] = []
    for (const { id, name } of items) {
      const res = await fetch(`${getApiBase()}/api/flows/${id}/export`, {
        headers: getToken() ? { Authorization: `Bearer ${getToken()}` } : {},
      })
      if (!res.ok) {
        let detail = res.statusText
        try {
          detail = (await res.json()).detail || detail
        } catch {
          /* ignore */
        }
        throw new ApiError(res.status, `「${name}」导出失败：${detail}`)
      }
      parts.push(await res.json())
    }
    const payload = {
      format: 'datasail-flow-batch',
      format_version: 1,
      exported_at: new Date().toISOString(),
      count: parts.length,
      flows: parts,
    }
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' })
    await downloadFileCompat(blob, `flows-batch-${new Date().toISOString().slice(0, 10).replace(/-/g, '')}.json`)
  },
  /** 生成/替换只读分享链接（返回 token 明文，仅此一次；expiresDays: 1/7/30/90/365 或 null=长期有效，缺省后端 7 天；
   *  accessCode: 可选访问码 ≤32 字符，空白/缺省 = 不设，明文只发这一次、服务端只存 sha256；
   *  password: Run52-C 可选访问密码 4-128 字符，空白/缺省 = 不设，明文只发这一次、服务端只存 PBKDF2 哈希，
   *  公开页需先输密码（POST verify）才能查看） */
  share: (id: number, expiresDays?: number | null, accessCode?: string, password?: string) => {
    const body: Record<string, unknown> = {}
    if (expiresDays !== undefined) body.expires_days = expiresDays
    if (accessCode && accessCode.trim()) body.access_code = accessCode.trim()
    if (password && password.trim()) body.password = password.trim()
    return api<{ token: string; url: string; expires_at: string | null; has_access_code: boolean; has_password: boolean }>(`/api/flows/${id}/share`, {
      method: 'POST',
      ...(Object.keys(body).length ? { body: JSON.stringify(body) } : {}),
    })
  },
  /** 当前分享状态（仅前缀 + 有效期 + 访问次数 + 是否设码/设密码，无 token/码/密码明文） */
  shareInfo: (id: number) =>
    api<{ url: string; token_prefix: string; expires_at: string | null; created_at: string | null; view_count: number; last_viewed_at: string | null; has_access_code: boolean; has_password: boolean }>(`/api/flows/${id}/share`),
  /** Run30-E 编辑分享访问码：token 不变；accessCode 空串 = 清除，非空 ≤32 字符 = 设置。
   *  Run52-C：password 空串 = 清除密码，非空 4-128 字符 = 设置（明文只发这一次，服务端只存哈希） */
  patchShareCode: (id: number, accessCode: string, password?: string) => {
    const body: Record<string, unknown> = { access_code: accessCode.trim() }
    if (password !== undefined) body.password = password.trim()
    return api<{ token_prefix: string; expires_at: string | null; created_at: string | null; view_count: number; last_viewed_at: string | null; has_access_code: boolean; has_password: boolean }>(
      `/api/flows/${id}/share`,
      { method: 'PATCH', body: JSON.stringify(body) },
    )
  },
  /** 撤销分享 */
  revokeShare: (id: number) => api(`/api/flows/${id}/share`, { method: 'DELETE' }),
  /** H5：全部活跃分享一览（仅本人创建，自动过滤已过期/已归档；含 Run29-D 访问次数 + Run37-D 最后访问时间 + Run30-E 是否设码 + Run52-C 是否设密码）
   *  Run51-B：keyword 按流程名子串过滤（防抖后传）；sort/order 三键排序（到期/访问/创建，默认到期升序） */
  listShares: (params?: { keyword?: string; sort?: 'expires_at' | 'view_count' | 'created_at'; order?: 'asc' | 'desc' }) => {
    const qs = new URLSearchParams()
    if (params?.keyword) qs.set('keyword', params.keyword)
    if (params?.sort) qs.set('sort', params.sort)
    if (params?.order) qs.set('order', params.order)
    const q = qs.toString()
    return api<
      {
        flow_id: number
        flow_name: string
        token_prefix: string
        expires_at: string | null
        created_at: string | null
        remaining_days: number
        view_count: number
        last_viewed_at: string | null
        has_access_code: boolean
        has_password: boolean
      }[]
    >(`/api/shares${q ? `?${q}` : ''}`)
  },
  /** H5：撤销指定流程的分享（复用现有撤销逻辑，幂等 204） */
  revokeShareByFlow: (flowId: number) => api(`/api/shares/${flowId}`, { method: 'DELETE' }),
  /** Run54-E：批量撤销分享（多选行即列表 flow_id）→ {revoked, skipped}；全部被跳过时 404 */
  batchRevokeShares: (ids: number[]) =>
    api<{ revoked: number; skipped: { flow_id: number; reason: string }[] }>('/api/shares/batch-revoke', {
      method: 'POST',
      body: JSON.stringify({ ids }),
    }),
  /** Run37-D：批量清理当前用户全部过期分享 → {deleted: N}（过期分享在列表本就隐藏，清理仅释放 DB 残留） */
  cleanupExpiredShares: () => api<{ deleted: number }>('/api/shares/cleanup-expired', { method: 'POST' }),
  /** Run 13：字段字典自动提取（SQL/表达式正则扫描） */
  extractFields: (id: number) =>
    api<{ fields: { name: string; source: string; node_label: string }[] }>(`/api/flows/${id}/extract-fields`, { method: 'POST' }),
}

/** Run 13：测试用例集（保存参数集 + 期望输出，一键回归） */
/** Run49-D：单次运行历史行（每次 run / run-all 落一条，只增不删；随用例删除级联清理） */
export interface TestCaseRun {
  id: number
  case_id: number
  flow_id: number
  params: Record<string, any>
  pass: boolean
  error: string
  row_count: number
  duration_ms: number
  created_at: string | null
}
export const testcaseApi = {
  list: (flowId: number) =>
    api<{ id: number; name: string; params: any; expected: any; created_at: string | null; updated_at?: string | null; last_pass: boolean | null; last_run_at: string | null }[]>(`/api/flows/${flowId}/testcases`),
  create: (flowId: number, body: { name: string; params: any; expected?: any }) =>
    api(`/api/flows/${flowId}/testcases`, { method: 'POST', body: JSON.stringify(body) }),
  patch: (caseId: number, body: any) => api(`/api/testcases/${caseId}`, { method: 'PATCH', body: JSON.stringify(body) }),
  remove: (caseId: number) => api(`/api/testcases/${caseId}`, { method: 'DELETE' }),
  /** Run53-A：includeActual=true 时响应带 actual（本次实际输出记录列表；执行错误为 null） */
  run: (caseId: number, includeActual = false) =>
    api<{ id: number; name: string; pass: boolean; detail?: string; error?: string; row_count?: number; duration_ms?: number; actual?: any }>(
      `/api/testcases/${caseId}/run${includeActual ? '?include_actual=true' : ''}`,
      { method: 'POST' }
    ),
  /** Run53-A：includeActual=true 时每个用例结果带 actual（供「更新期望」按钮直接采纳） */
  runAll: (flowId: number, includeActual = false) =>
    api<{ total: number; passed: number; failed: number; results: { id: number; name: string; pass: boolean; detail?: string; error?: string; row_count?: number; duration_ms?: number; actual?: any }[] }>(
      `/api/flows/${flowId}/testcases/run-all${includeActual ? '?include_actual=true' : ''}`,
      { method: 'POST' }
    ),
  /** Run53-A：采纳最近一次成功执行的实际输出为新期望 → {updated, expected}（409 = 无可采纳记录） */
  acceptActual: (caseId: number) =>
    api<{ updated: boolean; expected: any }>(`/api/testcases/${caseId}/accept-actual`, { method: 'POST' }),
  /** Run49-D：单用例运行历史（最近 N 次，默认 20，倒序） */
  runs: (caseId: number, limit = 20) =>
    api<TestCaseRun[]>(`/api/testcases/${caseId}/runs?limit=${limit}`),
  /** Run49-D：按流程聚合的运行历史（一键回归汇总条点开用；runs 每行带 case_name） */
  flowRuns: (flowId: number, limit = 20) =>
    api<{ flow_id: number; total: number; runs: (TestCaseRun & { case_name: string })[] }>(
      `/api/flows/${flowId}/testcases/runs?limit=${limit}`
    ),
  /** Run45-C：用例集导出（跨实例迁移 JSON）——GET 返回 export 形状，前端转 blob 下载 */
  exportJson: (flowId: number) =>
    api<{ flow_id: number; flow_name: string; exported_at: string; schema_version: number; cases: { name: string; params: any; expected: any }[] }>(
      `/api/flows/${flowId}/testcases/export`
    ),
  /** Run45-C：用例集导入（按名 upsert 覆盖更新）→ {imported, skipped, errors} */
  importCases: (flowId: number, body: { cases: { name: string; params: any; expected?: any }[] }) =>
    api<{ imported: number; skipped: number; errors: { name: string; reason: string }[] }>(
      `/api/flows/${flowId}/testcases/import`,
      { method: 'POST', body: JSON.stringify(body) }
    ),
  /** Run50-D：复制用例（复制为「{原名} 副本」，params/expected 深拷贝；重名允许）→ 新用例行 */
  duplicate: (flowId: number, caseId: number) =>
    api(`/api/flows/${flowId}/testcases/${caseId}/duplicate`, { method: 'POST' }),
  /** Run47-E：批量删除用例（ids 数组，越权/不存在静默跳过）→ {deleted, skipped} */
  batchDelete: (flowId: number, ids: number[]) =>
    api<{ deleted: number; skipped: { id: number; reason: string }[] }>(
      `/api/flows/${flowId}/testcases/batch-delete`,
      { method: 'POST', body: JSON.stringify({ ids }) }
    ),
  /** Run47-E：清空当前流程全部用例（二次确认由前端做）→ {deleted} */
  clearAll: (flowId: number) =>
    api<{ deleted: number }>(`/api/flows/${flowId}/testcases`, { method: 'DELETE' }),
}

/** Run 13：Webhook 触发运行；L1（Run 19）：投递签名密钥（轮换/撤销）；Run39-B：熔断计数；Run48-D：自定义校验请求头；Run50-A：出站自定义请求头 */
export interface WebhookInfo {
  token_prefix: string
  enabled: boolean
  /** Run39-B：连续失败计数（达阈值自动停用熔断；前端「已停用」tooltip 展示） */
  consecutive_failures: number
  url: string
  created_at: string | null
  secret_configured: boolean
  secret_prefix: string | null
  secret_created_at: string | null
  signature_algorithm: string | null
  /** Run48-D：可选自定义校验请求头（URL token 防滥用）——名称明文回显，值仅掩码 */
  require_header_configured: boolean
  require_header_name: string | null
  require_header_value_masked: string | null
  /** Run50-A：出站自定义请求头（目标系统鉴权）——投递运行期间 http_source 出站请求合并携带 */
  custom_headers: Record<string, string>
}
export const webhookApi = {
  /** 生成/替换 webhook（默认同时生成签名密钥，明文仅此一次返回；Run48-D：可携带 require_header_name/value 成对配置校验头；Run50-A：可携带 custom_headers 出站请求头） */
  create: (
    flowId: number,
    body?: { require_header_name?: string; require_header_value?: string; custom_headers?: Record<string, string> }
  ) =>
    api<{
      token: string
      url: string
      secret: string | null
      secret_prefix: string | null
      require_header_configured: boolean
      require_header_name?: string | null
      custom_headers?: Record<string, string>
    }>(`/api/flows/${flowId}/webhook`, {
      method: 'POST',
      body:
        body && (body.require_header_name || body.require_header_value || (body.custom_headers && Object.keys(body.custom_headers).length > 0))
          ? JSON.stringify(body)
          : undefined,
    }),
  info: (flowId: number) => api<WebhookInfo>(`/api/flows/${flowId}/webhook`),
  revoke: (flowId: number) => api(`/api/flows/${flowId}/webhook`, { method: 'DELETE' }),
  /** L1：轮换签名密钥（旧密钥立即失效，新密钥明文仅此一次返回） */
  rotateSecret: (flowId: number) =>
    api<{ secret: string; secret_prefix: string }>(`/api/flows/${flowId}/webhook/secret`, { method: 'POST' }),
  /** L1：撤销签名密钥（恢复无签名投递，幂等） */
  revokeSecret: (flowId: number) => api(`/api/flows/${flowId}/webhook/secret`, { method: 'DELETE' }),
  /** Run48-D：更新校验请求头（不重新生成 token；name=null 清除关闭校验；值留空 = 改名沿用原值） */
  updateRequireHeader: (flowId: number, body: { require_header_name?: string | null; require_header_value?: string }) =>
    api<WebhookInfo>(`/api/flows/${flowId}/webhook`, { method: 'PATCH', body: JSON.stringify(body) }),
  /** Run50-A：更新出站自定义请求头（整体替换；传 null 清除；不重新生成 token/密钥） */
  updateCustomHeaders: (flowId: number, customHeaders: Record<string, string> | null) =>
    api<WebhookInfo>(`/api/flows/${flowId}/webhook`, {
      method: 'PATCH',
      body: JSON.stringify({ custom_headers: customHeaders }),
    }),
  /**
   * M2：公开触发（无需鉴权）——urlPath 为后端返回的相对地址 /api/webhook/{token}，请求体即流程参数。
   * I3 失败重试最长 ~40s，超时放宽到 60s。Run48-D：headers 可选携带配置的校验头。
   */
  trigger: (urlPath: string, params: Record<string, unknown>, headers?: Record<string, string>) =>
    api<{ run_id: number; output: unknown; duration_ms: number }>(urlPath, {
      method: 'POST',
      body: JSON.stringify(params),
      timeoutMs: 60000,
      headers,
    }),
  /** O2：投递日志（Run26-B 分页：offset/limit，默认 20 条新 → 旧；Run32-E：status 可选过滤 success/failed） */
  deliveries: (flowId: number, opts: { offset?: number; limit?: number; status?: 'success' | 'failed' } = {}) => {
    const p = new URLSearchParams()
    if (opts.limit) p.set('limit', String(opts.limit))
    if (opts.offset) p.set('offset', String(opts.offset))
    if (opts.status) p.set('status', opts.status)
    const qs = p.toString()
    return api<DeliveryList>(`/api/flows/${flowId}/webhook/deliveries${qs ? `?${qs}` : ''}`)
  },
  /** Run36-B：失败投递手动重试（仅 failed 可重试，其余 409；重试复用原入参与版本，
   * 结果另落一条新投递记录。重试执行同触发端点最长 ~40s，超时放宽到 60s。） */
  retryDelivery: (flowId: number, deliveryId: number) =>
    api<{ run_id: number; delivery_id: number; status: 'success'; duration_ms: number }>(
      `/api/flows/${flowId}/webhook/deliveries/${deliveryId}/retry`,
      { method: 'POST', timeoutMs: 60000 }
    ),
  /** Run56-A：失败投递批量重试（目标 URL 宕机恢复后积压一批一键重发）——ids 非空
   * ≤100 去重，逐条复用单条 retry 语义（不存在/跨流程/非 failed/缺运行/已重试计入
   * skipped），返回 {retried, skipped}；全部跳过 404。每条重试同单条端点（最长
   * ~40s），批量上限放宽到 3 分钟。 */
  batchRetryDeliveries: (flowId: number, ids: number[]) =>
    api<{ retried: number; skipped: { delivery_id: number; reason: string }[] }>(
      `/api/flows/${flowId}/webhook/deliveries/batch-retry`,
      { method: 'POST', body: JSON.stringify({ ids }), timeoutMs: 180000 }
    ),
  /** Run37-C：投递详情——单条完整记录（含请求体快照 request_body 与调用方 IP，
   * 列表端点保持轻量不含这两项，详情弹窗按需拉取） */
  deliveryDetail: (flowId: number, deliveryId: number) =>
    api<WebhookDeliveryDetail>(`/api/flows/${flowId}/webhook/deliveries/${deliveryId}`),
  /** Run49-E：投递统计（健康度总览）——成功率/总次数/平均耗时/最近 24h 小计/
   * 最近失败时间/连续失败计数（熔断预警）。尚未生成 Webhook → 404。
   * Run58-C：days=7|30 控制按天趋势窗口（其余值后端 422）。 */
  stats: (flowId: number, days: '7' | '30' = '7') =>
    api<WebhookStats>(`/api/flows/${flowId}/webhook/stats?days=${days}`),
  /** Run55-C：投递记录导出 CSV（归档/交接核对用）——全量不分页（新 → 旧），
   * 后端 limit 兜底（默认 1 万行，超出截断带 X-DataSail-Export-Truncated 头），
   * utf-8-sig BOM（Excel 直接打开）。返回原始 Response 供 blob 下载；
   * 行数走 X-DataSail-Export-Rows 响应头（成功 toast 显示）。 */
  exportCsv: async (flowId: number) => {
    await apiReady
    const res = await fetch(`${apiBase}/api/flows/${flowId}/webhook/deliveries/export?format=csv`, {
      headers: getToken() ? { Authorization: `Bearer ${getToken()}` } : {},
    })
    if (!res.ok) {
      let detail = res.statusText
      try {
        detail = (await res.json()).detail || detail
      } catch {
        /* ignore */
      }
      throw new ApiError(res.status, detail)
    }
    return res
  },
}

export const apiKeyApi = {
  choices: () => withListFallback('/api/apikeys/choices', async () =>
    (await api<ApiKeyItem[]>('/api/apikeys')).map(({ id, name }) => ({ id, name }))),
  summary: () => withListFallback('/api/apikeys/summary', async () => {
    const all = await api<ApiKeyItem[]>('/api/apikeys')
    const now = Date.now()
    const expiring = all.filter(key => {
      const expires = parseServerTime(key.expires_at)?.getTime() ?? 0
      return key.enabled && expires >= now && expires <= now + 7 * 86400000
    }).length
    return { total: all.length, expiring }
  }),
  list: () => api<ApiKeyItem[]>('/api/apikeys'),
  create: (body: any) => api('/api/apikeys', { method: 'POST', body: JSON.stringify(body) }),
  remove: (id: number) => api(`/api/apikeys/${id}`, { method: 'DELETE' }),
  toggle: (id: number, enabled: boolean) => api(`/api/apikeys/${id}?enabled=${enabled}`, { method: 'PATCH' }),
  /** 编辑名称/作用域/限流/过期（expires_at 传 null 表示永久） */
  update: (id: number, body: any) => api(`/api/apikeys/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  /** Run23-E：批量启停/删除（越权/不存在由后端跳过，返回 {updated, deleted, skipped}） */
  batchToggle: (ids: number[], enabled: boolean) =>
    api<{ updated: number; deleted: number; skipped: number }>('/api/keys/batch-toggle', {
      method: 'POST',
      body: JSON.stringify({ ids, enabled }),
    }),
  batchDelete: (ids: number[], includeFlows = false) =>
    api<{ updated: number; deleted: number; skipped: number; flows?: Record<number, { id: number; name: string }[]> }>(
      `/api/keys/batch-delete${includeFlows ? '?include_flows=true' : ''}`,
      { method: 'POST', body: JSON.stringify({ ids }) },
    ),
  /** Run49-B：删除前引用查询——返回该 Key 绑定的流程（flow_id + flow_ids 双模式并集），有绑定则删除后其开放端口调用失效 */
  refs: (id: number) => api<{ total: number; flows: { id: number; name: string }[] }>(`/api/keys/${id}/refs`),
  /** Run24-C：每个 Key 的调用量统计（次数/成功率/近 7 天趋势/首次调用；days = 聚合窗口天数） */
  usage: (days = 30) => api<ApiKeyUsageItem[]>(`/api/apikeys/usage?days=${days}`),
  /** Run28-B：某 Key 调用明细分页（limit/offset 同 list_runs 风格；status 可选过滤） */
  runs: (keyId: number, opts: { status?: string; limit?: number; offset?: number } = {}) => {
    const p = new URLSearchParams()
    if (opts.status) p.set('status', opts.status)
    if (opts.limit) p.set('limit', String(opts.limit))
    if (opts.offset) p.set('offset', String(opts.offset))
    const qs = p.toString()
    return api<ApiKeyRunList>(`/api/apikeys/${keyId}/runs${qs ? `?${qs}` : ''}`)
  },
  /** O7：轮换 Key——同元数据换新密钥体，旧 Key 立即失效；响应含新明文（仅此一次） */
  rotate: (id: number) => api<ApiKeyItem & { key: string }>(`/api/apikeys/${id}/rotate`, { method: 'POST' }),
}

/** 开放端口 OpenAPI 文档（调试台/导入 Postman 用，登录态可访问） */
export const openApiApi = {
  doc: (flowId: number, version: string) => api<any>(`/api/open/${flowId}/${version}/openapi.json`),
}

export interface RunDateRange {
  startDate: string
  endDate: string
}

export const runsApi = {
  /** W5：运行历史列表。days=近 N 天窗口（与监控页一致）；导出用 limit+offset 循环拉全量。
   *  Run22-E：scheduleId=只看某定时任务的运行（后端强制 source=schedule）。
   *  Run28-E：q=关键词（error 文本或流程名 ILIKE，大小写不敏感）。
   *  Run31-C：sort=排序字段白名单（id/duration_ms/row_count/status/created_at/flow_name），
   *  order=asc|desc（默认 id desc；非法值后端 422）。 */
  list: (opts: {
    flowId?: number
    scheduleId?: number
    apiKeyId?: number
    limit?: number
    offset?: number
    days?: number
    dateRange?: RunDateRange
    status?: string
    source?: string
    q?: string
    /** Run58-D：节点钻取——只看某节点 label 失败（status=error）的运行（后端过滤 status∈error/rate_limited 且 node_outputs 内该节点失败） */
    nodeLabel?: string
    sort?: 'id' | 'duration_ms' | 'row_count' | 'status' | 'created_at' | 'flow_name'
    order?: 'asc' | 'desc'
  } = {}) => {
    const p = new URLSearchParams()
    if (opts.flowId) p.set('flow_id', String(opts.flowId))
    if (opts.scheduleId) p.set('schedule_id', String(opts.scheduleId))
    if (opts.apiKeyId) p.set('api_key_id', String(opts.apiKeyId))
    if (opts.limit) p.set('limit', String(opts.limit))
    if (opts.offset) p.set('offset', String(opts.offset))
    if (opts.dateRange) {
      p.set('start_date', opts.dateRange.startDate)
      p.set('end_date', opts.dateRange.endDate)
    } else if (opts.days) p.set('days', String(opts.days))
    if (opts.status) p.set('status', opts.status)
    if (opts.source) p.set('source', opts.source)
    if (opts.q) p.set('q', opts.q)
    if (opts.nodeLabel) p.set('node_label', opts.nodeLabel)
    if (opts.sort) p.set('sort', opts.sort)
    if (opts.order) p.set('order', opts.order)
    const qs = p.toString()
    return api<{ items: FlowRun[]; total: number }>(`/api/runs${qs ? `?${qs}` : ''}`)
  },
  get: (id: number) => api<FlowRun>(`/api/runs/${id}`),
  /** 两次运行结果对比（D2）：against 为对比对象（上一次运行 id） */
  diff: (id: number, against?: number) => api<RunDiff>(`/api/runs/${id}/diff${against === undefined ? '' : `?against=${against}`}`),
  /** L2：取消运行中的流程执行（协作式；已终态 409，返回 {run_id, status: cancelling|cancelled}） */
  cancel: (id: number) => api<{ run_id: number; status: string; immediate: boolean }>(`/api/runs/${id}/cancel`, { method: 'POST' }),
  /** H1：删除单条运行记录（本人流程的运行；他人 403） */
  remove: (id: number) => api(`/api/runs/${id}`, { method: 'DELETE' }),
  /** Run27-B：批量删除运行历史——ids 与 filter 二选一；逐条校验归属，越权/不存在跳过，返回 {deleted, skipped} */
  batchDelete: (body: { ids?: number[]; filter?: { status?: string; older_than_days?: number } }) =>
    api<{ deleted: number; skipped: { id: number; reason: string }[] }>('/api/runs/batch-delete', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  rerunTargets: (ids: number[]) =>
    api<{ id: number; rerun_version: string | null }[]>('/api/runs/rerun-targets', {
      method: 'POST', body: JSON.stringify({ ids }),
    }),
  /** 优先使用原发布版本，缺失时使用最新发布版。确认后若版本变化，重新核对。
   *  Run28-C：可选 params——传 JSON 对象则后端覆盖入参快照执行；缺省/undefined 不传 body，走原快照逻辑。 */
  rerun: (id: number, params?: Record<string, unknown>, expected_version?: string) =>
    api<FlowRun>(`/api/runs/${id}/rerun`, {
      method: 'POST',
      body: params === undefined && expected_version === undefined ? undefined : JSON.stringify({ params, expected_version }),
    }),
  /** Run58-B：成功运行一键存为测试用例——POST /api/runs/{id}/testcase，可选 name
   * （缺省「从运行 #id 生成」）。params/期望由后端从运行快照生成，不接受前端传参；
   * created=false = 该运行已沉淀过用例（幂等返回已有用例，不重复建行）。 */
  createTestCaseFromRun: (id: number, name?: string) =>
    api<{
      id: number
      flow_id: number
      name: string
      params: any
      expected: any
      last_pass: boolean | null
      last_run_at: string | null
      created_at: string | null
      created: boolean
    }>(`/api/runs/${id}/testcase`, {
      method: 'POST',
      body: name === undefined ? undefined : JSON.stringify({ name }),
    }),
  /** H1：批量清理——保留最近 keep_recent 条（默认 100），可选 flow_id / before 过滤，返回 {deleted} */
  cleanup: (body: { flowId?: number; before?: string; keepRecent?: number }) => {
    const payload: Record<string, unknown> = {}
    if (body.flowId != null) payload.flow_id = body.flowId
    if (body.before) payload.before = body.before
    if (body.keepRecent != null) payload.keep_recent = body.keepRecent
    return api<{ deleted: number }>('/api/runs/cleanup', { method: 'POST', body: JSON.stringify(payload) })
  },
  /** I4：运行结果导出（csv/json/xlsx，Run37-A 新增 xlsx=Excel 工作簿）。返回原始 Response：blob 下载 + X-DataSail-Export-Meta 头（截断提示） */
  exportRun: async (id: number, format: 'csv' | 'json' | 'xlsx') => {
    await apiReady
    const headers: Record<string, string> = {}
    const token = getToken()
    if (token) headers['Authorization'] = `Bearer ${token}`
    const res = await fetch(`${apiBase}/api/runs/${id}/export?format=${format}`, { headers })
    if (!res.ok) {
      let detail = res.statusText
      try {
        detail = (await res.json()).detail || detail
      } catch {
        /* ignore */
      }
      throw new ApiError(res.status, detail)
    }
    return res
  },
}

// ---------- F7 站内通知（失败/预警事件：列表 / 未读数 / 已读 / 清理） ----------
export const notificationsApi = {
  // Run24-B：kind 参数（schedule_failed / key_expiring / run_failed）按类型筛选，可与 unread_only 叠加
  // Run36-C：keyword 参数（LIKE 子串匹配 title/body）与 unread_only/kind/分页可叠加
  list: (opts: { limit?: number; unread_only?: boolean; before_id?: number; kind?: string; keyword?: string } = {}) => {
    const p = new URLSearchParams()
    if (opts.limit) p.set('limit', String(opts.limit))
    if (opts.unread_only) p.set('unread_only', '1')
    if (opts.before_id) p.set('before_id', String(opts.before_id))
    if (opts.kind) p.set('kind', opts.kind)
    if (opts.keyword) p.set('keyword', opts.keyword)
    const qs = p.toString()
    return api<NotificationList>(`/api/notifications${qs ? `?${qs}` : ''}`)
  },
  // Run24-B：kind 传类型时只统计该类型未读（类型 tab 角标）；不传为总未读
  unreadCount: (kind?: string) =>
    api<{ count: number }>(`/api/notifications/unread-count${kind ? `?kind=${encodeURIComponent(kind)}` : ''}`),
  markRead: (id: number) => api(`/api/notifications/${id}/read`, { method: 'POST' }),
  markAllRead: () => api<{ updated: number }>('/api/notifications/read-all', { method: 'POST' }),
  /** Run26-A：删除单条通知（hover ×，二次确认后调用）。他人/不存在的通知后端统一 404。 */
  deleteNotification: (id: number) => api<{ deleted: boolean }>(`/api/notifications/${id}`, { method: 'DELETE' }),
  /** P2：清理通知——onlyRead=true 清空已读；否则删除 keepDays 天前的已读（未读永不删）。返回 {deleted, remaining} */
  cleanupNotifications: (body: { keepDays?: number; onlyRead?: boolean } = {}) => {
    const payload: Record<string, unknown> = {}
    if (body.keepDays != null) payload.keep_days = body.keepDays
    if (body.onlyRead != null) payload.only_read = body.onlyRead
    return api<NotificationCleanupResult>('/api/notifications/cleanup', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
  /** Run44-C：按当前已配置的外部告警通道各发一条「测试通知」，返回逐渠道结果（未配置返回 note） */
  sendTest: () => api<NotifyTestResult>('/api/notifications/test', { method: 'POST' }),
}

// ---------- Run44-C 发送测试通知（设置页「告警推送」一键验证可达性） ----------
export interface NotifyTestChannelResult {
  channel: string
  name: string
  /** ok = 投递成功；skipped = 该通道未配置；error = 投递失败（error 字段含原因） */
  status: 'ok' | 'skipped' | 'error'
  error: string | null
}

export interface NotifyTestResult {
  channels: NotifyTestChannelResult[]
  /** 未配置任何渠道时返回 '未配置渠道' */
  note?: string
}

export type ScheduleSummary = {
  total: number
  enabled: number
  failed: number
  items: Pick<ScheduleItem, 'id' | 'name' | 'cron' | 'flow_name' | 'enabled' | 'last_status' | 'last_run_at' | 'next_run_at'>[]
}

export const scheduleApi = {
  summary: () => withListFallback<ScheduleSummary>('/api/schedules/summary', async () => {
    const all = await api<ScheduleItem[]>('/api/schedules')
    const time = (iso: string | null) => parseServerTime(iso)?.getTime() ?? Number.MAX_SAFE_INTEGER
    return {
      total: all.length,
      enabled: all.filter(s => s.enabled).length,
      failed: all.filter(s => s.last_status === 'error').length,
      items: all.sort((a, b) => Number(b.enabled) - Number(a.enabled)
        || time(a.next_run_at) - time(b.next_run_at)
        || (b.updated_at ?? '').localeCompare(a.updated_at ?? '')).slice(0, 5),
    }
  }),
  /** Run23-A：列表搜索（keyword 匹配任务名/关联流程名，大小写不敏感）+ 启用状态筛选（省略=全部） */
  list: (opts: { keyword?: string; enabled?: boolean } = {}) => {
    const p = new URLSearchParams()
    if (opts.keyword) p.set('keyword', opts.keyword)
    if (opts.enabled !== undefined) p.set('enabled', String(opts.enabled))
    const qs = p.toString()
    return api<ScheduleItem[]>(`/api/schedules${qs ? `?${qs}` : ''}`)
  },
  create: (body: any) => api<ScheduleItem>('/api/schedules', { method: 'POST', body: JSON.stringify(body) }),
  patch: (id: number, body: any) => api<ScheduleItem>(`/api/schedules/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  remove: (id: number) => api(`/api/schedules/${id}`, { method: 'DELETE' }),
  runNow: (id: number) => api(`/api/schedules/${id}/run`, { method: 'POST' }),
  duplicate: (id: number) => api<ScheduleItem>(`/api/schedules/${id}/duplicate`, { method: 'POST' }),
  runs: (id: number, limit = 20) => api<ScheduleRun[]>(`/api/schedules/${id}/runs?limit=${limit}`),
  // Run59-D：单调度窗口内成功率统计（days 仅 7|30，白名单服务端校验）
  stats: (id: number, days = 7) => api<ScheduleStats>(`/api/schedules/${id}/stats?days=${days}`),
  // Run20-D：cron 下次运行预览（未来 3 次触发时间，可指定时区 tz，默认 Asia/Shanghai）
  nextRuns: (cron: string, tz?: string) => {
    const p = new URLSearchParams({ cron })
    if (tz) p.set('tz', tz)
    return api<{ cron: string; tz: string; next_runs: string[] }>(`/api/schedules/next_runs?${p}`)
  },
  // Run43-E：调度日历（按月聚合运行分布 + 该月 next_run 落点，月历视图数据源）
  calendar: (month: string) => api<ScheduleCalendar>(`/api/schedules/calendar?month=${month}`),
  // Run44-B：设置/取消「跳过下一次运行」（幂等；标记由下次 cron 触发消费并自动清除）
  skipNext: (id: number, skip: boolean) =>
    api<ScheduleItem>(`/api/schedules/${id}/skip-next`, { method: 'PATCH', body: JSON.stringify({ skip }) }),
  // Run46-C：调度配置导出（fetch 原始 Response：blob 下载 + Content-Disposition 文件名 schedules_export.json）
  exportJson: async () => {
    await apiReady
    const headers: Record<string, string> = {}
    const token = getToken()
    if (token) headers['Authorization'] = `Bearer ${token}`
    const res = await fetch(`${apiBase}/api/schedules/export`, { headers })
    if (!res.ok) {
      let detail = res.statusText
      try {
        detail = (await res.json()).detail || detail
      } catch {
        /* ignore */
      }
      throw new ApiError(res.status, detail)
    }
    return res
  },
  // Run46-C：调度配置导入（export 产物 / 裸数组；overwrite=true 覆盖同名同流程）
  importJson: (payload: any) =>
    api<ScheduleImportResult>('/api/schedules/import', { method: 'POST', body: JSON.stringify(payload) }),
}

function statsParams(days: number, range?: RunDateRange) {
  return new URLSearchParams(range
    ? { start_date: range.startDate, end_date: range.endDate }
    : { days: String(days) })
}

export const statsApi = {
  overview: (days = 7, range?: RunDateRange) => api<StatsOverview>(`/api/stats/overview?${statsParams(days, range)}`),
  trend: (days = 7, range?: RunDateRange) => api<StatsTrendItem[]>(`/api/stats/trend?${statsParams(days, range)}`),
  errors: (days = 7, limit = 10, range?: RunDateRange) => api<StatsErrorItem[]>(`/api/stats/errors?${statsParams(days, range)}&limit=${limit}`),
  nodeFailures: (days = 7, range?: RunDateRange) => api<StatsNodeFailureItem[]>(`/api/stats/node-failures?${statsParams(days, range)}`),
  durationDistribution: (days = 7, range?: RunDateRange) =>
    api<{ days: number; window_start: string; window_end: string; total: number; buckets: DurationBucket[] }>(`/api/stats/duration-distribution?${statsParams(days, range)}`),
}

// ---------- Run65 表单收集模块（P1-7 分享机制） ----------

export interface FormShareItem {
  id: number
  token_prefix: string
  expires_at: string | null
  max_views: number
  view_count: number
  created_at: string | null
  is_active: boolean
}

export const formApi = {
  /** 创建新分享链接（返回 token 明文，仅此一次） */
  createShare: (
    formId: number,
    expiresAt?: string | null,
    maxViews = 0,
  ) => {
    const body: Record<string, unknown> = {}
    if (expiresAt !== undefined) body.expires_at = expiresAt
    if (maxViews > 0) body.max_views = maxViews
    return api<{
      id: number
      token: string
      token_prefix: string
      expires_at: string | null
      max_views: number
    }>(`/api/forms/${formId}/share`, {
      method: 'POST',
      body: JSON.stringify(body),
    })
  },
  /** 获取所有活跃分享链接 */
  listShares: (formId: number) =>
    api<{ items: FormShareItem[] }>(`/api/forms/${formId}/shares`),
  /** 撤销分享链接（软删除） */
  revokeShare: (formId: number, shareId: number) =>
    api(`/api/forms/${formId}/shares/${shareId}`, { method: 'DELETE' }),

  // ---------- P7-4 表单二维码 ----------

  /** 获取单个表单 QR 码图片（PNG/SVG） */
  getQrcodeUrl: (formId: number, params?: { size?: string; format?: string }) => {
    const sp = new URLSearchParams()
    if (params?.size) sp.set('size', params.size)
    if (params?.format) sp.set('format', params.format)
    const qs = sp.toString()
    return `${apiBase}/api/forms/${formId}/qrcode${qs ? '?' + qs : ''}`
  },

  /** 获取单个表单 QR 码 Blob（用于自定义下载/预览） */
  downloadQrcode: async (formId: number, params?: { size?: string; format?: string }) => {
    const url = formApi.getQrcodeUrl(formId, params)
    const res = await fetch(url, { headers: { Authorization: `Bearer ${getToken()}` } })
    if (!res.ok) throw new ApiError(res.status, res.statusText)
    return res.blob()
  },

  /** 批量生成 QR 码 ZIP（含 index.html 打印页） */
  downloadBatchQrcode: async (body: { form_ids: number[]; size?: string; format?: string; layout?: string }) => {
    const res = await fetch(`${apiBase}/api/forms/qrcode/batch`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${getToken()}` },
      body: JSON.stringify(body),
    })
    if (!res.ok) {
      let detail = res.statusText
      try { detail = (await res.json()).detail || detail } catch { /* ignore */ }
      throw new ApiError(res.status, detail)
    }
    return res.blob()
  },
}

// ---------- Q1 告警推送配置（仅管理员；URL 脱敏回显，query token 不落地前端） ----------
export interface AlertChannelState {
  configured: boolean
  masked: string
}

export type AlertConfigState = Record<
  'alert_webhook_url' | 'alert_wecom_webhook_url' | 'alert_dingtalk_webhook_url' | 'alert_feishu_webhook_url',
  AlertChannelState
>

export const adminApi = {
  alertConfig: () => api<AlertConfigState>('/api/admin/alert-config'),
  /** PATCH：字段缺省 = 不改；空串 = 清除（恢复 env 值 / 关闭） */
  patchAlertConfig: (
    body: Partial<Record<'alert_webhook_url' | 'alert_wecom_webhook_url' | 'alert_dingtalk_webhook_url' | 'alert_feishu_webhook_url', string>>
  ) => api<AlertConfigState>('/api/admin/alert-config', { method: 'PATCH', body: JSON.stringify(body) }),
}

// ---------- D4 审计日志（仅管理员） ----------
export const auditApi = {
  list: (params: {
    user?: string
    action?: string
    resource?: string
    keyword?: string
    start_at?: string
    end_at?: string
    page?: number
    page_size?: number
  }) => {
    const qs = new URLSearchParams()
    if (params.user) qs.set('user', params.user)
    if (params.action) qs.set('action', params.action)
    if (params.resource) qs.set('resource', params.resource)
    if (params.keyword) qs.set('keyword', params.keyword)
    if (params.start_at) qs.set('start_at', params.start_at)
    if (params.end_at) qs.set('end_at', params.end_at)
    if (params.page) qs.set('page', String(params.page))
    if (params.page_size) qs.set('page_size', String(params.page_size))
    const q = qs.toString()
    return api<{ items: AuditLogItem[]; total: number; page: number; page_size: number }>(
      `/api/admin/audit-logs${q ? `?${q}` : ''}`,
    )
  },
  /** O3：审计日志全量导出（CSV，沿用当前 user/action/resource 过滤，服务端 max_rows 截断）。
   * 返回原始 Response 供 blob 下载；文件名为 audit_logs_YYYYMMDD_HHMMSS.csv */
  export: async (params: { user?: string; action?: string; resource?: string; keyword?: string }) => {
    await apiReady
    const qs = new URLSearchParams()
    if (params.user) qs.set('user', params.user)
    if (params.action) qs.set('action', params.action)
    if (params.resource) qs.set('resource', params.resource)
    if (params.keyword) qs.set('keyword', params.keyword)
    const q = qs.toString()
    const headers: Record<string, string> = {}
    const token = getToken()
    if (token) headers['Authorization'] = `Bearer ${token}`
    const res = await fetch(`${apiBase}/api/admin/audit-logs/export${q ? `?${q}` : ''}`, { headers })
    if (!res.ok) {
      let detail = res.statusText
      try {
        detail = (await res.json()).detail || detail
      } catch {
        /* ignore */
      }
      throw new ApiError(res.status, detail)
    }
    return res
  },
  /** Run36-D：手动批量清理（时间范围 before/after + 可选用户/操作，AND 叠加）。
   * 至少一个条件（服务端同样强制，无条件下 422）；返回删除条数。 */
  purge: (params: { before?: string; after?: string; user?: string; action?: string }) => {
    const qs = new URLSearchParams()
    if (params.before) qs.set('before', params.before)
    if (params.after) qs.set('after', params.after)
    if (params.user) qs.set('user', params.user)
    if (params.action) qs.set('action', params.action)
    const q = qs.toString()
    return api<{ deleted: number }>(`/api/admin/audit-logs${q ? `?${q}` : ''}`, { method: 'DELETE' })
  },
}

// ---------- O1 元信息 / 更新检查（公开接口） ----------

export interface AppMeta {
  name: string
  version: string
  environment: string
}

export interface UpdateInfo {
  latest_version: string
  /** 自托管 JSON 格式的旧字段（兼容透传） */
  notes?: string
  /** 更新说明：GitHub Releases body 或更新源显式提供的 release_notes */
  release_notes?: string
  /** 安装包下载直链（GitHub Releases asset 或更新源显式提供）；缺省时前端仅提示无下载链接 */
  download_url?: string
}

export const metaApi = {
  get: () => api<AppMeta>('/api/meta'),
  /** 未配置更新源 → 501；上游异常 → 502（均抛 ApiError，detail 可直接展示） */
  updates: () => api<UpdateInfo>('/api/meta/updates'),
}

/** Run65-P1-6 表单管理 API */
export const formsApi = {
  list: (params?: { status?: string; q?: string; page?: number; page_size?: number }) => {
    const sp = new URLSearchParams()
    if (params?.status) sp.set('status', params.status)
    if (params?.q) sp.set('q', params.q)
    if (params?.page) sp.set('page', String(params.page))
    if (params?.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return api<{ total: number; items: FormListItem[] }>(`/api/forms${qs ? '?' + qs : ''}`)
  },
  get: (id: number) => api<FormListItem>(`/api/forms/${id}`),
  create: (body: { name: string; title: string; description?: string; definition: any; settings?: any; theme?: string }) =>
    api<{ id: number; name: string; title: string; status: string; created_at: string }>('/api/forms', { method: 'POST', body: JSON.stringify(body) }),
  update: (id: number, body: Record<string, any>) =>
    api<FormListItem>(`/api/forms/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  delete: (id: number) =>
    api<void>(`/api/forms/${id}`, { method: 'DELETE' }),
  publish: (id: number) =>
    api<{ id: number; status: string; published_at: string; share_token: string }>(`/api/forms/${id}/publish`, { method: 'POST' }),
  close: (id: number) =>
    api<{ id: number; status: string; closed_at: string }>(`/api/forms/${id}/close`, { method: 'POST' }),
  reopen: (id: number) =>
    api<{ id: number; status: string }>(`/api/forms/${id}/reopen`, { method: 'POST' }),
  /** P11-2：一键克隆表单（深拷贝 definition/settings/theme → 草稿副本；name 冲突 409） */
  clone: (id: number, body?: { name?: string }) =>
    api<{ id: number; name: string; title: string; status: string }>(`/api/forms/${id}/clone`, { method: 'POST', body: JSON.stringify(body || {}) }),
  createShare: (id: number, body?: { expires_at?: string; max_views?: number }) =>
    api<FormShareItem>(`/api/forms/${id}/share`, { method: 'POST', body: JSON.stringify(body || {}) }),
  listShares: (id: number) =>
    api<{ items: FormShareItem[] }>(`/api/forms/${id}/shares`),
  revokeShare: (id: number, shareId: number) =>
    api<void>(`/api/forms/${id}/shares/${shareId}`, { method: 'DELETE' }),
  listResponses: (id: number, params?: {
    page?: number
    page_size?: number
    q?: string
    status?: string
    date_from?: string
    date_to?: string
    limit?: number
    offset?: number
    fieldFilters?: Record<string, string>
    department_id?: number
  }) => {
    const sp = new URLSearchParams()
    if (params?.page) sp.set('page', String(params.page))
    if (params?.page_size) sp.set('page_size', String(params.page_size))
    if (params?.q) sp.set('q', params.q)
    if (params?.status) sp.set('status', params.status)
    if (params?.date_from) sp.set('date_from', params.date_from)
    if (params?.date_to) sp.set('date_to', params.date_to)
    if (params?.limit != null) sp.set('limit', String(params.limit))
    if (params?.offset != null) sp.set('offset', String(params.offset))
    // field_<field_id> 精确匹配
    if (params?.fieldFilters) {
      for (const [fieldId, value] of Object.entries(params.fieldFilters)) {
        if (value) sp.set(`field_${fieldId}`, value)
      }
    }
    if (params?.department_id !== undefined) sp.set('department_id', String(params.department_id))
    const qs = sp.toString()
    return api<{ total: number; items: FormResponseItem[]; meta: { total_count: number; limit: number; offset: number } }>(
      `/api/forms/${id}/responses${qs ? '?' + qs : ''}`,
    )
  },
  exportCsvUrl: (id: number) => `${apiBase}/api/forms/${id}/responses/export?format=csv`,
  getStats: (id: number) => api<FormStatsResponse>(`/api/forms/${id}/responses/stats`),
  editResponse: (formId: number, responseId: number, body: { answers: Record<string, any> }) =>
    api<{ id: number; answers: Record<string, any>; status: string; created_at: string }>(
      `/api/forms/${formId}/responses/${responseId}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  deleteResponse: (formId: number, responseId: number) =>
    api<{ id: number; deleted: boolean }>(
      `/api/forms/${formId}/responses/${responseId}`,
      { method: 'DELETE' },
    ),
  batchDeleteResponses: (formId: number, responseIds: number[]) =>
    api<{ deleted_count: number; failed_ids: number[] }>(
      `/api/forms/${formId}/responses/batch-delete`,
      { method: 'POST', body: JSON.stringify({ response_ids: responseIds }) },
    ),
  saveAsTemplate: (id: number, body: { name: string; description?: string }) =>
    api<{ id: number; name: string; description: string; is_system: boolean }>(
      `/api/forms/${id}/save-as-template`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  /** P5-6: 归档旧回复 */
  archive: (id: number, body: { date_before: string; cleanup?: boolean }) =>
    api<{ archived_count: number; file_path: string; deleted_count?: number }>(
      `/api/forms/${id}/archive`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  listArchives: (id: number) =>
    api<{ items: Array<{ filename: string; size: number; archived_at: string; count: number }> }>(
      `/api/forms/${id}/archives`,
    ),
  deleteArchive: (id: number, filename: string) =>
    api<void>(`/api/forms/${id}/archives/${filename}`, { method: 'DELETE' }),
  /** P11-3: 表单使用统计（使用量/完成率/平均耗时/14 天趋势/状态分布） */
  getUsage: (id: number) =>
    api<FormUsageResponse>(`/api/forms/${id}/usage`),
  /* ── P5-1 Analytics ── */
  analyticsTrends: (id: number, params?: { days?: number }) => {
    const sp = new URLSearchParams()
    if (params?.days) sp.set('days', String(params.days))
    const qs = sp.toString()
    return api<AnalyticsTrendsResponse>(`/api/forms/${id}/analytics/trends${qs ? '?' + qs : ''}`)
  },
  analyticsFields: (id: number) =>
    api<AnalyticsFieldsResponse>(`/api/forms/${id}/analytics/fields`),
  analyticsExport: (id: number, params?: { days?: number }) => {
    const sp = new URLSearchParams()
    if (params?.days) sp.set('days', String(params.days))
    const qs = sp.toString()
    return api<AnalyticsExportResponse>(`/api/forms/${id}/analytics/export${qs ? '?' + qs : ''}`)
  },
  // P5-4: Webhook 回调配置
  listWebhooks: (id: number) =>
    api<{ items: WebhookConfigItem[] }>(`/api/forms/${id}/webhooks`),
  createWebhook: (id: number, body: { url: string; method?: string; headers?: Record<string, string>; secret?: string; enabled?: boolean; retry_count?: number }) =>
    api<WebhookConfigItem>(`/api/forms/${id}/webhooks`, { method: 'POST', body: JSON.stringify(body) }),
  updateWebhook: (id: number, whId: number, body: Record<string, any>) =>
    api<WebhookConfigItem>(`/api/forms/${id}/webhooks/${whId}`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteWebhook: (id: number, whId: number) =>
    api<void>(`/api/forms/${id}/webhooks/${whId}`, { method: 'DELETE' }),
  testWebhook: (id: number, whId: number) =>
    api<{ success: boolean; status_code: number; detail: string; attempts: number }>(
      `/api/forms/${id}/webhooks/${whId}/test`,
      { method: 'POST' },
    ),
  /** P6-2：表单数据保留清理（按各表单 retention_days 策略自动清理过期回复） */
  retentionCleanup: () => api<{ deleted: number }>('/api/forms/retention/cleanup', { method: 'POST' }),

  // ── P7-5 数据同步 ──
  getSyncConfig: (id: number) =>
    api<{
      id: number; form_id: number; platform: string; config_json: Record<string, any>;
      field_mapping: Record<string, string>; enabled: boolean; sync_interval_minutes: number;
      last_synced_at: string | null; last_sync_status: string | null; last_sync_count: number;
    } | null>(`/api/forms/${id}/sync-config`),
  saveSyncConfig: (id: number, body: {
    platform: string; config_json: Record<string, any>; field_mapping: Record<string, string>;
    enabled: boolean; sync_interval_minutes: number;
  }) =>
    api<{
      id: number; form_id: number; platform: string; config_json: Record<string, any>;
      field_mapping: Record<string, string>; enabled: boolean; sync_interval_minutes: number;
      last_synced_at: string | null; last_sync_status: string | null; last_sync_count: number;
    }>(`/api/forms/${id}/sync-config`, { method: 'PUT', body: JSON.stringify(body) }),
  triggerSync: (id: number) =>
    api<{ success: boolean; record_count: number; error: string | null; duration_ms: number }>(
      `/api/forms/${id}/sync/trigger`, { method: 'POST' },
    ),
  getSyncLogs: (id: number, limit = 20) =>
    api<Array<{
      id: number; status: string; record_count: number; error_message: string | null;
      duration_ms: number; created_at: string;
    }>>(`/api/forms/${id}/sync/logs?limit=${limit}`),
  // ── P7-5 补充：多配置管理 + 测试连接 ──
  listSyncConfigs: (id: number) =>
    api<{ total: number; items: Array<Record<string, any>> }>(`/api/forms/${id}/sync/configs`),
  createSyncConfig: (id: number, body: {
    platform: string; config_json: Record<string, any>; field_mapping: Record<string, string>;
    enabled: boolean; sync_interval_minutes: number;
  }) =>
    api<Record<string, any>>(`/api/forms/${id}/sync/configs`, { method: 'POST', body: JSON.stringify(body) }),
  deleteSyncConfig: (id: number, configId: number) =>
    api<void>(`/api/forms/${id}/sync/configs/${configId}`, { method: 'DELETE' }),
  testSyncConnection: (id: number, configId: number) =>
    api<{ platform: string; ok: boolean; detail?: string; error?: string }>(
      `/api/forms/${id}/sync/configs/${configId}/test`, { method: 'POST' },
    ),
  // P11-4：表单回收站
  trashList: () => api<{ total: number; items: FormTrashItem[] }>('/api/forms/trash'),
  trashRestore: (formId: number) =>
    api<{ id: number; name_renamed: boolean; name: string }>(`/api/forms/trash/${formId}/restore`, { method: 'POST' }),
  trashPurge: (formId: number) =>
    api<void>(`/api/forms/trash/${formId}`, { method: 'DELETE' }),
  trashPurgeExpired: () =>
    api<{ purged: number }>('/api/forms/trash/purge', { method: 'POST' }),
}

/** P10-2：AI 回复分析（情感/关键词/分类；无 Key 时后端 501，前端据 aiApi.status 隐藏入口） */
export interface FormAiSentiment {
  positive: number
  neutral: number
  negative: number
}

export interface FormAiFieldAnalysis {
  field_id: string
  label: string
  sentiment: FormAiSentiment
  keywords: string[]
  categories: string[]
}

export interface FormAiAnalysisResult {
  field_analyses: FormAiFieldAnalysis[]
  overall_summary: string
  analyzed_count: number
  skipped_fields: string[]
}

/** P10-5：AI 总结报告 — 本地统计 + LLM 叙事（narrative 可为 null 的降级结构） */
export interface FormAiReportFieldStats {
  type: string
  label: string
  total_answers: number
  options?: string[]
  top3: { value: string; count: number }[]
  avg?: number
  min?: number
  max?: number
}

export interface FormAiReportStats {
  total_responses: number
  text_responses_count: number
  daily_trend: Record<string, number>
  fields: Record<string, FormAiReportFieldStats>
}

export interface FormAiReportNarrative {
  title: string
  summary: string
  highlights: string[]
  field_insights: { field_id: string; label: string; insight: string }[]
  recommendations: string[]
}

export interface FormAiReportResult {
  form_id: number
  range_days: number
  responses_in_window: number
  stats: FormAiReportStats
  narrative: FormAiReportNarrative | null
  degraded: boolean
  degraded_reason?: string
  generated_at: string
}

export const formResponseAiApi = {
  analyze: (formId: number, body: { response_ids?: number[]; field_ids?: string[] }) =>
    api<FormAiAnalysisResult>(`/api/forms/${formId}/responses/ai-analysis`, {
      method: 'POST',
      body: JSON.stringify(body),
      // LLM 分析耗时较长，放宽超时
      timeoutMs: 60000,
    }),

  /** P10-5：AI 总结报告（本地统计 + LLM 叙事；days 缺省 30，范围 1..365） */
  aiReport: (formId: number, body: { days?: number } = {}) =>
    api<FormAiReportResult>(`/api/forms/${formId}/responses/ai-report`, {
      method: 'POST',
      body: JSON.stringify(body),
      // LLM 叙事耗时较长，放宽超时
      timeoutMs: 90000,
    }),
}

/** P5-5：表单数据开放 API Key */
export const formApiKeyApi = {
  list: (formId: number) => api<FormApiKeyItem[]>(`/api/forms/${formId}/apikeys`),
  create: (formId: number, body: { name: string; expires_at?: string }) =>
    api<FormApiKeyCreated>(`/api/forms/${formId}/apikeys`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  remove: (formId: number, keyId: number) =>
    api<void>(`/api/forms/${formId}/apikeys/${keyId}`, { method: 'DELETE' }),
}

/** P6-3：获取表单验证码（图片 + captcha_id） */
export const formCaptchaApi = {
  getCaptcha: (token: string) =>
    api<{ captcha_id: string; image: string }>(`/form/${token}/captcha`),
}

/** Run65-P4-1/P4-2 表单模板 API */

/** P6-5: 表单操作审计日志 API */
export const formAuditApi = {
  list: (formId: number, params?: {
    action?: string
    from?: string
    to?: string
    page?: number
    page_size?: number
  }) => {
    const sp = new URLSearchParams()
    if (params?.action) sp.set('action', params.action)
    if (params?.from) sp.set('from', params.from)
    if (params?.to) sp.set('to', params.to)
    if (params?.page) sp.set('page', String(params.page))
    if (params?.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return api<{ total: number; items: FormAuditLogItem[] }>(
      `/api/forms/${formId}/audit-logs${qs ? '?' + qs : ''}`,
    )
  },
}
export const formTemplatesApi = {
  list: (params?: { category?: string }) => {
    const sp = new URLSearchParams()
    if (params?.category) sp.set('category', params.category)
    const qs = sp.toString()
    return api<{ items: FormTemplateItem[] }>(`/api/form-templates${qs ? '?' + qs : ''}`)
  },
  create: (body: { name: string; description?: string; definition: any; settings?: any; icon?: string }) =>
    api<FormTemplateItem>('/api/form-templates', { method: 'POST', body: JSON.stringify(body) }),
  delete: (id: number) =>
    api<void>(`/api/form-templates/${id}`, { method: 'DELETE' }),
  apply: (id: number, body: { name: string; title: string }) =>
    api<{ id: number; name: string; title: string; status: string; created_at: string }>(
      `/api/form-templates/${id}/apply`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  /* P11-1 模板市场 */
  publish: (id: number, summary?: string) =>
    api<PublishTemplateResponse>(`/api/form-templates/${id}/publish`, {
      method: 'POST',
      body: JSON.stringify({ summary: summary ?? null }),
    }),
  unpublish: (id: number) =>
    api<{ id: number; is_public: boolean }>(`/api/form-templates/${id}/unpublish`, { method: 'POST' }),
  marketplace: (params?: { q?: string; sort?: 'latest' | 'downloads' }) => {
    const sp = new URLSearchParams()
    if (params?.q) sp.set('q', params.q)
    if (params?.sort) sp.set('sort', params.sort)
    const qs = sp.toString()
    return api<MarketplaceListResponse>(`/api/form-templates/marketplace${qs ? '?' + qs : ''}`)
  },
  detail: (id: number) =>
    api<TemplateDetailResponse>(`/api/form-templates/${id}/detail`),
  install: (id: number) =>
    api<InstallTemplateResponse>(`/api/form-templates/${id}/install`, { method: 'POST' }),
}

/** Run65-P7-2 第三方表单 Webhook 接收 — 外部表单映射 API */
export interface ExternalFormMappingItem {
  id: number
  form_id: number
  form_name: string
  form_title: string
  platform: 'typeform' | 'jotform' | 'tally'
  external_form_id: string
  field_mapping: Record<string, string>
  has_secret: boolean
  webhook_url: string
  is_active: boolean
  created_at: string | null
  updated_at: string | null
}

export const formWebhookApi = {
  listMappings: () =>
    api<{ items: ExternalFormMappingItem[] }>('/api/forms/webhook/mappings'),
  createMapping: (body: {
    form_id: number
    platform: string
    external_form_id: string
    field_mapping?: Record<string, string>
    signature_secret?: string
  }) =>
    api<ExternalFormMappingItem>('/api/forms/webhook/mappings', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateMapping: (
    id: number,
    body: { field_mapping?: Record<string, string>; signature_secret?: string; is_active?: boolean },
  ) =>
    api<ExternalFormMappingItem>(`/api/forms/webhook/mappings/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  deleteMapping: (id: number) =>
    api<{ id: number; deleted: boolean }>(`/api/forms/webhook/mappings/${id}`, { method: 'DELETE' }),
}

/** Run65-P9-4 审批流 API */
export const approvalApi = {
  // 审批链 CRUD
  listChains: (formId: number) =>
    api<ApprovalChainItem[]>(`/api/forms/${formId}/approval-chains`),
  createChain: (formId: number, body: { name: string; is_active?: boolean }) =>
    api<ApprovalChainItem>(`/api/forms/${formId}/approval-chains`, {
      method: 'POST', body: JSON.stringify(body),
    }),
  updateChain: (formId: number, chainId: number, body: { name?: string; is_active?: boolean }) =>
    api<ApprovalChainItem>(`/api/forms/${formId}/approval-chains/${chainId}`, {
      method: 'PUT', body: JSON.stringify(body),
    }),
  deleteChain: (formId: number, chainId: number) =>
    api<void>(`/api/forms/${formId}/approval-chains/${chainId}`, { method: 'DELETE' }),

  // 审批步骤 CRUD
  createStep: (formId: number, chainId: number, body: {
    step_order: number; approver_type?: string; approver_id?: number | null; require_comment?: boolean
  }) =>
    api<ApprovalStepItem>(`/api/forms/${formId}/approval-chains/${chainId}/steps`, {
      method: 'POST', body: JSON.stringify(body),
    }),
  updateStep: (formId: number, chainId: number, stepId: number, body: {
    step_order?: number; approver_type?: string; approver_id?: number | null; require_comment?: boolean
  }) =>
    api<ApprovalStepItem>(`/api/forms/${formId}/approval-chains/${chainId}/steps/${stepId}`, {
      method: 'PUT', body: JSON.stringify(body),
    }),
  deleteStep: (formId: number, chainId: number, stepId: number) =>
    api<void>(`/api/forms/${formId}/approval-chains/${chainId}/steps/${stepId}`, { method: 'DELETE' }),

  // 审批操作
  listPending: () =>
    api<PendingApprovalItem[]>('/api/approvals/pending'),
  getDetail: (approvalId: number) =>
    api<ApprovalDetailItem>(`/api/approvals/${approvalId}`),
  approve: (approvalId: number, comment?: string) =>
    api<{ id: number; status: string; message: string }>(`/api/approvals/${approvalId}/approve`, {
      method: 'POST', body: JSON.stringify({ comment: comment || '' }),
    }),
  reject: (approvalId: number, comment?: string) =>
    api<{ id: number; status: string; message: string }>(`/api/approvals/${approvalId}/reject`, {
      method: 'POST', body: JSON.stringify({ comment: comment || '' }),
    }),
}

/** Phase 10-4 异常回复检测 API */
export interface AnomalyItem {
  response_id: number
  score: number
  reasons: string[]
  method: string[]
}

export interface AnomalyScanResult {
  anomalies: AnomalyItem[]
  scanned_count: number
  ai_enabled: boolean
}

export const formAnomalyApi = {
  scan: (formId: number, body: { response_ids?: number[] } = {}) =>
    api<AnomalyScanResult>(`/api/forms/${formId}/responses/anomalies`, {
      method: 'POST', body: JSON.stringify(body), timeoutMs: 60000,
    }),
}

/** Phase 9-5 部门/组织架构 API */
export const departmentsApi = {
  list: () => api<import('../types').DepartmentNode[]>('/api/departments'),
  get: (id: number) => api<import('../types').DepartmentNode>(`/api/departments/${id}`),
  create: (body: { name: string; parent_id?: number | null }) =>
    api<{ id: number; name: string; parent_id: number | null; level: number; path: string }>(
      '/api/departments', { method: 'POST', body: JSON.stringify(body) }
    ),
  update: (id: number, body: { name: string }) =>
    api<{ id: number; name: string }>(`/api/departments/${id}`, {
      method: 'PUT', body: JSON.stringify(body)
    }),
  delete: (id: number) => api<void>(`/api/departments/${id}`, { method: 'DELETE' }),
  sync: (department_paths: string[]) =>
    api<{ synced: number; total_paths: number }>('/api/departments/sync', {
      method: 'POST', body: JSON.stringify({ department_paths })
    }),
  listResponses: (deptId: number, formId: number, params?: { page?: number; page_size?: number }) => {
    const sp = new URLSearchParams({ form_id: String(formId) })
    if (params?.page) sp.set('page', String(params.page))
    if (params?.page_size) sp.set('page_size', String(params.page_size))
    return api<{ total: number; items: any[] }>(`/api/departments/${deptId}/responses?${sp}`)
  },
  getStats: (deptId: number, formId: number) =>
    api<{ department_id: number; department_name: string; total_responses: number }>(
      `/api/departments/${deptId}/stats?form_id=${formId}`
    ),
}
