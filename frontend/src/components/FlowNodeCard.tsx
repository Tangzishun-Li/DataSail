import { Handle, Position } from '@xyflow/react'
import { lazy, Suspense } from 'react'
import { NODE_META } from '../types'
import type { RFNodeData } from '../lib/dsl'
import type { ChartSpec } from './ChartView'

// 按需加载 ECharts（~190KB gzip）：只有画布上出现图表节点小图时才拉取
const ChartView = lazy(() => import('./ChartView'))

export default function FlowNodeCard({ data, selected }: { data: RFNodeData; selected?: boolean }) {
  const meta = NODE_META[data.nodeType]
  const chartSpec = nodeChartSpec(data)
  return (
    <div
      className={`rounded-lg border bg-[#232327] shadow-[0_2px_10px_rgba(0,0,0,0.45)] transition-colors ${
        selected ? 'border-[#3b82f6] ring-2 ring-[#3b82f6]/25' : 'border-[#333338] hover:border-[#4a4a52]'
      }`}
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
      {/* B2：试运行后图表节点直接在卡片下方渲染小图 */}
      {chartSpec && (
        <div className="border-t border-[#333338] px-2 pb-1 pt-1.5">
          <Suspense fallback={<div className="h-[96px]" />}>
            <ChartView chart={chartSpec} compact />
          </Suspense>
        </div>
      )}
      <Handle type="source" position={Position.Right} />
    </div>
  )
}

/** 由节点配置 + 试运行输出（data.debug = 引擎侧聚合后的数据帧）拼出可渲染的 chart 配置 */
function nodeChartSpec(data: RFNodeData): ChartSpec | null {
  if (data.nodeType !== 'chart') return null
  const cfg = data.config || {}
  const debug = data.debug as { records: any[] } | undefined
  if (!debug || !debug.records?.length) return null
  const type = cfg.chart_type
  const xField = cfg.x_field
  const seriesCfg: { field: string; as?: string; label?: string }[] = cfg.series ?? []
  if (!type || !xField || !seriesCfg.length) return null
  const series = seriesCfg.map((s) => {
    const col = s.as || s.field
    return {
      field: col,
      label: s.label || col,
      values: debug.records.map((r) => r[col] ?? null),
    }
  })
  return {
    type,
    x: xField,
    x_values: debug.records.map((r) => r[xField] ?? ''),
    series,
  }
}

function NodeSummary({ data }: { data: RFNodeData }) {
  const cfg = data.config || {}
  switch (data.nodeType) {
    case 'start':
      return <div className="text-[11px] text-[#6f6f78]">{(cfg.params || []).length} 个参数</div>
    case 'sql_source':
      return (
        <div className="space-y-1">
          <div className="text-[11px] text-[#6f6f78]">{cfg.datasource_id ? `数据源 #${cfg.datasource_id}` : '未选择数据源'}</div>
          {cfg.sql && (
            <div className="max-h-12 overflow-hidden break-words rounded bg-[#2b2b31] p-1.5 font-mono text-[10px] leading-snug text-[#a1a1aa]">
              {cfg.sql}
            </div>
          )}
        </div>
      )
    case 'join':
      return (
        <div className="break-words font-mono text-[10px] text-[#a1a1aa]">
          {cfg.left_node} + {cfg.right_node}
          <div className="break-words text-[#6f6f78]">
            {cfg.join_type === 'left' ? 'LEFT' : 'INNER'} JOIN on {cfg.left_key || '?'} = {cfg.right_key || '?'}
          </div>
        </div>
      )
    case 'transform':
      return <div className="text-[11px] text-[#6f6f78]">{OP_LABEL[cfg.operation] || cfg.operation}</div>
    case 'branch':
      return <div className="max-h-10 overflow-hidden break-words font-mono text-[10px] text-[#a1a1aa]">{cfg.condition || '未设置条件'}</div>
    case 'chart': {
      const series = cfg.series || []
      return (
        <div className="text-[11px] text-[#6f6f78]">
          {CHART_TYPE_LABEL[cfg.chart_type] || cfg.chart_type}
          {cfg.x_field ? ` · x=${cfg.x_field}` : ' · 未配置'}
          {series.length ? ` · ${series.length} 系列` : ''} · {AGG_LABEL[cfg.aggregate] || cfg.aggregate}
        </div>
      )
    }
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

const CHART_TYPE_LABEL: Record<string, string> = {
  bar: '柱状图',
  line: '折线图',
  pie: '饼图',
}

const AGG_LABEL: Record<string, string> = {
  sum: '求和',
  avg: '平均',
  count: '计数',
  min: '最小',
  max: '最大',
}
