import { Handle, Position } from '@xyflow/react'
import { NODE_META } from '../types'
import type { RFNodeData } from '../lib/dsl'

export default function FlowNodeCard({ data, selected }: { data: RFNodeData; selected?: boolean }) {
  const meta = NODE_META[data.nodeType]
  return (
    <div
      className={`min-w-[180px] rounded-lg border-2 bg-white shadow-md ${
        selected ? 'border-blue-500 ring-2 ring-blue-200' : 'border-gray-200'
      }`}
      style={{ borderColor: selected ? '#3b82f6' : undefined }}
    >
      <Handle type="target" position={Position.Left} />
      <div className="flex items-center gap-2 px-3 py-2" style={{ borderBottom: `3px solid ${meta.color}` }}>
        <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: meta.color }} />
        <span className="text-sm font-semibold text-gray-800">{data.label || meta.label}</span>
      </div>
      <div className="px-3 py-2 text-xs text-gray-500">
        <div>{meta.label}</div>
        {data.nodeType === 'sql_source' && data.config?.sql && (
          <div className="mt-1 max-h-10 overflow-hidden rounded bg-gray-50 p-1 font-mono text-[10px] text-gray-600">
            {data.config.sql}
          </div>
        )}
        {data.nodeType === 'transform' && (
          <div className="mt-1 text-[10px] text-gray-400">操作: {data.config?.operation}</div>
        )}
        {data.nodeType === 'branch' && (
          <div className="mt-1 max-h-10 overflow-hidden font-mono text-[10px] text-gray-600">
            {data.config?.condition}
          </div>
        )}
        {data.nodeType === 'output' && (
          <div className="mt-1 text-[10px] text-gray-400">字段: {(data.config?.fields || []).length} 个</div>
        )}
      </div>
      <Handle type="source" position={Position.Right} />
    </div>
  )
}
