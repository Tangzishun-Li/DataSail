/** 时间格式化共享工具（AFFiNE-M1：多页共用 formatTime，从各页就地副本提炼） */

/**
 * 后端 SQLite 存 UTC、序列化为无时区后缀的 naive ISO（如 2026-08-10T03:43:04）。
 * JS 对无后缀 ISO 按本地时间解析，会整体偏移 8h（「刚刚」变「8 小时前」），
 * 故解析前统一补 Z 按 UTC 处理；带后缀（Z/±hh:mm）的字符串原样解析。
 */
function parseIso(iso: string): Date {
  return /[zZ]|[+-]\d{2}:?\d{2}$/.test(iso) ? new Date(iso) : new Date(`${iso}Z`)
}

/** 相对时间：1 分钟内「刚刚」/ 1 小时内「N 分钟前」/ 24 小时内「N 小时前」，更早给绝对时间 */
export function formatTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = parseIso(iso)
  if (Number.isNaN(d.getTime())) return '—'
  const now = Date.now()
  const diff = now - d.getTime()
  if (diff < 60_000) return '刚刚'
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/** 列表卡片摘要行：description 非空直接用；为空按节点数自动摘要（AFFiNE-M1） */
export function flowSummary(description: string | undefined, nodeCount: number | undefined): string {
  if (description?.trim()) return description
  if (typeof nodeCount === 'number') return `${nodeCount} 个节点`
  return '暂无描述'
}
