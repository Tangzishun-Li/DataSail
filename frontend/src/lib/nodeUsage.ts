// 节点使用次数（Run53-E）：localStorage 记录 {nodeType: 使用次数}，驱动节点库「常用优先」组内排序。
// 计数时机：从节点库（NodePalette）点击/拖拽添加节点成功时 +1 —— 统一埋点在画布侧
// 'datasail:add-node' 回调（点击、节点库内拖放、画布拖放三路都经过该事件）；
// 复制粘贴 / 模板插入不经过该事件，不计（只计主动添加）。纯前端零后端改动。
// key 带版本前缀，防未来数据结构演进冲突。
import type { NodeType } from '../types'
import { NODE_META } from '../types'

const USAGE_KEY = 'ds-node-usage-v1'

export type NodeUsage = Partial<Record<NodeType, number>>

/** 读取使用次数表（损坏/越界数据静默丢弃，返回空表） */
export function readNodeUsage(): NodeUsage {
  try {
    const raw = localStorage.getItem(USAGE_KEY)
    if (!raw) return {}
    const obj = JSON.parse(raw)
    if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return {}
    const out: NodeUsage = {}
    for (const [k, v] of Object.entries(obj)) {
      // 只认已知节点类型 + 正数次数（未知键/脏数据丢弃）
      if (k in NODE_META && typeof v === 'number' && v > 0) out[k as NodeType] = Math.floor(v)
    }
    return out
  } catch {
    return {}
  }
}

/** 节点使用 +1（从未用过的按 0 起算），返回最新次数 */
export function bumpNodeUsage(type: NodeType): number {
  const usage = readNodeUsage()
  const next = (usage[type] ?? 0) + 1
  try {
    localStorage.setItem(USAGE_KEY, JSON.stringify({ ...usage, [type]: next }))
  } catch {
    /* 存储不可用时忽略：排序自然退化为原始顺序 */
  }
  return next
}

/** 清空全部使用记录（节点库「清空统计」按钮 / 清浏览器数据后自然回默认序） */
export function clearNodeUsage(): void {
  try {
    localStorage.removeItem(USAGE_KEY)
  } catch {
    /* ignore */
  }
}

/**
 * 常用优先稳定排序：使用过的节点排前（组内按次数降序），未使用过的保持原始顺序。
 * 次数相同或均为 0 时按原顺序（显式 index 兜底，不依赖引擎稳定性）。
 */
export function sortByNodeUsage<T extends NodeType>(list: T[]): T[] {
  const usage = readNodeUsage()
  return list
    .map((t, i) => ({ t, count: usage[t] ?? 0, i }))
    .sort((a, b) => {
      if (a.count !== b.count) return b.count - a.count
      return a.i - b.i
    })
    .map((x) => x.t)
}
