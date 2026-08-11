import { useCallback, useMemo, useRef, useState } from 'react'
import { useReactFlow } from '@xyflow/react'
import type { NodeCategory, NodeType } from '../types'
import { NODE_CATEGORY_LABEL, NODE_META } from '../types'
import { NODE_ICONS, DEFAULT_ICON } from './FlowNodeCard'
import { newId, nodeDefaults } from '../lib/dsl'
import { NODE_SIZE } from '../lib/layout'

const ORDER: NodeCategory[] = ['input', 'process', 'output']

/** 分类装饰色（输入/处理/输出），用于分组标题色点 */
const CATEGORY_COLOR: Record<NodeCategory, string> = {
  input: '#3b82f6',
  process: '#22c55e',
  output: '#a78bfa',
}

// 点击添加时的级联偏移：避免新节点完全叠在旧节点上
let clickCounter = 0
const CASCADE_STEP = 28
const CASCADE_WRAP = 6

/* ---------- 最近使用统计（localStorage）：同组内按点击次数轻微上浮 ---------- */
const USAGE_KEY = 'datasail:node_usage'
/** 有效点击 ≥ 该值才算「常用」，参与组内上浮排序 */
const FLOAT_THRESHOLD = 2
/** 30 天自然衰减：距上次使用每满 30 天，有效次数减半 */
const DECAY_DAYS = 30

interface UsageEntry {
  c: number
  t: number
}
type UsageMap = Partial<Record<NodeType, UsageEntry>>

function readUsage(): UsageMap {
  try {
    const raw = localStorage.getItem(USAGE_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw) as Record<string, unknown>
    const out: UsageMap = {}
    for (const [k, v] of Object.entries(parsed)) {
      const e = v as UsageEntry | null
      if (k in NODE_META && e && typeof e.c === 'number' && typeof e.t === 'number') {
        out[k as NodeType] = { c: e.c, t: e.t }
      }
    }
    return out
  } catch {
    return {}
  }
}

function recordUsage(type: NodeType) {
  try {
    const usage = readUsage()
    const prev = usage[type]
    usage[type] = { c: (prev?.c ?? 0) + 1, t: Date.now() }
    localStorage.setItem(USAGE_KEY, JSON.stringify(usage))
  } catch {
    /* localStorage 不可用时静默降级：仅本次会话不排序 */
  }
}

function effectiveCount(e: UsageEntry | undefined): number {
  if (!e || e.c <= 0) return 0
  const days = (Date.now() - e.t) / 86_400_000
  if (days <= 0) return e.c
  // 按整 30 天桶衰减：每满 30 天有效次数减半（避免连续衰减让刚点击的节点略低于阈值）
  return e.c * Math.pow(0.5, Math.floor(days / DECAY_DAYS))
}

/** 同组内轻微上浮：达到阈值的节点按有效次数降序置顶，其余保持声明顺序（稳定排序） */
function sortByUsage(types: NodeType[], usage: UsageMap): NodeType[] {
  return [...types].sort((a, b) => {
    const ea = effectiveCount(usage[a])
    const eb = effectiveCount(usage[b])
    const fa = ea >= FLOAT_THRESHOLD
    const fb = eb >= FLOAT_THRESHOLD
    if (fa !== fb) return fa ? -1 : 1
    if (fa && fb) return eb - ea
    return 0
  })
}

export default function NodePalette() {
  const { screenToFlowPosition, getNodes } = useReactFlow()
  const [query, setQuery] = useState('')
  const lastClickPos = useRef<{ x: number; y: number } | null>(null)
  const [usage, setUsage] = useState<UsageMap>(readUsage)
  /** 拖拽中的节点类型：源卡片半透明 + 底部画布提示 */
  const [dragging, setDragging] = useState<NodeType | null>(null)

  const addNode = useCallback(
    (type: NodeType, screenPos?: { x: number; y: number }) => {
      let position: { x: number; y: number }
      if (screenPos) {
        // 拖放：节点中心对准鼠标位置
        const p = screenToFlowPosition(screenPos)
        const size = NODE_SIZE[type] ?? { w: 190, h: 80 }
        position = { x: p.x - size.w / 2, y: p.y - size.h / 2 }
        clickCounter = 0
      } else {
        // 点击：从上次点击位置级联偏移；首次点击落在画布常见起点
        const base = lastClickPos.current ?? { x: 120, y: 100 }
        const step = clickCounter % CASCADE_WRAP
        position = {
          x: base.x + step * CASCADE_STEP,
          y: base.y + step * CASCADE_STEP,
        }
        // Run 12：自动避让——与已有节点重叠时逐行下移，避免新节点盖住旧节点
        const size = NODE_SIZE[type] ?? { w: 190, h: 80 }
        const GAP = 24
        const existing = getNodes().map((n) => ({
          x: n.position.x,
          y: n.position.y,
          w: NODE_SIZE[(n.data as { nodeType?: NodeType })?.nodeType ?? 'start']?.w ?? 190,
          h: NODE_SIZE[(n.data as { nodeType?: NodeType })?.nodeType ?? 'start']?.h ?? 80,
        }))
        const overlaps = (p: { x: number; y: number }) =>
          existing.some(
            (e) => p.x < e.x + e.w + GAP && p.x + size.w + GAP > e.x && p.y < e.y + e.h + GAP && p.y + size.h + GAP > e.y
          )
        let guard = 0
        while (overlaps(position) && guard < 60) {
          position = { x: position.x, y: position.y + size.h + GAP }
          guard += 1
        }
        clickCounter += 1
      }
      // 对齐 16px 网格
      position = { x: Math.round(position.x / 16) * 16, y: Math.round(position.y / 16) * 16 }
      lastClickPos.current = position

      const node = {
        id: newId(),
        type: 'flowNode',
        position,
        data: {
          label: NODE_META[type].label,
          nodeType: type,
          config: nodeDefaults(type),
        },
      }
      window.dispatchEvent(new CustomEvent('datasail:add-node', { detail: node }))
      // 最近使用统计：点击与拖放都算一次使用
      recordUsage(type)
      setUsage(readUsage())
    },
    [screenToFlowPosition, getNodes]
  )

  const onDragStart = (event: React.DragEvent, type: NodeType) => {
    event.dataTransfer.setData('application/datasail-node', type)
    event.dataTransfer.effectAllowed = 'move'
    setDragging(type)
  }

  const onDrop = useCallback(
    (event: React.DragEvent) => {
      event.preventDefault()
      setDragging(null)
      const type = event.dataTransfer.getData('application/datasail-node') as NodeType
      if (!type) return
      addNode(type, { x: event.clientX, y: event.clientY })
    },
    [addNode]
  )

  const clearUsage = useCallback(() => {
    try {
      localStorage.removeItem(USAGE_KEY)
    } catch {
      /* ignore */
    }
    setUsage({})
  }, [])

  const groups = useMemo(() => {
    const q = query.trim().toLowerCase()
    const g: Record<NodeCategory, NodeType[]> = { input: [], process: [], output: [] }
    for (const [type, meta] of Object.entries(NODE_META) as [NodeType, (typeof NODE_META)[NodeType]][]) {
      if (q && !meta.label.toLowerCase().includes(q) && !meta.description.toLowerCase().includes(q)) continue
      g[meta.category].push(type)
    }
    // D5：组内按「最近使用」轻微上浮高频节点
    for (const cat of ORDER) g[cat] = sortByUsage(g[cat], usage)
    return g
  }, [query, usage])

  return (
    <div
      data-testid="node-palette"
      className="flex h-full w-60 shrink-0 flex-col border-r border-[var(--border)] bg-[var(--bg-panel)]"
      onDragOver={(e) => e.preventDefault()}
      onDrop={onDrop}
    >
      <div className="border-b border-[var(--border)] p-3">
        <div className="mb-2 flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-[12px] font-semibold text-[var(--text)]">
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none" className="text-[var(--text-3)]">
              <rect x="1.5" y="1.5" width="4" height="4" rx="1" stroke="currentColor" strokeWidth="1.2" />
              <rect x="6.5" y="6.5" width="4" height="4" rx="1" stroke="currentColor" strokeWidth="1.2" />
              <path d="M5.5 3.5h1.5a1.5 1.5 0 0 1 1.5 1.5v1.5" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
            </svg>
            节点库
          </div>
          {Object.keys(usage).length > 0 && (
            <button
              type="button"
              data-testid="clear-usage"
              onClick={clearUsage}
              className="rounded px-1.5 py-0.5 text-[10px] text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
              title="清空节点使用次数统计（超 30 天未使用的节点自动衰减）"
              aria-label="清空节点使用统计"
            >
              清空统计
            </button>
          )}
        </div>
        <div className="relative">
          <svg
            width="12"
            height="12"
            viewBox="0 0 12 12"
            fill="none"
            className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
          >
            <circle cx="5.2" cy="5.2" r="3.4" stroke="currentColor" strokeWidth="1.2" />
            <path d="M7.8 7.8L10.2 10.2" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
          </svg>
          <input
            className="input pl-8"
            placeholder="搜索节点…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
      </div>
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
        {ORDER.map((cat) => {
          const types = groups[cat]
          if (types.length === 0) return null
          return (
            <div key={cat}>
              <div className="mb-1.5 flex items-center gap-1.5 px-1">
                <span
                  className="inline-block h-1.5 w-1.5 shrink-0 rounded-full"
                  style={{ background: CATEGORY_COLOR[cat], boxShadow: `0 0 5px ${CATEGORY_COLOR[cat]}55` }}
                />
                <span className="text-[10px] font-semibold tracking-wider text-[var(--text-3)]">
                  {NODE_CATEGORY_LABEL[cat]}
                </span>
                <span className="ml-auto shrink-0 rounded-full border border-[var(--border)] bg-[var(--bg-card)] px-1.5 py-px text-[9px] tabular-nums text-[var(--text-3)]">
                  {types.length}
                </span>
              </div>
              <div className="space-y-1.5">
                {types.map((type) => {
                  const meta = NODE_META[type]
                  const floated = effectiveCount(usage[type]) >= FLOAT_THRESHOLD
                  // 从「普通」跨入「常用」时更换 key 重挂载，播放上浮入场动画
                  const itemKey = `${type}:${floated ? 'floated' : 'plain'}`
                  return (
                    <div
                      key={itemKey}
                      data-node-type={type}
                      draggable
                      onDragStart={(e) => onDragStart(e, type)}
                      onDragEnd={() => setDragging(null)}
                      onClick={() => addNode(type)}
                      className={`card card-hover cursor-grab select-none px-3 py-2 active:cursor-grabbing motion-reduce:transition-none ${
                        floated ? 'ds-slide-up' : ''
                      } ${
                        dragging
                          ? dragging === type
                            ? 'opacity-40 ring-2 ring-[color-mix(in_srgb,var(--accent)_45%,transparent)]'
                            : 'opacity-50'
                          : ''
                      }`}
                      title={`点击添加到画布，或拖拽到指定位置（${meta.description}）`}
                    >
                      <div className="flex items-center gap-2">
                        {/* 节点库条目 14px 线性 SVG 图标（与画布节点卡片同源，随节点类型色渲染；无对应图标的类型用默认方块占位） */}
                        <span className="flex h-4 w-4 shrink-0 items-center justify-center" aria-hidden="true">
                          {NODE_ICONS[type] ? (
                            <svg
                              width="14"
                              height="14"
                              viewBox="0 0 14 14"
                              fill="none"
                              stroke={meta.color}
                              strokeWidth="1.4"
                              strokeLinecap="round"
                              strokeLinejoin="round"
                            >
                              {NODE_ICONS[type] ?? DEFAULT_ICON}
                            </svg>
                          ) : (
                            <span className="inline-block h-2.5 w-2.5 rounded-[3px] border border-[var(--border)] bg-[var(--bg-card)]" />
                          )}
                        </span>
                        <span className="truncate text-[13px] font-medium text-[var(--text)]">{meta.label}</span>
                        {floated && (
                          <span
                            key={usage[type]?.c ?? 0}
                            className="ds-check ml-auto flex shrink-0 items-center gap-0.5 rounded-full border border-[color-mix(in_srgb,var(--accent)_35%,transparent)] bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] px-1.5 py-px text-[9px] font-medium text-[var(--text-info)] motion-reduce:animate-none"
                          >
                            <svg width="7" height="7" viewBox="0 0 8 8" fill="none">
                              <path
                                d="M4 0.8l0.9 2.3 2.3 0.9-2.3 0.9L4 7.2 3.1 4.9 0.8 4l2.3-0.9L4 0.8z"
                                fill="currentColor"
                              />
                            </svg>
                            常用
                          </span>
                        )}
                      </div>
                      <div className="mt-0.5 pl-6 text-[11px] leading-snug text-[var(--text-3)]">{meta.description}</div>
                    </div>
                  )
                })}
              </div>
            </div>
          )
        })}
        {query && !ORDER.some((c) => groups[c].length) && (
          <div className="px-2 py-6 text-center text-xs text-[var(--text-3)]">未找到匹配的节点</div>
        )}
      </div>
      <div className="border-t border-[var(--border)] p-3">
        {dragging ? (
          <div className="ds-pop flex items-center gap-1.5 rounded-md border border-[color-mix(in_srgb,var(--accent)_35%,transparent)] bg-[var(--accent-soft)] px-2.5 py-2 text-[11px] text-[var(--text-info)] motion-reduce:animate-none">
            <svg width="11" height="11" viewBox="0 0 12 12" fill="none" className="shrink-0">
              <rect x="1.5" y="1.5" width="9" height="9" rx="2" stroke="currentColor" strokeWidth="1.2" />
              <path d="M6 3.5v5M3.5 6h5" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
            </svg>
            松开放置到画布（自动对齐 16px 网格）
          </div>
        ) : (
          <div className="hint">点击添加（自动错位排列），或拖到画布指定位置（自动对齐网格）</div>
        )}
      </div>
    </div>
  )
}
