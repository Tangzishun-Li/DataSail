// 自动布局：分层 DAG 布局（自动化生成流程时保证节点不重叠、有条理）
// 思路：节点按「最长路径分层」→ 层内按拓扑序排列 → 每层独立一行，逐层左→右铺开
import type { FlowDSL } from '../types'

export const NODE_SIZE: Record<string, { w: number; h: number }> = {
  start: { w: 190, h: 76 },
  sql_source: { w: 210, h: 120 },
  constant: { w: 190, h: 110 },
  join: { w: 200, h: 110 },
  union: { w: 190, h: 90 },
  transform: { w: 200, h: 100 },
  script: { w: 200, h: 90 },
  branch: { w: 190, h: 92 },
  output: { w: 190, h: 76 },
}

const GAP_X = 56
const GAP_Y = 44

/** 检测流程是否存在重叠/未定位节点（自动化生成后通常没有 position） */
export function needsLayout(dsl: FlowDSL): boolean {
  if (!dsl.nodes.length) return false
  if (dsl.nodes.some((n) => !n.position)) return true
  const seen = new Set<string>()
  for (const n of dsl.nodes) {
    const key = `${Math.round(n.position!.x / 16)},${Math.round(n.position!.y / 16)}`
    if (seen.has(key)) return true
    seen.add(key)
  }
  return false
}

/** 分层自动布局：返回 { nodeId -> position }；不修改原 DSL */
export function autoLayout(dsl: FlowDSL): Record<string, { x: number; y: number }> {
  const byId = new Map(dsl.nodes.map((n) => [n.id, n]))
  const indegree = new Map<string, number>(dsl.nodes.map((n) => [n.id, 0]))
  const adj = new Map<string, string[]>()
  for (const n of dsl.nodes) adj.set(n.id, [])
  for (const e of dsl.edges) {
    if (!byId.has(e.source) || !byId.has(e.target)) continue
    adj.get(e.source)!.push(e.target)
    indegree.set(e.target, (indegree.get(e.target) ?? 0) + 1)
  }

  // Kahn 拓扑序（稳定：按 id 排序）
  const order: string[] = []
  const queue = [...indegree.entries()]
    .filter(([, d]) => d === 0)
    .map(([id]) => id)
    .sort()
  while (queue.length) {
    const id = queue.shift()!
    order.push(id)
    const next = [...(adj.get(id) ?? [])].sort()
    for (const t of next) {
      indegree.set(t, (indegree.get(t) ?? 0) - 1)
      if (indegree.get(t) === 0) queue.push(t)
    }
  }
  // 有环时把剩余节点按原顺序追加（画布仍然可用，后端校验会拦截）
  for (const n of dsl.nodes) if (!order.includes(n.id)) order.push(n.id)

  // 最长路径分层
  const layer = new Map<string, number>()
  for (const id of order) {
    const parents = dsl.edges.filter((e) => e.target === id)
    layer.set(id, parents.length ? Math.max(...parents.map((p) => layer.get(p.source) ?? 0)) + 1 : 0)
  }

  // 层内按拓扑序排列 → 分配坐标（每层一行，纵向展开；避免节点叠放）
  const layers = new Map<number, string[]>()
  for (const id of order) {
    const l = layer.get(id) ?? 0
    if (!layers.has(l)) layers.set(l, [])
    layers.get(l)!.push(id)
  }
  // 最长链走向：让 graph 从左上往右下展开，分层列 = 最长路径层
  const maxLayer = Math.max(0, ...layers.keys())
  const positions: Record<string, { x: number; y: number }> = {}
  for (const [l, ids] of layers) {
    ids.forEach((id, i) => {
      const size = NODE_SIZE[byId.get(id)?.type ?? 'transform'] ?? { w: 190, h: 80 }
      // x 用「层」做列（有向边自左向右），y 用层内序号做行
      positions[id] = {
        x: Math.round((l * (size.w + GAP_X) + 40) / 16) * 16,
        y: Math.round((i * (size.h + GAP_Y) + 48) / 16) * 16,
      }
    })
  }
  void maxLayer
  return positions
}

/** 把布局结果写回 DSL（返回新 DSL，不修改入参） */
export function applyLayout(dsl: FlowDSL): FlowDSL {
  const positions = autoLayout(dsl)
  return {
    nodes: dsl.nodes.map((n) => ({ ...n, position: positions[n.id] ?? n.position })),
    edges: dsl.edges,
  }
}
