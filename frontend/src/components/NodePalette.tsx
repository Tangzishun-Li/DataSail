import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useReactFlow } from '@xyflow/react'
import type { NodeCategory, NodeType } from '../types'
import { NODE_CATEGORY_LABEL, NODE_META } from '../types'
import { NODE_ICONS, DEFAULT_ICON } from './FlowNodeCard'
import { newId } from '../lib/dsl'
import { NODE_SIZE } from '../lib/layout'
import type { NodeUsage } from '../lib/nodeUsage'
import { clearNodeUsage, readNodeUsage, sortByNodeUsage } from '../lib/nodeUsage'
import { PALETTE_STEP_MIME, paletteNodeData, searchPalette } from '../lib/paletteSteps'
import type { PaletteStepId } from '../lib/paletteSteps'

const ORDER: NodeCategory[] = ['input', 'process', 'output']

/** 分类装饰色（输入/处理/输出），用于分组标题色点 */
const CATEGORY_COLOR: Record<NodeCategory, string> = {
  input: '#3b82f6',
  process: '#22c55e',
  output: '#a78bfa',
}

const STEP_ICONS: Record<PaletteStepId, string> = {
  filter: 'M2 3h12L9.5 8v4l-3 1.5V8Z',
  map: 'M2 3h5M2 8h3M2 13h5M7 8h7M11 5l3 3-3 3',
  compute: 'M2 6h9M12 2h-1Q8 2 7 8T3 14H2M10 10l4 4M14 10l-4 4',
  aggregate: 'M3 3h10M3 7h6M3 11h6M11 10h3M11 13h3',
  dedup: 'M4 11H2V2h9v2M5 5h9v9H5ZM7.5 9.5l1.5 1.5 3-3',
  sort: 'M4 2v12M1.5 11.5 4 14l2.5-2.5M8 3h6M8 7h4M8 11h2',
}

// 点击添加时的级联偏移：避免新节点完全叠在旧节点上
let clickCounter = 0
const CASCADE_STEP = 28
const CASCADE_WRAP = 6

export default function NodePalette() {
  const { screenToFlowPosition, getNodes } = useReactFlow()
  const [query, setQuery] = useState('')
  const [stepsOpen, setStepsOpen] = useState(true)
  const listRef = useRef<HTMLDivElement>(null)
  const lastClickPos = useRef<{ x: number; y: number } | null>(null)
  const [usage, setUsage] = useState<NodeUsage>(readNodeUsage)
  const [dragging, setDragging] = useState<NodeType | PaletteStepId | null>(null)

  const addNode = useCallback(
    (type: NodeType, screenPos?: { x: number; y: number }, stepId?: string) => {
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
        data: paletteNodeData(type, stepId),
      }
      window.dispatchEvent(new CustomEvent('datasail:add-node', { detail: node }))
      // 使用计数统一在画布侧 'datasail:add-node' 回调递增（点击/拖放三路都经过），
      // 完成后广播刷新本面板排序
    },
    [screenToFlowPosition, getNodes]
  )

  // Run53-E：画布侧添加成功后广播刷新（计数只写 localStorage，这里同步回状态驱动组内排序）
  useEffect(() => {
    const onUsageChanged = () => setUsage(readNodeUsage())
    window.addEventListener('datasail:node-usage-changed', onUsageChanged)
    return () => window.removeEventListener('datasail:node-usage-changed', onUsageChanged)
  }, [])

  const onDragStart = (event: React.DragEvent, type: NodeType, stepId?: PaletteStepId) => {
    event.dataTransfer.setData('application/datasail-node', type)
    if (stepId) event.dataTransfer.setData(PALETTE_STEP_MIME, stepId)
    event.dataTransfer.effectAllowed = 'move'
    setDragging(stepId ?? type)
  }

  const onDrop = useCallback(
    (event: React.DragEvent) => {
      event.preventDefault()
      setDragging(null)
      const type = event.dataTransfer.getData('application/datasail-node') as NodeType
      if (!Object.hasOwn(NODE_META, type)) return
      addNode(type, { x: event.clientX, y: event.clientY }, event.dataTransfer.getData(PALETTE_STEP_MIME))
    },
    [addNode]
  )

  const clearUsage = useCallback(() => {
    clearNodeUsage()
    setUsage({})
  }, [])

  const { groups, steps, operation } = useMemo(() => {
    const results = searchPalette(query)
    for (const cat of ORDER) results.groups[cat] = sortByNodeUsage(results.groups[cat])
    return results
  }, [query, usage])

  const searching = Boolean(query.trim())
  const search = (value: string) => {
    setQuery(value)
    if (listRef.current) listRef.current.scrollTop = 0
  }

  return (
    <div
      data-testid="node-palette"
      className="flex h-full w-60 shrink-0 flex-col border-r border-[var(--border)] bg-[var(--bg-panel)]"
      onDragOver={(e) => e.preventDefault()}
      onDrop={onDrop}
    >
      <div className="ds-panel-head border-b border-transparent p-3">
        <div className="mb-2 flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-[12px] font-semibold text-[var(--text)]">
            <span className="flex h-5 w-5 items-center justify-center rounded-md border border-[var(--border)] bg-[var(--bg2)] text-[var(--text-3)]">
              <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
                <rect x="1.5" y="1.5" width="4" height="4" rx="1" stroke="currentColor" strokeWidth="1.2" />
                <rect x="6.5" y="6.5" width="4" height="4" rx="1" stroke="currentColor" strokeWidth="1.2" />
                <path d="M5.5 3.5h1.5a1.5 1.5 0 0 1 1.5 1.5v1.5" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
              </svg>
            </span>
            节点库
          </div>
          {Object.keys(usage).length > 0 && (
            <button
              type="button"
              data-testid="clear-usage"
              onClick={clearUsage}
              className="rounded px-1.5 py-0.5 text-[10px] text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
              title="清空节点使用次数统计（常用优先排序恢复默认顺序）"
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
            type="search"
            className="input pl-8"
            aria-label="搜索节点或步骤"
            placeholder="搜索节点或步骤…"
            value={query}
            onChange={(e) => search(e.target.value)}
          />
        </div>
      </div>
      <div ref={listRef} className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
        {steps.length > 0 && (
          <div>
            {searching ? (
              <div className="mb-1.5 px-1 text-[11px] font-semibold text-[var(--text-2)]">匹配的步骤</div>
            ) : (
              <button
                type="button"
                aria-expanded={stepsOpen}
                onClick={() => setStepsOpen((open) => !open)}
                className="flex w-full items-center justify-between px-1 text-[11px] font-semibold text-[var(--text-2)] hover:text-[var(--text)]"
              >
                常用步骤
                <svg aria-hidden width="12" height="12" viewBox="0 0 12 12" className={stepsOpen ? '' : '-rotate-90'}>
                  <path d="m3 4.5 3 3 3-3" fill="none" stroke="currentColor" strokeLinecap="round" strokeWidth="1.3" />
                </svg>
              </button>
            )}
            {(searching || stepsOpen) && (
              <div className={searching ? 'space-y-1.5' : 'mt-1.5 grid grid-cols-2 gap-1.5'}>
                {steps.map((step) => (
                  <button
                    key={step.id}
                    type="button"
                    draggable
                    onDragStart={(e) => onDragStart(e, 'transform', step.id)}
                    onDragEnd={() => setDragging(null)}
                    onClick={() => addNode('transform', undefined, step.id)}
                    title={`添加「${step.label}」步骤，${step.hint}`}
                    className={`flex w-full min-w-0 cursor-grab select-none items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--bg2)] px-2 py-1.5 text-left text-[12px] font-medium text-[var(--text)] transition-colors hover:border-[var(--accent)] hover:bg-[var(--accent-soft)] active:cursor-grabbing ${dragging === step.id ? 'opacity-40' : ''}`}
                  >
                    <svg aria-hidden width="14" height="14" viewBox="0 0 16 16" fill="none" className="shrink-0 text-[var(--text-info)]">
                      <path d={STEP_ICONS[step.id]} stroke="currentColor" strokeWidth="1.45" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                    <span>
                      {step.label}
                      {searching && <span className="mt-0.5 block text-[11px] font-normal leading-snug text-[var(--text-3)]">{step.hint}</span>}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
        {ORDER.map((cat) => {
          const types = groups[cat]
          if (types.length === 0) return null
          // 分组内存在使用过的节点（count>0）时，标题区显示「常用」徽标
          const groupHot = types.some((t) => (usage[t] ?? 0) > 0)
          return (
            <div key={cat} data-testid={`palette-group-${cat}`}>
              <div className="mb-1.5 flex items-center gap-1.5 px-1">
                <span
                  className="inline-block h-1.5 w-1.5 shrink-0 rounded-full"
                  style={{ background: CATEGORY_COLOR[cat], boxShadow: `0 0 5px ${CATEGORY_COLOR[cat]}55` }}
                />
                <span className="text-[10px] font-semibold tracking-wider text-[var(--text-3)]">
                  {NODE_CATEGORY_LABEL[cat]}
                </span>
                {groupHot && (
                  <span
                    data-testid={`palette-group-common-${cat}`}
                    className="shrink-0 rounded-full border border-[color-mix(in_srgb,var(--accent)_35%,transparent)] bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] px-1.5 py-px text-[9px] font-medium text-[var(--text-info)]"
                  >
                    常用
                  </span>
                )}
                <span className="ml-auto shrink-0 rounded-full border border-[var(--border)] bg-[var(--bg-card)] px-1.5 py-px text-[9px] tabular-nums text-[var(--text-3)]">
                  {types.length}
                </span>
              </div>
              <div className="space-y-1.5">
                {types.map((type) => {
                  const meta = NODE_META[type]
                  const floated = (usage[type] ?? 0) > 0
                  // 从「普通」跨入「常用」时更换 key 重挂载，播放上浮入场动画
                  const itemKey = `${type}:${floated ? 'floated' : 'plain'}`
                  return (
                    <button
                      type="button"
                      key={itemKey}
                      data-node-type={type}
                      draggable
                      onDragStart={(e) => onDragStart(e, type)}
                      onDragEnd={() => setDragging(null)}
                      onClick={() => addNode(type)}
                      className={`card card-hover relative block w-full cursor-grab select-none overflow-hidden px-3 py-2 text-left active:cursor-grabbing motion-reduce:transition-none ${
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
                      <span
                        aria-hidden
                        className="absolute inset-y-0 left-0 w-[3px]"
                        style={{ background: meta.color, opacity: 0.72 }}
                      />
                      <span className="flex items-center gap-2">
                        {/* 节点库条目 14px 线性 SVG 图标（与画布节点卡片同源，随节点类型色渲染；无对应图标的类型用默认方块占位） */}
                        <span
                          className="flex h-[22px] w-[22px] shrink-0 items-center justify-center rounded-[7px]"
                          style={{
                            color: meta.color,
                            background: `${meta.color}18`,
                            border: `1px solid ${meta.color}33`,
                          }}
                          aria-hidden="true"
                        >
                          {NODE_ICONS[type] ? (
                            <svg
                              width="13"
                              height="13"
                              viewBox="0 0 14 14"
                              fill="none"
                              stroke="currentColor"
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
                            key={usage[type] ?? 0}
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
                      </span>
                      <span className="mt-0.5 block pl-6 text-[11px] leading-snug text-[var(--text-3)]">
                        {type === 'transform' && operation ? `添加后，在「操作」里选择「${operation}」` : meta.description}
                      </span>
                    </button>
                  )
                })}
              </div>
            </div>
          )
        })}
        {searching && !steps.length && !ORDER.some((c) => groups[c].length) && (
          <div className="flex flex-col items-center gap-2 px-3 py-8 text-center">
            <span className="flex h-9 w-9 items-center justify-center rounded-full border border-dashed border-[var(--border)] text-[var(--text-3)]">
              <svg width="14" height="14" viewBox="0 0 12 12" fill="none">
                <circle cx="5.2" cy="5.2" r="3.4" stroke="currentColor" strokeWidth="1.2" />
                <path d="M7.8 7.8L10.2 10.2" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
              </svg>
            </span>
            <div className="text-xs text-[var(--text-3)]">未找到匹配的节点或步骤</div>
            <div className="flex flex-wrap justify-center gap-2">
              {['导入 Excel', '计算一列', '按列分组'].map((example) => (
                <button key={example} type="button" onClick={() => search(example)} className="rounded bg-[var(--accent-soft)] px-2 py-1 text-[11px] text-[var(--text-info)]">
                  {example}
                </button>
              ))}
            </div>
            <button type="button" onClick={() => search('')} className="text-[11px] text-[var(--text-2)] underline">查看全部节点</button>
          </div>
        )}
      </div>
      <div className="border-t border-[var(--border)] bg-[color-mix(in_srgb,var(--bg2)_45%,transparent)] p-3">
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
