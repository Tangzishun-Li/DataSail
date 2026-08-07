// API 客户端：JWT 管理 + fetch 封装
const TOKEN_KEY = 'datasail_token'

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}

export function setToken(token: string) {
  localStorage.setItem(TOKEN_KEY, token)
}

export function clearToken() {
  localStorage.removeItem(TOKEN_KEY)
}

export async function api<T = any>(path: string, options: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string>),
  }
  const token = getToken()
  if (token) headers['Authorization'] = `Bearer ${token}`

  const res = await fetch(path, { ...options, headers })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const data = await res.json()
      detail = data.detail || JSON.stringify(data)
    } catch {
      /* ignore */
    }
    throw new ApiError(res.status, detail)
  }
  if (res.status === 204) return undefined as T
  return res.json()
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export const authApi = {
  login: (username: string, password: string) =>
    api<{ access_token: string }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
}

export const dataSourceApi = {
  list: () => api('/api/datasources'),
  create: (body: any) => api('/api/datasources', { method: 'POST', body: JSON.stringify(body) }),
  remove: (id: number) => api(`/api/datasources/${id}`, { method: 'DELETE' }),
  test: (id: number) => api(`/api/datasources/${id}/test`, { method: 'POST' }),
}

export const flowApi = {
  list: () => api('/api/flows'),
  create: (body: any) => api('/api/flows', { method: 'POST', body: JSON.stringify(body) }),
  get: (id: number) => api(`/api/flows/${id}`),
  getDsl: (id: number) => api(`/api/flows/${id}/dsl`),
  update: (id: number, body: any) => api(`/api/flows/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  remove: (id: number) => api(`/api/flows/${id}`, { method: 'DELETE' }),
  publish: (id: number) => api(`/api/flows/${id}/publish`, { method: 'POST' }),
  versions: (id: number) => api(`/api/flows/${id}/versions`),
  debugRun: (id: number, params: any) =>
    api(`/api/flows/${id}/debug-run`, { method: 'POST', body: JSON.stringify({ params }) }),
}

export const apiKeyApi = {
  list: () => api('/api/apikeys'),
  create: (body: any) => api('/api/apikeys', { method: 'POST', body: JSON.stringify(body) }),
  remove: (id: number) => api(`/api/apikeys/${id}`, { method: 'DELETE' }),
  toggle: (id: number, enabled: boolean) => api(`/api/apikeys/${id}?enabled=${enabled}`, { method: 'PATCH' }),
}
