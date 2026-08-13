// 模板使用次数（Run52-D）：localStorage 记录 {templateKey: 使用次数}，驱动「常用优先」排序。
// 对内置模板与我的模板统一生效（key 唯一）；纯前端零后端改动。
// key 带版本前缀，防未来数据结构演进冲突。
const USAGE_KEY = 'ds-template-usage-v1'

export type TemplateUsage = Record<string, number>

/** 读取使用次数表（损坏/越界数据静默丢弃，返回空表） */
export function readTemplateUsage(): TemplateUsage {
  try {
    const raw = localStorage.getItem(USAGE_KEY)
    if (!raw) return {}
    const obj = JSON.parse(raw)
    if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return {}
    const out: TemplateUsage = {}
    for (const [k, v] of Object.entries(obj)) {
      if (typeof v === 'number' && v > 0) out[k] = Math.floor(v)
    }
    return out
  } catch {
    return {}
  }
}

/** 使用模板 +1（从未用过的按 0 起算），返回最新次数 */
export function bumpTemplateUsage(key: string): number {
  const usage = readTemplateUsage()
  const next = (usage[key] ?? 0) + 1
  try {
    localStorage.setItem(USAGE_KEY, JSON.stringify({ ...usage, [key]: next }))
  } catch {
    /* 存储不可用时忽略：排序自然退化为原始顺序 */
  }
  return next
}

/**
 * 常用优先稳定排序：使用过的模板排前（按次数降序），未使用过的保持原始顺序。
 * 次数相同或均为 0 时按原顺序（显式 index 兜底，不依赖引擎稳定性）。
 */
export function sortByUsage<T extends { key: string }>(list: T[]): T[] {
  const usage = readTemplateUsage()
  return list
    .map((t, i) => ({ t, count: usage[t.key] ?? 0, i }))
    .sort((a, b) => {
      if (a.count !== b.count) return b.count - a.count
      return a.i - b.i
    })
    .map((x) => x.t)
}
