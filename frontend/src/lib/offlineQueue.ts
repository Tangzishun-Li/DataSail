/**
 * P8-2: 离线提交队列（纯函数，便于维护与测试）
 *
 * 弱网/断网时提交失败的表单回复先落地 localStorage（key 前缀 ds_form_pending_），
 * 恢复网络后自动重放；重放携带 X-Idempotency-Key: nonce，服务端幂等去重。
 *
 * 存储布局：每个待发条目一个 key：`ds_form_pending_<nonce>`，
 * 条目结构 { token, answers, files?, created_at, nonce }。
 */

const KEY_PREFIX = 'ds_form_pending_'

/** 单条待发提交 */
export interface PendingSubmission {
  /** 表单分享 token */
  token: string
  /** 答案 {field_id: value} */
  answers: Record<string, any>
  /** 文件引用 {field_id: [file_id]}（可选） */
  files?: Record<string, number[]>
  /** 入队时间（epoch ms） */
  created_at: number
  /** 幂等键（uuid），同时用作存储 key 后缀与 X-Idempotency-Key 头 */
  nonce: string
}

/** localStorage 可用性探测（隐私模式/被禁用时降级为不入队） */
function storage(): Storage | null {
  try {
    const s = window.localStorage
    const probe = `${KEY_PREFIX}__probe__`
    s.setItem(probe, '1')
    s.removeItem(probe)
    return s
  } catch {
    return null
  }
}

/** 生成 uuid（优先原生 crypto.randomUUID，兜底手拼 v4） */
export function makeNonce(): string {
  try {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
      return crypto.randomUUID()
    }
  } catch { /* fallthrough */ }
  // 兜底：crypto.getRandomValues 或时间戳+随机（非加密级也够幂等键用）
  try {
    if (typeof crypto !== 'undefined' && crypto.getRandomValues) {
      const b = crypto.getRandomValues(new Uint8Array(16))
      b[6] = (b[6] & 0x0f) | 0x40
      b[8] = (b[8] & 0x3f) | 0x80
      const hex = Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('')
      return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
    }
  } catch { /* fallthrough */ }
  return `n-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

/** 入队一条待发提交，返回其 nonce */
export function add(item: Omit<PendingSubmission, 'created_at' | 'nonce'> & { created_at?: number; nonce?: string }): string {
  const s = storage()
  if (!s) return ''
  const entry: PendingSubmission = {
    ...item,
    created_at: item.created_at ?? Date.now(),
    nonce: item.nonce ?? makeNonce(),
  }
  try {
    s.setItem(KEY_PREFIX + entry.nonce, JSON.stringify(entry))
    return entry.nonce
  } catch {
    return '' // 配额满等异常：放弃入队（调用方仍向用户展示原始错误）
  }
}

/** 列出全部待发提交（按入队时间升序，先来先同步） */
export function list(): PendingSubmission[] {
  const s = storage()
  if (!s) return []
  const out: PendingSubmission[] = []
  try {
    for (let i = 0; i < s.length; i++) {
      const key = s.key(i)
      if (!key || !key.startsWith(KEY_PREFIX)) continue
      try {
        const raw = s.getItem(key)
        if (!raw) continue
        const parsed = JSON.parse(raw) as PendingSubmission
        if (parsed && parsed.token && parsed.nonce) out.push(parsed)
      } catch {
        // 单条损坏不拖垮整队列，跳过
      }
    }
  } catch {
    return []
  }
  return out.sort((a, b) => a.created_at - b.created_at)
}

/** 待发数量 */
export function count(): number {
  return list().length
}

/** 按 nonce 移除单条（同步成功后清除） */
export function remove(nonce: string): void {
  const s = storage()
  if (!s) return
  try {
    s.removeItem(KEY_PREFIX + nonce)
  } catch { /* ignore */ }
}

/** 清空全部待发提交 */
export function clear(): void {
  const s = storage()
  if (!s) return
  try {
    const doomed: string[] = []
    for (let i = 0; i < s.length; i++) {
      const key = s.key(i)
      if (key && key.startsWith(KEY_PREFIX)) doomed.push(key)
    }
    for (const key of doomed) s.removeItem(key)
  } catch { /* ignore */ }
}
