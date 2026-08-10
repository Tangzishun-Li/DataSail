/**
 * 服务端时间工具：后端所有时间戳均为 naive UTC（SQLite 存 naive 视作 UTC，
 * FastAPI 序列化为无时区偏移的 ISO 串，如 "2026-08-10T04:00:00"）。
 * JS 的 new Date() 会把无偏移串当作「本地时间」解析，导致 Asia/Shanghai
 * 用户看到的时间比真实时刻早 8 小时——这里统一在解析时补 'Z' 按 UTC 处理。
 * 注意：仅用于「服务端返回的时间串」；本地构造的 Date / Date.now() 不得走这里。
 */

/** 服务端 naive/带偏移 ISO 串 → Date（无偏移时按 UTC 补 'Z' 解析）；非法输入返回 null */
export function parseServerTime(iso: string | null | undefined): Date | null {
  if (!iso) return null
  const s = /Z|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : iso + 'Z'
  const d = new Date(s)
  return Number.isNaN(d.getTime()) ? null : d
}

/** 服务端时间串 → 本地时区完整时间（默认占位 '—'） */
export function fmtTime(iso: string | null | undefined, fallback = '—'): string {
  const d = parseServerTime(iso)
  return d ? d.toLocaleString() : fallback
}

const pad2 = (n: number) => String(n).padStart(2, '0')

/** 服务端时间串 → 相对时间：刚刚 / N 分钟前 / N 小时前 / 具体 YYYY-MM-DD HH:MM */
export function fmtRelative(iso: string | null | undefined, fallback = '—'): string {
  const d = parseServerTime(iso)
  if (!d) return fallback
  const diff = Date.now() - d.getTime()
  if (diff < 60_000) return '刚刚'
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`
}

/** 服务端时间串 → 紧凑相对时间：刚刚 / N 分钟前 / N 小时前 / N 天前（<7 天）/ M月D日 */
export function fmtRelativeShort(iso: string | null | undefined, fallback = ''): string {
  const d = parseServerTime(iso)
  if (!d) return fallback
  const diff = Date.now() - d.getTime()
  const min = Math.floor(diff / 60_000)
  if (min < 1) return '刚刚'
  if (min < 60) return `${min} 分钟前`
  const h = Math.floor(min / 60)
  if (h < 24) return `${h} 小时前`
  const days = Math.floor(h / 24)
  if (days < 7) return `${days} 天前`
  return d.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' })
}
