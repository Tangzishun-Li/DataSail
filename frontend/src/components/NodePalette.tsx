import { useCallback, useMemo, useRef, useState } from 'react'
import { useReactFlow } from '@xyflow/react'
import type { NodeCategory, NodeType } from '../types'
import { NODE_CATEGORY_LABEL, NODE_META } from '../types'
import { newId, nodeDefaults } from '../lib/dsl'
import { NODE_SIZE } from '../lib/layout'

const ORDER: NodeCategory[] = ['input', 'process', 'output']

// 点击添加时的级联偏移：避免新节点完全叠在旧节点上
let clickCounter = 0
const CASCADE_STEP = 28
const CASCADE_WRAP = 6

export default function NodePalette() {
  const { screenToFlowPosition, getNodes } = useReactFlow()
  const [query, setQuery] = useState('')
  const lastClickPos = useRef<{ x: number; y: number } | null>(null)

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
    },
    [screenToFlowPosition, getNodes]
  )

  const onDragStart = (event: React.DragEvent, type: NodeType) => {
    event.dataTransfer.setData('application/datasail-node', type)
    event.dataTransfer.effectAllowed = 'move'
  }

  const onDrop = useCallback(
    (event: React.DragEvent) => {
      event.preventDefault()
      const type = event.dataTransfer.getData('application/datasail-node') as NodeType
      if (!type) return
      addNode(type, { x: event.clientX, y: event.clientY })
    },
    [addNode]
  )

  const groups = useMemo(() => {
    const q = query.trim().toLowerCase()
    const g: Record<NodeCategory, NodeType[]> = { input: [], process: [], output: [] }
    for (const [type, meta] of Object.entries(NODE_META) as [NodeType, (typeof NODE_META)[NodeType]][]) {
      if (q && !meta.label.toLowerCase().includes(q) && !meta.description.toLowerCase().includes(q)) continue
      g[meta.category].push(type)
    }
    return g
  }, [query])

  return (
    <div
      className="flex h-full w-60 shrink-0 flex-col border-r border-[#333338] bg-[#1c1c1f]"
      onDragOver={(e) => e.preventDefault()}
      onDrop={onDrop}
    >
      <div className="border-b border-[#333338] p-3">
        <div className="label mb-2">节点库</div>
        <input
          className="input"
          placeholder="搜索节点…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
        {ORDER.map((cat) => {
          const types = groups[cat]
          if (types.length === 0) return null
          return (
            <div key={cat}>
              <div className="mb-1.5 px-1 text-[10px] font-semibold uppercase tracking-wider text-[#6f6f78]">
                {NODE_CATEGORY_LABEL[cat]}
              </div>
              <div className="space-y-1.5">
                {types.map((type) => {
                  const meta = NODE_META[type]
                  return (
                    <div
                      key={type}
                      draggable
                      onDragStart={(e) => onDragStart(e, type)}
                      onClick={() => addNode(type)}
                      className="group cursor-grab rounded-md border border-[#333338] bg-[#232327] px-3 py-2 transition-colors hover:border-[#4a4a52] hover:bg-[#2b2b30] active:cursor-grabbing"
                      title={`点击添加到画布，或拖拽到指定位置（${meta.description}）`}
                    >
                      <div className="flex items-center gap-2">
                        <span className="inline-block h-2 w-2 rounded-full" style={{ background: meta.color }} />
                        <span className="text-[13px] font-medium text-[#e4e4e7]">{meta.label}</span>
                      </div>
                      <div className="mt-0.5 pl-4 text-[11px] leading-snug text-[#6f6f78]">{meta.description}</div>
                    </div>
                  )
                })}
              </div>
            </div>
          )
        })}
        {query && !ORDER.some((c) => groups[c].length) && (
          <div className="px-2 py-6 text-center text-xs text-[#6f6f78]">未找到匹配的节点</div>
        )}
      </div>
      <div className="border-t border-[#333338] p-3">
        <div className="hint">点击添加（自动错位排列），或拖到画布指定位置（自动对齐网格）</div>
      </div>
    </div>
  )
}
