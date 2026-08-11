/* Run26-C：5 段 cron 表达式 → 中文人类可读描述。零依赖（不引 cronstrue 等 npm 包）。
 * 支持：* 通配、n 步长（如每 5 分钟）、a-b 范围、a,b 枚举、固定值；
 * 无法描述（非法或组合过于复杂）时原样返回输入，由 UI 决定是否展示。
 * 时区（Asia/Shanghai）由调度页页头统一说明，此处不重复堆叠。
 */

type Field =
  | { kind: 'star' }
  | { kind: 'val'; v: number }
  | { kind: 'step'; n: number }
  | { kind: 'range'; a: number; b: number }
  | { kind: 'list'; vals: number[] }

/* 星期短名：与「每周」前缀组合成「每周一/每周一至周五」，0=周日 */
const DOW_NAMES = ['日', '一', '二', '三', '四', '五', '六']

const FIELD_BOUNDS: { lo: number; hi: number }[] = [
  { lo: 0, hi: 59 }, // 分
  { lo: 0, hi: 23 }, // 时
  { lo: 1, hi: 31 }, // 日
  { lo: 1, hi: 12 }, // 月
  { lo: 0, hi: 6 }, // 周
]

const pad2 = (n: number) => String(n).padStart(2, '0')
const hhmm = (h: number, m: number) => `${pad2(h)}:${pad2(m)}`

function parseField(field: string, lo: number, hi: number): Field | null {
  if (field.includes(',')) {
    const vals: number[] = []
    for (const p of field.split(',')) {
      if (!/^\d{1,2}$/.test(p)) return null
      const v = Number(p)
      if (v < lo || v > hi) return null
      vals.push(v)
    }
    return { kind: 'list', vals }
  }
  if (field === '*') return { kind: 'star' }
  let m = /^\*\/(\d{1,2})$/.exec(field)
  if (m) {
    const n = Number(m[1])
    if (n < 1 || n > hi) return null
    return { kind: 'step', n }
  }
  m = /^(\d{1,2})-(\d{1,2})$/.exec(field)
  if (m) {
    const a = Number(m[1])
    const b = Number(m[2])
    if (a < lo || a > hi || b < lo || b > hi || a > b) return null
    return { kind: 'range', a, b }
  }
  m = /^(\d{1,2})$/.exec(field)
  if (m) {
    const v = Number(m[1])
    if (v < lo || v > hi) return null
    return { kind: 'val', v }
  }
  return null
}

const isStar = (f: Field) => f.kind === 'star'

/** dom 段：val/list/range → 「N 日」/「N、M 日」/「N-M 日」；step 及更复杂形式不可描述 */
function describeDom(f: Field): string | null {
  if (f.kind === 'val') return `${f.v} 日`
  if (f.kind === 'list') return `${f.vals.join('、')} 日`
  if (f.kind === 'range') return `${f.a}-${f.b} 日`
  return null
}

/** dow 段：val/range/list → 中文星期；覆盖整周返回「每天」；step 不可描述 */
function describeDow(f: Field): string | null {
  if (f.kind === 'val') return DOW_NAMES[f.v] ?? null
  if (f.kind === 'range') {
    if ((f.a === 0 && f.b === 6) || (f.a === 1 && f.b === 7)) return '每天'
    return `${DOW_NAMES[f.a] ?? ''}至周${DOW_NAMES[f.b] ?? ''}`
  }
  if (f.kind === 'list') {
    // 覆盖 0-6 全部 → 视为每天
    if (f.vals.length === 7 && f.vals.every((v) => v >= 0 && v <= 6)) return '每天'
    return f.vals.map((v) => DOW_NAMES[v] ?? '').join('、')
  }
  return null
}

/** 5 段 cron → 中文描述；非法/无法描述回落为原文（trim 后） */
export function describeCron(cron: string): string {
  const raw = cron.trim()
  const parts = raw.split(/\s+/)
  if (parts.length !== 5) return raw
  const parsed = parts.map((p, i) => parseField(p, FIELD_BOUNDS[i].lo, FIELD_BOUNDS[i].hi))
  if (parsed.some((f) => f === null)) return raw
  const [min, hour, dom, mon, dow] = parsed as Field[]

  // 1) 分钟级周期：每分钟 / 每 n 分钟 / 每小时 HH 分
  if (isStar(hour) && isStar(dom) && isStar(mon) && isStar(dow)) {
    if (isStar(min)) return '每分钟'
    if (min.kind === 'step') return `每 ${min.n} 分钟`
    if (min.kind === 'val') return min.v === 0 ? '每小时' : `每小时 ${pad2(min.v)} 分`
    return raw
  }

  // 2) 每 n 小时 HH 分
  if (min.kind === 'val' && hour.kind === 'step' && isStar(dom) && isStar(mon) && isStar(dow)) {
    return min.v === 0 ? `每 ${hour.n} 小时` : `每 ${hour.n} 小时 ${pad2(min.v)} 分`
  }

  // 3) 固定分钟 + 固定小时：按 日/周/月/年 组合描述
  if (min.kind === 'val' && hour.kind === 'val') {
    const t = hhmm(hour.v, min.v)

    // 3a) 每天 HH:MM
    if (isStar(dom) && isStar(mon) && isStar(dow)) return `每天 ${t}`

    // 3b) 每 n 天 HH:MM
    if (dom.kind === 'step' && isStar(mon) && isStar(dow)) return `每 ${dom.n} 天 ${t}`

    // 3c) 每周X HH:MM（dow 约束，dom 不约束）
    if (isStar(dom) && isStar(mon)) {
      const w = describeDow(dow)
      if (w === null) return raw
      return w === '每天' ? `每天 ${t}` : `每周${w} ${t}`
    }

    // 3d) 每年 M 月每天 HH:MM（仅月约束）
    if (isStar(dom) && isStar(dow)) {
      if (mon.kind === 'val') return `每年 ${mon.v} 月每天 ${t}`
      if (mon.kind === 'step') return `每 ${mon.n} 个月每天 ${t}`
      if (mon.kind === 'list') return `每年 ${mon.vals.join('、')} 月每天 ${t}`
      return raw
    }

    // 3e) 每月 D 日 HH:MM / 每 n 个月 D 日 HH:MM / 每年 M 月 D 日 HH:MM（dow 不约束）
    if (isStar(dow)) {
      const domDesc = describeDom(dom)
      if (domDesc === null) return raw
      if (isStar(mon)) return `每月 ${domDesc} ${t}`
      if (mon.kind === 'step') return `每 ${mon.n} 个月 ${domDesc} ${t}`
      if (mon.kind === 'val') return `每年 ${mon.v} 月 ${domDesc} ${t}`
      if (mon.kind === 'list') return `每年 ${mon.vals.join('、')} 月 ${domDesc} ${t}`
      return raw
    }

    return raw
  }

  return raw
}

/** UI 辅助：可描述时返回中文描述，否则（空/非法/过于复杂）返回 null 供界面判断是否展示 */
export function cronHumanOrNull(cron: string): string | null {
  const t = cron.trim()
  if (!t) return null
  const d = describeCron(t)
  return d === t ? null : d
}
