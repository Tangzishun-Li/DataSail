import { Handle, Position } from '@xyflow/react'
import { NODE_META } from '../types'
import type { RFNodeData } from '../lib/dsl'

export default function FlowNodeCard({ data, selected }: { data: RFNodeData; selected?: boolean }) {
  const meta = NODE_META[data.nodeType]
  // P1-2：定位反馈——data.flash 为时间戳时以 key 重挂载，触发描边闪烁动画（清除后回到静态 key，不反复重挂）
  const flashKey = data.flash ?? 'static'
  return (
    <div
      key={flashKey}
      className={`rounded-lg border bg-[#232327] shadow-[0_2px_10px_rgba(0,0,0,0.45)] transition-colors ${
        data.flash ? 'node-flash' : ''
      } ${selected ? 'border-[#3b82f6] ring-2 ring-[#3b82f6]/25' : 'border-[#333338] hover:border-[#4a4a52]'}`}
      style={{ minWidth: 190, maxWidth: 320 }}
    >
      <Handle type="target" position={Position.Left} />
      <div className="flex items-center gap-2 border-b border-[#333338] px-3 py-2">
        <span className="inline-block h-2 w-2 shrink-0 rounded-full" style={{ background: meta.color }} />
        <span className="truncate text-[13px] font-semibold text-[#e4e4e7]">{data.label || meta.label}</span>
        <span className="ml-auto shrink-0 text-[10px] text-[#6f6f78]">{meta.label}</span>
      </div>
      <div className="px-3 py-2 text-xs text-[#a1a1aa]">
        <NodeSummary data={data} />
      </div>
      <Handle type="source" position={Position.Right} />
    </div>
  )
}

function NodeSummary({ data }: { data: RFNodeData }) {
  const cfg = data.config || {}
  switch (data.nodeType) {
    case 'start':
      return <div className="text-[11px] text-[#6f6f78]">{(cfg.params || []).length} 个参数</div>
    case 'sql_source':
      return (
        <div className="space-y-1">
          {/* P1-1：显示数据源名称而非「数据源 #5」；ID 只留 title 悬浮 */}
          <div className="text-[11px] text-[#6f6f78]" title={cfg.datasource_id != null ? `数据源 #${cfg.datasource_id}` : undefined}>
            {cfg.datasource_id != null ? data.datasourceName || `数据源 #${cfg.datasource_id}` : '未选择数据源'}
          </div>
          {cfg.sql && (
            <div className="max-h-12 overflow-hidden break-words rounded bg-[#2b2b31] p-1.5 font-mono text-[10px] leading-snug text-[#a1a1aa]">
              {cfg.sql}
            </div>
          )}
        </div>
      )
    case 'join':
      // P1-1：左/右表以上游节点显示名呈现，内部 id 只留 title 悬浮
      return (
        <div className="break-words text-[11px] text-[#a1a1aa]" title={`左表 ${cfg.left_node} · 右表 ${cfg.right_node}`}>
          {data.nodeNames?.[cfg.left_node] || cfg.left_node || '?'} + {data.nodeNames?.[cfg.right_node] || cfg.right_node || '?'}
          <div className="break-words text-[#6f6f78]">
            {cfg.join_type === 'left' ? 'LEFT' : 'INNER'} JOIN on {cfg.left_key || '?'} = {cfg.right_key || '?'}
          </div>
        </div>
      )
    case 'transform':
      return <div className="text-[11px] text-[#6f6f78]">{OP_LABEL[cfg.operation] || cfg.operation}</div>
    case 'branch':
      return <div className="max-h-10 overflow-hidden break-words font-mono text-[10px] text-[#a1a1aa]">{cfg.condition || '未设置条件'}</div>
    case 'output':
      return <div className="text-[11px] text-[#6f6f78]">{(cfg.fields || []).length ? `${(cfg.fields || []).length} 个输出字段` : '输出全部字段'}</div>
    default:
      return null
  }
}

const OP_LABEL: Record<string, string> = {
  filter: '过滤',
  map: '字段映射',
  aggregate: '聚合',
  dedup: '去重',
  compute: '字段计算',
  sort: '排序',
  limit: '分页/截断',
}
