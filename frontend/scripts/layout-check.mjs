// 布局算法回归测试（无测试框架依赖）：
//   cd frontend && npm run test:layout
// 断言：零重叠 / 列内最小间距 / 边方向左→右 / 超高分层并排折行 / 高低混排 / 幂等
// fixture = examples/ecommerce 真实 19 节点思维链（从 datasail.db 导出，仅保留布局所需字段）
import { execSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'

const root = join(dirname(fileURLToPath(import.meta.url)), '..')
execSync('npx esbuild src/lib/layout.ts --bundle --format=esm --outfile=/tmp/ds_layout.mjs', { cwd: root, stdio: 'pipe' })
const { autoLayout, needsLayout, NODE_SIZE, layoutSubgraph } = await import('/tmp/ds_layout.mjs')

const FIXTURE = {
  nodes: [
    { id: 'n1', type: 'start' }, { id: 'n2', type: 'sql_source' }, { id: 'n3', type: 'transform' },
    { id: 'n4', type: 'transform' }, { id: 'n5', type: 'sql_source' }, { id: 'n6', type: 'transform' },
    { id: 'n7', type: 'sql_source' }, { id: 'n8', type: 'transform' }, { id: 'n9', type: 'join' },
    { id: 'n10', type: 'join' }, { id: 'n11', type: 'script' }, { id: 'n12', type: 'transform' },
    { id: 'n13', type: 'branch' }, { id: 'n14', type: 'transform' }, { id: 'n15', type: 'transform' },
    { id: 'n16', type: 'union' }, { id: 'n17', type: 'transform' }, { id: 'n18', type: 'transform' },
    { id: 'n19', type: 'output' },
  ],
  edges: [
    { id: 'e1', source: 'n1', target: 'n2' }, { id: 'e2', source: 'n2', target: 'n3' },
    { id: 'e3', source: 'n3', target: 'n4' }, { id: 'e4', source: 'n1', target: 'n5' },
    { id: 'e5', source: 'n5', target: 'n6' }, { id: 'e6', source: 'n1', target: 'n7' },
    { id: 'e7', source: 'n7', target: 'n8' }, { id: 'e8', source: 'n4', target: 'n9' },
    { id: 'e9', source: 'n6', target: 'n9' }, { id: 'e10', source: 'n9', target: 'n10' },
    { id: 'e11', source: 'n8', target: 'n10' }, { id: 'e12', source: 'n10', target: 'n11' },
    { id: 'e13', source: 'n11', target: 'n12' }, { id: 'e14', source: 'n12', target: 'n13' },
    { id: 'e15', source: 'n13', target: 'n14', condition: true },
    { id: 'e16', source: 'n13', target: 'n15', condition: false },
    { id: 'e17', source: 'n14', target: 'n16' }, { id: 'e18', source: 'n15', target: 'n16' },
    { id: 'e19', source: 'n16', target: 'n17' }, { id: 'e20', source: 'n17', target: 'n18' },
    { id: 'e21', source: 'n18', target: 'n19' },
  ],
}

let failures = 0
const fail = (msg) => { failures++; console.log('  FAIL:', msg) }
const ok = (msg) => console.log('  ok:', msg)

const rects = (d) =>
  d.nodes.map((n) => ({
    id: n.id,
    x: n.position.x,
    y: n.position.y,
    w: NODE_SIZE[n.type]?.w ?? 200,
    h: NODE_SIZE[n.type]?.h ?? 96,
  }))
const overlaps = (rs) => {
  const bad = []
  for (let i = 0; i < rs.length; i++)
    for (let j = i + 1; j < rs.length; j++) {
      const a = rs[i], b = rs[j]
      if (a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h) bad.push([a.id, b.id])
    }
  return bad
}

// ---- 1. 回归：旧公式在真实链上必然重叠（此 bug 导致 Run5 交付被否） ----
console.log('1) 旧布局公式回归（真实 19 节点链）')
const GAP_X = 56, GAP_Y = 44
const oldPos = {}
const oldLayer = new Map()
for (const id of FIXTURE.nodes.map((n) => n.id)) {
  const parents = FIXTURE.edges.filter((e) => e.target === id)
  oldLayer.set(id, parents.length ? Math.max(...parents.map((p) => oldLayer.get(p.source) ?? 0)) + 1 : 0)
}
const oldLayers = new Map()
for (const id of FIXTURE.nodes.map((n) => n.id)) {
  const l = oldLayer.get(id) ?? 0
  if (!oldLayers.has(l)) oldLayers.set(l, [])
  oldLayers.get(l).push(id)
}
for (const [l, ids] of oldLayers) {
  ids.forEach((id, i) => {
    const size = NODE_SIZE[FIXTURE.nodes.find((n) => n.id === id).type] ?? { w: 190, h: 80 }
    oldPos[id] = { x: l * (size.w + GAP_X) + 40, y: i * (size.h + GAP_Y) + 48 }
  })
}
const oldDsl = { nodes: FIXTURE.nodes.map((n) => ({ ...n, position: oldPos[n.id] })), edges: FIXTURE.edges }
const oldBad = overlaps(rects(oldDsl))
oldBad.length ? ok(`旧公式产生 ${oldBad.length} 对重叠（预期，证明回归用例有效）`) : fail('旧公式无重叠（fixture 失效？）')
needsLayout(oldDsl) ? ok('needsLayout 能识别重叠布局 → 打开流程自动整理') : fail('needsLayout 未识别重叠')

// ---- 2. 新布局：真实链零重叠 + 间距 + 方向 ----
console.log('2) 新 autoLayout（真实 19 节点链）')
const pos = autoLayout(FIXTURE)
const laid = { nodes: FIXTURE.nodes.map((n) => ({ ...n, position: pos[n.id] })), edges: FIXTURE.edges }
const rs = rects(laid)
const bad = overlaps(rs)
bad.length ? fail(`仍有 ${bad.length} 对重叠：${bad.map(([a, b]) => `${a}×${b}`).join(', ')}`) : ok('零重叠')
const byCol = new Map()
for (const r of rs) {
  if (!byCol.has(r.x)) byCol.set(r.x, [])
  byCol.get(r.x).push(r)
}
let minGap = Infinity
for (const col of byCol.values()) {
  col.sort((a, b) => a.y - b.y)
  for (let i = 1; i < col.length; i++) minGap = Math.min(minGap, col[i].y - (col[i - 1].y + col[i - 1].h))
}
minGap >= 32 ? ok(`同列最小间距 ${minGap}px ≥ 32`) : fail(`同列间距过小：${minGap}px`)
const byId = new Map(rs.map((r) => [r.id, r]))
let dirOk = true, badDir = 0
for (const e of FIXTURE.edges) {
  const s = byId.get(e.source), t = byId.get(e.target)
  if (s && t && s.x >= t.x) { dirOk = false; badDir++ }
}
dirOk ? ok('所有边自左向右（层序正确）') : fail(`${badDir} 条边方向不对`)

// ---- 3. 超高分层并排折行（8 个同级节点 → 6+2 两列） ----
console.log('3) 同级 8 节点折行')
const wide = { nodes: Array.from({ length: 8 }, (_, i) => ({ id: `w${i}`, type: 'sql_source' })), edges: [] }
const wpos = autoLayout(wide)
const wrs = Object.entries(wpos).map(([id, p]) => ({ id, x: p.x, y: p.y, ...NODE_SIZE.sql_source }))
overlaps(wrs).length ? fail('折行后仍重叠') : ok('折行后零重叠')
const cols = new Set(wrs.map((r) => r.x))
cols.size === 2 ? ok(`折成 2 列（${[...cols].join(', ')}）`) : fail(`期望 2 列，实际 ${cols.size}`)

// ---- 4. 高低混排同层（旧公式的 y 累计 bug 触发场景） ----
console.log('4) 高低混排同层')
const mixed = {
  nodes: [
    { id: 'm0', type: 'sql_source' }, { id: 'm1', type: 'output' },
    { id: 'm2', type: 'transform' }, { id: 'm3', type: 'output' },
  ],
  edges: [],
}
const mpos = autoLayout(mixed)
const mrs = Object.entries(mpos).map(([id, p]) => ({
  id, x: p.x, y: p.y, ...NODE_SIZE[mixed.nodes.find((n) => n.id === id).type],
}))
overlaps(mrs).length ? fail('高低混排重叠') : ok('高低混排零重叠')

// ---- 5. 幂等性：对已布局结果再布局 → 位置不变 ----
console.log('5) 幂等')
const pos2 = autoLayout(laid)
const stable = laid.nodes.every((n) => pos2[n.id] && pos2[n.id].x === n.position.x && pos2[n.id].y === n.position.y)
stable ? ok('二次布局位置不变') : fail('布局不幂等')

// ---- 6. C5 组内自动布局 layoutSubgraph：子图零重叠 + 平移到原包围盒 ----
console.log('6) layoutSubgraph（分组子图重排）')
const messy = {
  nodes: FIXTURE.nodes.map((n) => ({
    ...n,
    position: { x: 40 + ((n.id.charCodeAt(1) * 37) % 300), y: 60 + ((n.id.charCodeAt(1) * 53) % 240) },
  })),
  edges: FIXTURE.edges,
}
const subIds = ['n2', 'n3', 'n4', 'n5', 'n6', 'n9', 'n10', 'n11'] // 中段子链
const spos = layoutSubgraph(messy, subIds)
const srects = subIds.map((id) => ({
  id,
  x: spos[id].x,
  y: spos[id].y,
  ...NODE_SIZE[messy.nodes.find((n) => n.id === id).type],
}))
overlaps(srects).length ? fail('子图重排后仍重叠') : ok('子图零重叠')
const origMinX = Math.min(...subIds.map((id) => messy.nodes.find((n) => n.id === id).position.x))
const origMinY = Math.min(...subIds.map((id) => messy.nodes.find((n) => n.id === id).position.y))
const newMinX = Math.min(...srects.map((r) => r.x))
const newMinY = Math.min(...srects.map((r) => r.y))
newMinX === origMinX && newMinY === origMinY
  ? ok(`子图左上角保持原位（${origMinX}, ${origMinY}）`)
  : fail(`子图平移偏离：原 (${origMinX}, ${origMinY}) → 新 (${newMinX}, ${newMinY})`)
// 非成员节点位置不受影响
const outside = messy.nodes.filter((n) => !subIds.includes(n.id))
outside.every((n) => spos[n.id] === undefined)
  ? ok('非成员节点不受影响')
  : fail('layoutSubgraph 污染了非成员节点')

console.log(failures ? `\n${failures} 项失败` : '\n全部通过')
process.exit(failures ? 1 : 0)
