import { useCallback } from 'react'
import { useReactFlow } from '@xyflow/react'
import type { NodeType } from '../types'
import { NODE_META } from '../types'
import { newId, nodeDefaults } from '../lib/dsl'

export default function NodePalette() {
  const { screenToFlowPosition } = useReactFlow()

  const onDragStart = (event: React.DragEvent, type: NodeType) => {
    event.dataTransfer.setData('application/datasail-node', type)
    event.dataTransfer.effectAllowed = 'move'
  }

  const onDrop = useCallback(
    (event: React.DragEvent) => {
      event.preventDefault()
      const type = event.dataTransfer.getData('application/datasail-node') as NodeType
      if (!type) return
      const position = screenToFlowPosition({ x: event.clientX, y: event.clientY })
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
      // 通过自定义事件交给画布（需要 setNodes 实例）
      window.dispatchEvent(new CustomEvent('datasail:add-node', { detail: node }))
    },
    [screenToFlowPosition]
  )

  return (
    <div
      className="w-56 shrink-0 space-y-2 border-r border-gray-200 bg-gray-50 p-3"
      onDragOver={(e) => e.preventDefault()}
      onDrop={onDrop}
    >
      <div className="text-xs font-semibold text-gray-500">节点库（拖拽到画布）</div>
      {(Object.keys(NODE_META) as NodeType[]).map((type) => {
        const meta = NODE_META[type]
        return (
          <div
            key={type}
            draggable
            onDragStart={(e) => onDragStart(e, type)}
            className="cursor-grab rounded-lg border border-gray-200 bg-white p-3 shadow-sm transition hover:shadow-md"
          >
            <div className="flex items-center gap-2">
              <span className="inline-block h-3 w-3 rounded-full" style={{ background: meta.color }} />
              <span className="text-sm font-medium text-gray-800">{meta.label}</span>
            </div>
            <div className="mt-1 text-xs text-gray-400">{meta.description}</div>
          </div>
        )
      })}
    </div>
  )
}
