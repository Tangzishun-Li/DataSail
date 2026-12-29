// 画布导出：把当前 DSL 序列化为静态 SVG（零新依赖，纯字符串拼接），
// 再用浏览器原生 Image + canvas 把 SVG blob 转 PNG 下载；PNG 失败自动降级只给 SVG。
// 所有样式常量与 FlowCanvas / FlowNodeCard / index.css 对齐，保证导出图与画布视觉一致。
import type { FlowDSL, FlowEdge, FlowGroup, FlowNode, NodeType } from '../types'
import { NODE_META, NOTE_COLORS } from '../types'
import { NODE_SIZE } from './layout'

/* ---------- 画布同源样式常量 ---------- */
const BG0 = '#151517' // 画布底色（--bg0）
const BG2 = '#232327' // 节点卡片底色（--bg2）
const TEXT = '#e4e4e7' // 主文字（--text）
const TEXT_2 = '#a1a1aa' // 次级文字（--text-2）
const TEXT_3 = '#6f6f78' // 弱化文字（--text-3）
const EDGE = '#55555e' // 默认连线色（.react-flow__edge-path）
const GROUP_PAD = { top: 34, right: 14, bottom: 14, left: 14 } // 分组留白（FlowCanvas 同款）
const GROUP_HEADER_H = 24 // 分组标题条高
const CONDITION_COLORS = { yes: '#10b981', no: '#ef4444' } // 条件边 是/否 色（dsl.ts 同款）
const FONT = "system-ui, -apple-system, 'PingFang SC', 'Microsoft YaHei', 'Noto Sans CJK SC', sans-serif"
/** 便签字号：config.font_size → px（NOTE_FONT_SIZES 的 Tailwind 类对应值） */
const NOTE_FS: Record<string, number> = { sm: 11, md: 12, lg: 14 }

/** 导出尺寸上限：超过该节点数时页面先弹确认（仍允许导出） */
export const EXPORT_NODE_WARN = 200

/* ---------- UI-T6 节点类型强调色（与 FlowNodeCard.nodeAccent 一致） ---------- */
const TYPE_ACCENT: Partial<Record<NodeType, string>> = {
  sql_source: '#3b82f6', // 蓝
  transform: '#8b5cf6', // 紫
  branch: '#f59e0b', // 橙
  output: '#22c55e', // 绿
  start: '#06b6d4', // 青
  note: '#71717a', // 灰
}

function nodeAccentOf(type: NodeType): string {
  const meta = NODE_META[type]
  return TYPE_ACCENT[type] ?? (meta ? meta.color : '#3f3f46')
}

/* ---------- 节点图标（14px 网格路径，与 FlowNodeCard NODE_ICONS 同源） ---------- */
const ICON_FRAGMENTS: Record<string, string> = {
  start: '<path d="M5 3l6 4-6 4z"/>',
  sql_source:
    '<ellipse cx="7" cy="4" rx="4.5" ry="2"/><path d="M2.5 4v6c0 1.1 2 2 4.5 2s4.5-.9 4.5-2V4"/><path d="M2.5 7c0 1.1 2 2 4.5 2s4.5-.9 4.5-2"/>',
  http_source: '<circle cx="7" cy="7" r="4.5"/><path d="M2.5 7h9"/><path d="M7 2.5c-2 1.8-2 7.2 0 9M7 2.5c2 1.8 2 7.2 0 9"/>',
  csv_source: '<path d="M2.5 3h9v8h-9z"/><path d="M2.5 5.5h9"/><path d="M6.5 5.5v5.5"/>',
  excel_source: '<path d="M4 2.5h4L11 5.5v6H4z"/><path d="M8 2.5V5.5h3"/><path d="M5.5 8h4M5.5 10h4"/>',
  constant: '<path d="M5.5 2.5v9M8.5 2.5v9M2.5 5h9M2.5 9h9"/>',
  join: '<path d="M2.5 2.5V6a2.5 2.5 0 0 0 2.5 2.5H7"/><path d="M11.5 2.5V6a2.5 2.5 0 0 1-2.5 2.5H7"/><path d="M7 8.5V11"/><path d="M5 11l2 2 2-2"/>',
  union: '<circle cx="5.6" cy="7" r="3"/><circle cx="8.4" cy="7" r="3"/>',
  transform: '<path d="M2.5 2.5h9L7.5 7.2v3.3l-1 1.5V7.2z"/>',
  script: '<path d="M2.5 3h9v8h-9z"/><path d="M4.5 5.6l1.5 1.2-1.5 1.2"/><path d="M7.5 8h2.5"/>',
  branch:
    '<path d="M7 2v3.5"/><path d="M3.5 5.5h7"/><path d="M3.5 5.5V7a2 2 0 0 0 2 2H7"/><path d="M10.5 5.5V7a2 2 0 0 1-2 2H7"/>',
  chart: '<path d="M2.5 11.5v-3M6.5 11.5v-5.5M10.5 11.5v-4"/><path d="M2 13h10"/>',
  validate: '<circle cx="7" cy="7" r="4.5"/><path d="M5 7.2l1.5 1.5L9.5 5.8"/>',
  window: '<path d="M2.5 3h9v7.5h-9z"/><path d="M2.5 5.8h9"/><path d="M5.2 5.8v4.7M8.8 5.8v4.7"/>',
  output: '<path d="M7 2v6M4.5 5.5L7 8l2.5-2.5"/><path d="M2.5 11.5h9"/>',
  note: '<path d="M3 2.5h8v7L8 12.5H3z"/><path d="M11 9.5H8v3"/>',
}
const DEFAULT_ICON = '<path d="M7 2.5L11.5 7 7 11.5 2.5 7z"/>'

/* ---------- 节点摘要文案（与 FlowNodeCard.NodeSummary 同源信息） ---------- */
const OP_LABEL: Record<string, string> = {
  filter: '过滤',
  map: '字段映射',
  aggregate: '聚合',
  dedup: '去重',
  compute: '字段计算',
  sort: '排序',
  limit: '分页/截断',
}
const CHART_TYPE_LABEL: Record<string, string> = { bar: '柱状图', line: '折线图', pie: '饼图' }
const AGG_LABEL: Record<string, string> = { sum: '求和', avg: '平均', count: '计数', min: '最小', max: '最大' }
const WINDOW_LABEL: Record<string, string> = {
  row_number: '编号 row_number',
  rank: '排名 rank',
  dense_rank: '排名 dense_rank',
  lag: '前一行 lag',
  lead: '后一行 lead',
}

/** XML 转义（标签/文本都可能含 <>&"） */
function esc(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
}

/** 近似字符宽度：CJK 全角 = fontSize，ASCII ≈ 0.55 × fontSize */
function charW(ch: string, fs: number): number {
  return ch.charCodeAt(0) > 0x2e7f ? fs : fs * 0.55
}

function textW(s: string, fs: number): number {
  let w = 0
  for (const ch of s) w += charW(ch, fs)
  return w
}

/** 单行截断：放不下时末尾补省略号 */
function fit(text: string, maxW: number, fs: number): string {
  if (!text) return ''
  if (textW(text, fs) <= maxW) return text
  let w = 0
  let cut = text.length
  for (let i = 0; i < text.length; i++) {
    w += charW(text[i], fs)
    if (w > maxW) {
      cut = i
      break
    }
  }
  // 留一个字符的位置给省略号
  return text.slice(0, Math.max(1, cut - 1)).trimEnd() + '…'
}

/** 按宽度折行（保留换行；单行超宽也截断） */
function wrapLines(text: string, maxW: number, fs: number): string[] {
  const out: string[] = []
  for (const raw of text.split('\n')) {
    if (raw === '') {
      out.push('')
      continue
    }
    let line = ''
    for (const ch of raw) {
      if (line && textW(line, fs) + charW(ch, fs) > maxW) {
        out.push(line)
        line = ch
      } else {
        line += ch
      }
    }
    out.push(line)
  }
  return out
}

/* ---------- 节点尺寸（与 layout.NODE_SIZE 一致；便签按文本自动增高） ---------- */
function nodeSize(n: FlowNode): { w: number; h: number } {
  if (n.type === 'note') {
    const fs = NOTE_FS[n.config?.font_size] ?? NOTE_FS.md
    const text = String(n.config?.text ?? '')
    const lines = wrapLines(text, NODE_SIZE.note.w - 24, fs).slice(0, 14)
    return { w: NODE_SIZE.note.w, h: Math.max(NODE_SIZE.note.h, 30 + 10 + lines.length * (fs + 6) + 6) }
  }
  return NODE_SIZE[n.type] ?? { w: 200, h: 96 }
}

/** 节点摘要行（纯字符串；与画布卡片正文同源） */
function nodeSummary(n: FlowNode, flowName?: string): string[] {
  const cfg = n.config || {}
  switch (n.type) {
    case 'start':
      return [`${(cfg.params || []).length} 个参数`]
    case 'sql_source': {
      const ds = cfg.datasource_id != null ? `数据源 #${cfg.datasource_id}` : '未选择数据源'
      return cfg.sql ? [ds, fit(cfg.sql, 500, 11)] : [ds]
    }
    case 'http_source':
      return [`${cfg.method || 'GET'} ${cfg.url || '未配置 URL'}`]
    case 'csv_source':
      return ['粘贴 CSV 数据']
    case 'excel_source':
      return [cfg.filename || (cfg.file_id != null ? `文件 #${cfg.file_id}` : '未选择文件'), cfg.sheet ? `sheet: ${cfg.sheet}` : ''].filter(Boolean)
    case 'constant':
      return [`${(cfg.rows || []).length} 行常量数据`]
    case 'join':
      return [`${cfg.join_type === 'left' ? 'LEFT' : 'INNER'} JOIN on ${cfg.left_key || '?'} = ${cfg.right_key || '?'}`]
    case 'union': {
      const op = cfg.operation === 'intersect' ? '交集' : cfg.operation === 'diff' ? '差集' : '合并'
      return [`${op}运算（多路输入）`]
    }
    case 'transform':
      return [OP_LABEL[cfg.operation] || cfg.operation || '未设置操作']
    case 'script': {
      const code = (cfg.code ?? '').trim()
      return [code ? `${code.split('\n').length} 行 Python 代码` : `${(cfg.expressions || []).length} 条表达式`]
    }
    case 'window': {
      const fnLabel = WINDOW_LABEL[cfg.function] || cfg.function || '未设置函数'
      const parts = cfg.partition_by?.length ? `按 ${(cfg.partition_by || []).join(', ')} 分区` : '全表'
      return [`${fnLabel} · ${parts}`]
    }
    case 'branch':
      return [cfg.condition || '未设置条件']
    case 'chart': {
      const series = cfg.series || []
      return [
        `${CHART_TYPE_LABEL[cfg.chart_type] || cfg.chart_type || '图表'} · x=${cfg.x_field || '未配置'}`,
        series.length ? `${series.length} 系列 · ${AGG_LABEL[cfg.aggregate] || cfg.aggregate}` : '',
      ].filter(Boolean)
    }
    case 'validate':
      return [`${(cfg.rules || []).length} 条规则 · ${cfg.mode === 'rows' ? '异常行' : '校验报告'}`]
    case 'subflow':
      if (cfg.target_flow_id == null) return ['未选择流程']
      return [
        flowName || `流程 #${cfg.target_flow_id}`,
        cfg.target_version ? `固定 ${cfg.target_version}` : '跟随草稿',
      ]
    case 'output':
      return [`${(cfg.fields || []).length ? `${(cfg.fields || []).length} 个输出字段` : '输出全部字段'}`]
    default:
      return []
  }
}

/* ---------- 各元素 SVG 片段 ---------- */

function nodeSvg(n: FlowNode, x: number, y: number, w: number, h: number, flowName?: string): string {
  const meta = NODE_META[n.type]
  const label = n.label || meta.label

  // 便签：纸片样式（底色/边框/文字按 config.color，与画布 NOTE_COLORS 一致）
  if (n.type === 'note') {
    const c = NOTE_COLORS[n.config?.color] ?? NOTE_COLORS.yellow
    const fs = NOTE_FS[n.config?.font_size] ?? NOTE_FS.md
    const text = String(n.config?.text ?? '')
    const bodyLines = wrapLines(text, w - 24, fs).slice(0, 14)
    const lineH = fs + 6
    const parts: string[] = []
    parts.push(`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="12" fill="${c.bg}" stroke="${c.border}" stroke-width="1"/>`)
    parts.push(`<line x1="${x + 1}" y1="${y + 30}" x2="${x + w - 1}" y2="${y + 30}" stroke="${c.border}33" stroke-width="1"/>`)
    parts.push(iconSvg('note', x + 10, y + 8, '#71717a'))
    parts.push(`<text x="${x + 42}" y="${y + 23}" font-size="13" font-weight="600" fill="${c.text}">${esc(fit(label, w - 60, 13))}</text>`)
    bodyLines.forEach((ln, i) => {
      if (ln === '') return
      parts.push(`<text x="${x + 12}" y="${y + 30 + 10 + i * lineH}" font-size="${fs}" fill="${c.text}">${esc(ln)}</text>`)
    })
    return parts.join('')
  }

  const accent = nodeAccentOf(n.type)
  const headerH = 34
  const maxLines = Math.max(1, Math.floor((h - headerH - 14) / 15))
  const parts: string[] = []
  parts.push(`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="12" fill="${BG2}" stroke="${accent}40" stroke-width="1"/>`)
  parts.push(`<line x1="${x + 1}" y1="${y + headerH}" x2="${x + w - 1}" y2="${y + headerH}" stroke="${accent}26" stroke-width="1"/>`)
  parts.push(iconSvg(n.type, x + 10, y + 8, accent))
  parts.push(`<text x="${x + 42}" y="${y + 25}" font-size="13" font-weight="600" fill="${TEXT}">${esc(fit(label, w - 100, 13))}</text>`)
  parts.push(`<text x="${x + w - 10}" y="${y + 25}" font-size="10" fill="${TEXT_3}" text-anchor="end">${esc(meta.label)}</text>`)
  nodeSummary(n, flowName)
    .slice(0, maxLines)
    .forEach((ln, i) => {
      parts.push(`<text x="${x + 12}" y="${y + headerH + 16 + i * 15}" font-size="11" fill="${TEXT_2}">${esc(fit(ln, w - 24, 11))}</text>`)
    })
  return parts.join('')
}

function iconSvg(type: NodeType, x: number, y: number, accent: string): string {
  const frag = ICON_FRAGMENTS[type] ?? DEFAULT_ICON
  return (
    `<rect x="${x}" y="${y}" width="24" height="24" rx="8" fill="none" stroke="${accent}40" stroke-width="1"/>` +
    `<g transform="translate(${x + 5.5}, ${y + 5.5})" stroke="${accent}" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" fill="none">${frag}</g>`
  )
}

function edgeSvg(e: FlowEdge, byId: Map<string, FlowNode>): string {
  const src = byId.get(e.source)
  const tgt = byId.get(e.target)
  if (!src || !tgt) return ''
  const sp = src.position ?? { x: 0, y: 0 }
  const tp = tgt.position ?? { x: 0, y: 0 }
  const ss = nodeSize(src)
  const ts = nodeSize(tgt)
  const x1 = sp.x + ss.w
  const y1 = sp.y + ss.h / 2
  const x2 = tp.x
  const y2 = tp.y + ts.h / 2
  const dx = Math.max(40, Math.abs(x2 - x1) / 2)
  const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`
  const isCond = e.condition !== undefined
  const color = isCond ? (e.condition ? CONDITION_COLORS.yes : CONDITION_COLORS.no) : EDGE
  const marker = isCond ? (e.condition ? 'url(#ds-arrow-yes)' : 'url(#ds-arrow-no)') : 'url(#ds-arrow)'
  let s = `<path d="${d}" fill="none" stroke="${color}" stroke-width="1.5" marker-end="${marker}"/>`
  if (isCond) {
    // 是/否 胶囊标签（与 conditionEdgeProps 的 labelBg 一致）
    const mx = (x1 + x2) / 2
    const my = (y1 + y2) / 2
    const label = e.condition ? '是' : '否'
    s +=
      `<rect x="${mx - 13}" y="${my - 10}" width="26" height="20" rx="5" fill="${color}"/>` +
      `<text x="${mx}" y="${my + 4}" font-size="11" font-weight="600" fill="#ffffff" text-anchor="middle">${label}</text>`
  }
  return s
}

function groupSvg(g: FlowGroup, byId: Map<string, FlowNode>): string | null {
  const members = g.node_ids.map((id) => byId.get(id)).filter((n): n is FlowNode => !!n)
  if (!members.length) return null
  let minX = Infinity
  let minY = Infinity
  let maxX = -Infinity
  let maxY = -Infinity
  for (const n of members) {
    const p = n.position ?? { x: 0, y: 0 }
    const s = nodeSize(n)
    minX = Math.min(minX, p.x)
    minY = Math.min(minY, p.y)
    maxX = Math.max(maxX, p.x + s.w)
    maxY = Math.max(maxY, p.y + s.h)
  }
  const x = minX - GROUP_PAD.left
  const y = minY - GROUP_PAD.top
  const w = maxX - minX + GROUP_PAD.left + GROUP_PAD.right
  const h = g.collapsed ? GROUP_HEADER_H : maxY - minY + GROUP_PAD.top + GROUP_PAD.bottom
  const color = /^#[0-9a-fA-F]{6}$/.test(g.color) ? g.color : '#3b82f6'
  const parts: string[] = []
  if (!g.collapsed) {
    parts.push(`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="8" fill="${color}14" stroke="${color}66" stroke-width="1"/>`)
  }
  // 标题条（顶部圆角，与画布 rounded-t-md 一致）
  const hh = GROUP_HEADER_H
  parts.push(
    `<path d="M ${x} ${y + 8} Q ${x} ${y} ${x + 8} ${y} L ${x + w - 8} ${y} Q ${x + w} ${y} ${x + w} ${y + 8} L ${x + w} ${y + hh} L ${x} ${y + hh} Z" fill="${color}"/>`
  )
  const label = fit(g.label, w - 84, 11)
  parts.push(`<text x="${x + 12}" y="${y + 16}" font-size="11" font-weight="500" fill="#ffffff">${esc(label)}</text>`)
  parts.push(
    `<text x="${x + 12 + textW(label, 11) + 6}" y="${y + 16}" font-size="9" fill="#ffffff" opacity="0.75">${g.node_ids.length}</text>`
  )
  return parts.join('')
}

/* ---------- 主入口：DSL → SVG 字符串 ---------- */

export interface FlowSvgOptions {
  /** 流程名（左上角标题） */
  title: string
  /** 当前版本号（右下角水印） */
  version?: string
  /** 可见的子流程名称，不把显示名写入节点配置。 */
  flows?: { id: number; name: string }[]
}

/** 空画布 / 全部节点被折叠分组隐藏时返回 null */
export function buildFlowSvg(dsl: FlowDSL, opts: FlowSvgOptions): string | null {
  const byId = new Map(dsl.nodes.map((n) => [n.id, n]))
  // 折叠分组成员与相连连线隐藏（与画布 applyVisibility 一致）
  const hidden = new Set(dsl.groups?.filter((g) => g.collapsed).flatMap((g) => g.node_ids) ?? [])
  const visibleNodes = dsl.nodes.filter((n) => !hidden.has(n.id))
  if (!visibleNodes.length) return null

  const placed: { n: FlowNode; x: number; y: number; w: number; h: number }[] = []
  let minX = Infinity
  let minY = Infinity
  let maxX = -Infinity
  let maxY = -Infinity
  for (const n of visibleNodes) {
    const p = n.position ?? { x: 0, y: 0 }
    const s = nodeSize(n)
    placed.push({ n, x: p.x, y: p.y, w: s.w, h: s.h })
    minX = Math.min(minX, p.x)
    minY = Math.min(minY, p.y)
    maxX = Math.max(maxX, p.x + s.w)
    maxY = Math.max(maxY, p.y + s.h)
  }
  const groups: { g: FlowGroup; x: number; y: number; w: number; h: number }[] = []
  for (const g of dsl.groups ?? []) {
    const members = g.node_ids.map((id) => byId.get(id)).filter((n): n is FlowNode => !!n)
    if (!members.length) continue
    let gx = Infinity
    let gy = Infinity
    let gx2 = -Infinity
    let gy2 = -Infinity
    for (const n of members) {
      const s = nodeSize(n)
      const p = n.position ?? { x: 0, y: 0 }
      gx = Math.min(gx, p.x)
      gy = Math.min(gy, p.y)
      gx2 = Math.max(gx2, p.x + s.w)
      gy2 = Math.max(gy2, p.y + s.h)
    }
    const r = {
      x: gx - GROUP_PAD.left,
      y: gy - GROUP_PAD.top,
      w: gx2 - gx + GROUP_PAD.left + GROUP_PAD.right,
      h: gy2 - gy + GROUP_PAD.top + GROUP_PAD.bottom,
    }
    groups.push({ g, ...r })
    minX = Math.min(minX, r.x)
    minY = Math.min(minY, r.y)
    maxX = Math.max(maxX, r.x + r.w)
    maxY = Math.max(maxY, r.y + (g.collapsed ? GROUP_HEADER_H : r.h))
  }

  // 留白：顶部留给标题，右下角留给版本水印
  const PAD = { top: 92, right: 48, bottom: 52, left: 48 }
  const x0 = minX - PAD.left
  const y0 = minY - PAD.top
  const W = Math.ceil(maxX - minX + PAD.left + PAD.right)
  const H = Math.ceil(maxY - minY + PAD.top + PAD.bottom)

  const parts: string[] = []
  parts.push(`<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="${x0} ${y0} ${W} ${H}" font-family="${FONT}">`)
  parts.push(`<defs>`)
  for (const [id, fill] of [
    ['ds-arrow', EDGE],
    ['ds-arrow-yes', CONDITION_COLORS.yes],
    ['ds-arrow-no', CONDITION_COLORS.no],
  ] as const) {
    parts.push(
      `<marker id="${id}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="${fill}"/></marker>`
    )
  }
  parts.push(`</defs>`)
  parts.push(`<rect x="${x0}" y="${y0}" width="${W}" height="${H}" fill="${BG0}"/>`)
  // 64px 细网格（画布 Background Lines 同款）
  const grid: string[] = []
  for (let gx = Math.ceil(x0 / 64) * 64; gx < x0 + W; gx += 64) grid.push(`<line x1="${gx}" y1="${y0}" x2="${gx}" y2="${y0 + H}" />`)
  for (let gy = Math.ceil(y0 / 64) * 64; gy < y0 + H; gy += 64) grid.push(`<line x1="${x0}" y1="${gy}" x2="${x0 + W}" y2="${gy}" />`)
  parts.push(`<g stroke="rgba(255,255,255,0.035)" stroke-width="1">${grid.join('')}</g>`)
  // 分组（底层）→ 连线 → 节点（顶层）
  for (const g of groups) {
    const s = groupSvg(g.g, byId)
    if (s) parts.push(s)
  }
  const visibleIds = new Set(visibleNodes.map((n) => n.id))
  for (const e of dsl.edges) {
    if (hidden.has(e.source) || hidden.has(e.target)) continue
    if (!visibleIds.has(e.source) || !visibleIds.has(e.target)) continue
    parts.push(edgeSvg(e, byId))
  }
  const flowNames = new Map(opts.flows?.map(f => [f.id, f.name] as const))
  for (const p of placed) {
    const flowName = p.n.type === 'subflow' ? flowNames.get(Number(p.n.config?.target_flow_id)) : undefined
    parts.push(nodeSvg(p.n, p.x, p.y, p.w, p.h, flowName))
  }
  // 标题 + 版本水印
  parts.push(`<text x="${x0}" y="${y0 + 30}" font-size="17" font-weight="700" fill="${TEXT}">${esc(fit(opts.title || '未命名流程', W - 200, 17))}</text>`)
  parts.push(`<text x="${x0 + W}" y="${y0 + H - 20}" font-size="11" fill="${TEXT_3}" text-anchor="end">DataSail${opts.version ? ` · v${esc(opts.version)}` : ''}</text>`)
  parts.push(`</svg>`)
  return parts.join('')
}

/* ---------- 下载与 PNG 转换（浏览器原生能力，无新依赖） ---------- */

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  // 大图（数百节点）下载需要一点时间读取 blob，晚点再回收 URL
  setTimeout(() => URL.revokeObjectURL(url), 10000)
}

/** SVG blob → PNG blob（Image + drawImage + toBlob）；任何一步失败返回 null（调用方降级） */
async function svgToPng(svg: string, scale = 2): Promise<Blob | null> {
  try {
    const m = /<svg[^>]*width="(\d+(?:\.\d+)?)"[^>]*height="(\d+(?:\.\d+)?)"/.exec(svg)
    if (!m) return null
    const w = parseFloat(m[1])
    const h = parseFloat(m[2])
    if (!w || !h) return null
    const url = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml;charset=utf-8' }))
    try {
      const img = await new Promise<HTMLImageElement>((res, rej) => {
        const im = new Image()
        im.onload = () => res(im)
        im.onerror = () => rej(new Error('svg decode failed'))
        im.src = url
      })
      const canvas = document.createElement('canvas')
      canvas.width = Math.ceil(w * scale)
      canvas.height = Math.ceil(h * scale)
      const ctx = canvas.getContext('2d')
      if (!ctx) return null
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
      return await new Promise<Blob | null>((res) => canvas.toBlob(res, 'image/png'))
    } finally {
      setTimeout(() => URL.revokeObjectURL(url), 5000)
    }
  } catch {
    return null
  }
}

export interface ExportImageResult {
  /** SVG 是否已下载 */
  svg: boolean
  /** PNG 是否已下载（false = 转换失败已降级为仅 SVG） */
  png: boolean
}

/** 导出图片：先下载 .svg，再尽力转 .png；空画布返回 { svg: false, png: false } */
export async function exportFlowImage(dsl: FlowDSL, opts: FlowSvgOptions & { filename: string }): Promise<ExportImageResult> {
  const svg = buildFlowSvg(dsl, opts)
  if (!svg) return { svg: false, png: false }
  downloadBlob(new Blob([svg], { type: 'image/svg+xml;charset=utf-8' }), `${opts.filename}.svg`)
  const png = await svgToPng(svg)
  if (png) downloadBlob(png, `${opts.filename}.png`)
  return { svg: true, png: !!png }
}
