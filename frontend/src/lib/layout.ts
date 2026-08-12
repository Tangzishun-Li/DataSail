// 自动布局：分层 DAG 布局（自动化生成 / JSON 导入的流程保证不重叠、有条理、顺序正确）
// 思路：Kahn 拓扑序（稳定）→ 最长路径分层（层 = 列，边自左向右）→ 层内按拓扑序排列 →
// 列宽 = 层内最大节点宽；层内节点「用上一节点实际高度 + 间距」纵向累计 → 任何高低组合都不重叠；
// 层内节点超过 MAX_STACK 时折行成并排子列（同级节点竖着并排，画布不过高）。
import type { FlowDSL } from '../types'

export const NODE_SIZE: Record<string, { w: number; h: number }> = {
  start: { w: 190, h: 76 },
  sql_source: { w: 210, h: 120 },
  constant: { w: 190, h: 110 },
  join: { w: 200, h: 110 },
  union: { w: 190, h: 90 },
  transform: { w: 200, h: 100 },
  script: { w: 200, h: 90 },
  window: { w: 200, h: 100 },
  branch: { w: 190, h: 92 },
  output: { w: 190, h: 76 },
  excel_source: { w: 200, h: 96 },
  validate: { w: 200, h: 96 },
  subflow: { w: 200, h: 96 },
  notify: { w: 200, h: 96 },
  note: { w: 224, h: 90 },
}

const GAP_X = 64
const GAP_Y = 48
const PAD = 48
/** 单列最多叠多少个同级节点，超过则并排折行成新子列 */
const MAX_STACK = 6

/** 向上取整到 16px 网格（列宽/节点高的排布步长必须是网格倍数，否则吸附会拉近两列导致重叠） */
const snapUp = (v: number) => Math.ceil(v / 16) * 16

function sizeOf(node: { type: string }): { w: number; h: number } {
  return NODE_SIZE[node.type] ?? { w: 200, h: 96 }
}

/** 按节点 ID 取尺寸：优先用实际测量值（自愈布局），否则用类型估算 */
function sizeFor(id: string, node: { type: string }, sizes?: Record<string, { w: number; h: number }>): { w: number; h: number } {
  return sizes?.[id] ?? sizeOf(node)
}

function rectsOverlap(
  a: { x: number; y: number; w: number; h: number },
  b: { x: number; y: number; w: number; h: number },
): boolean {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h
}

/** 检测流程是否需要整理：缺位置 / 位置重复 / 节点矩形互相重叠（已保存的旧布局也能自动修复） */
export function needsLayout(dsl: FlowDSL, sizes?: Record<string, { w: number; h: number }>): boolean {
  if (!dsl.nodes.length) return false
  const placed = dsl.nodes.filter((n) => n.position)
  if (placed.length !== dsl.nodes.length) return true
  const rects = placed.map((n) => ({ id: n.id, x: n.position!.x, y: n.position!.y, ...sizeFor(n.id, n, sizes) }))
  const seen = new Set<string>()
  for (const r of rects) {
    const key = `${Math.round(r.x / 16)},${Math.round(r.y / 16)}`
    if (seen.has(key)) return true
    seen.add(key)
  }
  for (let i = 0; i < rects.length; i++) {
    for (let j = i + 1; j < rects.length; j++) {
      if (rectsOverlap(rects[i], rects[j])) return true
    }
  }
  return false
}

/** 分层自动布局：返回 { nodeId -> position }；不修改原 DSL。sizes 传实际测量尺寸时按真实尺寸排布 */
export function autoLayout(dsl: FlowDSL, sizes?: Record<string, { w: number; h: number }>): Record<string, { x: number; y: number }> {
  const byId = new Map(dsl.nodes.map((n) => [n.id, n]))
  const indegree = new Map<string, number>(dsl.nodes.map((n) => [n.id, 0]))
  const adj = new Map<string, string[]>()
  for (const n of dsl.nodes) adj.set(n.id, [])
  for (const e of dsl.edges) {
    if (!byId.has(e.source) || !byId.has(e.target)) continue
    adj.get(e.source)!.push(e.target)
    indegree.set(e.target, (indegree.get(e.target) ?? 0) + 1)
  }

  // Kahn 拓扑序（稳定：入度 0 的节点按 id 排序，保证确定性；有环时剩余节点按原顺序追加）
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
  for (const n of dsl.nodes) if (!order.includes(n.id)) order.push(n.id)
  const topoIndex = new Map(order.map((id, i) => [id, i]))

  // 最长路径分层（层 = 列，有向边自左向右）
  const layer = new Map<string, number>()
  for (const id of order) {
    const parents = dsl.edges.filter((e) => e.target === id)
    layer.set(id, parents.length ? Math.max(...parents.map((p) => layer.get(p.source) ?? 0)) + 1 : 0)
  }

  // 层内按拓扑序排列（顺序与依赖一致）
  const layers = new Map<number, string[]>()
  for (const id of order) {
    const l = layer.get(id) ?? 0
    if (!layers.has(l)) layers.set(l, [])
    layers.get(l)!.push(id)
  }
  for (const ids of layers.values()) {
    ids.sort((a, b) => (topoIndex.get(a) ?? 0) - (topoIndex.get(b) ?? 0))
  }

  const positions: Record<string, { x: number; y: number }> = {}
  // 列 x 也用「上一列实际右缘 + 间距」累计（而非每层各自宽度独立计算）：
  // 否则窄层跟在宽层后面时，宽层节点会伸进窄层列里 → 横向重叠
  let prevColRight = PAD
  for (const [, ids] of [...layers.entries()].sort((a, b) => a[0] - b[0])) {
    const colStep = snapUp(Math.max(...ids.map((id) => sizeFor(id, byId.get(id)!, sizes).w)))
    let x = prevColRight
    let colRight = x + colStep // 当前子列右缘（网格对齐）
    let y = PAD
    ids.forEach((id, i) => {
      const size = sizeFor(id, byId.get(id)!, sizes)
      if (i > 0 && i % MAX_STACK === 0) {
        // 同级节点竖着并排：折行到右侧新子列（本层列宽内对齐）
        x = colRight
        colRight = x + colStep
        y = PAD
      }
      positions[id] = { x, y }
      // 关键：用「上一节点实际高度（向上取整）+ 间距」累计，而不是当前节点高度 → 高低混排永不重叠
      y += snapUp(size.h) + GAP_Y
    })
    prevColRight = colRight + GAP_X
  }
  return positions
}

/** 把布局结果写回 DSL（返回新 DSL，不修改入参）；sizes 传实际测量尺寸时按真实尺寸排布 */
export function applyLayout(dsl: FlowDSL, sizes?: Record<string, { w: number; h: number }>): FlowDSL {
  const positions = autoLayout(dsl, sizes)
  // 注意保留 DSL 顶层多余键（如 field_notes 字段字典），只重排 nodes/edges
  return {
    ...dsl,
    nodes: dsl.nodes.map((n) => ({ ...n, position: positions[n.id] ?? n.position })),
    edges: dsl.edges,
  }
}

/** 子图自动布局（C5「组内自动布局」）：对 nodeIds 及其内部连线重排，
 * 并把结果整体平移到子图原包围盒左上角（分组原地整理，不乱跳）。
 * 返回 { nodeId -> position }；不修改原 DSL。 */
export function layoutSubgraph(
  dsl: FlowDSL,
  nodeIds: string[],
  sizes?: Record<string, { w: number; h: number }>,
): Record<string, { x: number; y: number }> {
  const idSet = new Set(nodeIds)
  const sub: FlowDSL = {
    nodes: dsl.nodes.filter((n) => idSet.has(n.id)),
    edges: dsl.edges.filter((e) => idSet.has(e.source) && idSet.has(e.target)),
  }
  if (!sub.nodes.length) return {}
  const pos = autoLayout(sub, sizes)
  const laid = Object.values(pos)
  const minX = Math.min(...laid.map((p) => p.x))
  const minY = Math.min(...laid.map((p) => p.y))
  // 原选区包围盒（左上角）：无位置的节点忽略
  const orig = dsl.nodes.filter((n) => idSet.has(n.id) && n.position)
  const origMinX = orig.length ? Math.min(...orig.map((n) => n.position!.x)) : 0
  const origMinY = orig.length ? Math.min(...orig.map((n) => n.position!.y)) : 0
  const dx = origMinX - minX
  const dy = origMinY - minY
  const out: Record<string, { x: number; y: number }> = {}
  for (const id of Object.keys(pos)) out[id] = { x: pos[id].x + dx, y: pos[id].y + dy }
  return out
}
