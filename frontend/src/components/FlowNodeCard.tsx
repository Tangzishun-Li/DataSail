import { Handle, Position } from '@xyflow/react'
import { lazy, Suspense } from 'react'
import { NODE_META } from '../types'
import type { RFNodeData } from '../lib/dsl'
import type { ChartSpec } from './ChartView'

// 按需加载 ECharts（~190KB gzip）：只有画布上出现图表节点小图时才拉取
const ChartView = lazy(() => import('./ChartView'))

/** 试运行着色：ok 绿 / error 红 / 未执行灰（Run 13） */
export type RunStatus = 'ok' | 'error' | undefined

const STATUS_BORDER: Record<'ok' | 'error', string> = {
  ok: 'border-[#22c55e] ring-2 ring-[#22c55e]/20 shadow-[0_2px_10px_rgba(0,0,0,0.45)]',
  error: 'border-[#ef4444] ring-2 ring-[#ef4444]/25 shadow-[0_2px_10px_rgba(0,0,0,0.45)]',
}

export default function FlowNodeCard({ data, selected }: { data: RFNodeData; selected?: boolean }) {
  const meta = NODE_META[data.nodeType]
  // 便签节点：纯注释卡片，无连接点
  if (data.nodeType === 'note') {
    return (
      <div
        className={`w-44 rounded-lg border bg-[#fef9c3]/95 shadow-[0_2px_10px_rgba(0,0,0,0.45)] transition-colors ${
          selected ? 'border-[#f59e0b] ring-2 ring-[#f59e0b]/30' : 'border-[#eab308]/40 hover:border-[#f59e0b]'
        }`}
      >
        <div className="flex items-center gap-1.5 border-b border-[#eab308]/20 px-3 py-1.5">
          <span className="text-[11px] font-semibold text-[#854d0e]">{data.label || '便签'}</span>
        </div>
        <div className="whitespace-pre-wrap break-words px-3 py-2 text-xs leading-relaxed text-[#713f12]">
          {data.config?.text || <span className="text-[#a16207]/60">双击编辑便签内容…</span>}
        </div>
      </div>
    )
  }
  const status = data.runStatus as RunStatus
  // P1-2：定位反馈——data.flash 为时间戳时以 key 重挂载，触发描边闪烁动画（清除后回到静态 key，不反复重挂）
  const flashKey = data.flash ?? 'static'
  const chartSpec = nodeChartSpec(data)
  return (
    <div
      key={flashKey}
      className={`rounded-lg border bg-[#232327] shadow-[0_2px_10px_rgba(0,0,0,0.45)] transition-colors ${
        data.flash ? 'node-flash' : ''
      } ${
        selected
          ? 'border-[#3b82f6] ring-2 ring-[#3b82f6]/25 shadow-[0_0_0_1px_rgba(59,130,246,0.35),0_4px_20px_rgba(59,130,246,0.22)]'
          : status
            ? STATUS_BORDER[status]
            : 'border-[#333338] shadow-[0_2px_10px_rgba(0,0,0,0.45)] hover:border-[#4a4a52] hover:shadow-[0_3px_14px_rgba(0,0,0,0.5)]'
      }`}
      style={{ minWidth: 190, maxWidth: 320 }}
    >
      <Handle type="target" position={Position.Left} />
      <div className="flex items-center gap-2 border-b border-[#333338] px-3 py-2">
        <span className="inline-block h-2 w-2 shrink-0 rounded-full" style={{ background: meta.color }} />
        <span className="truncate text-[13px] font-semibold text-[#e4e4e7]">{data.label || meta.label}</span>
        {/* 试运行状态角标（Run 13：成功绿 / 失败红 / 无状态不显示） */}
        {status && (
          <span
            className={`ml-auto shrink-0 rounded px-1 py-px text-[9px] font-medium ${
              status === 'ok' ? 'bg-[#22c55e]/15 text-[#86efac]' : 'bg-[#ef4444]/15 text-[#fca5a5]'
            }`}
            title={status === 'ok' ? '本次试运行成功' : `本次试运行失败：${data.runError ?? ''}`}
          >
            {status === 'ok' ? '成功' : '失败'}
          </span>
        )}
        <span className="shrink-0 text-[10px] text-[#6f6f78]">{meta.label}</span>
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
    case 'excel_source':
      return (
        <div className="space-y-1">
          <div className="text-[11px] text-[#6f6f78]">{cfg.filename || (cfg.file_id != null ? `文件 #${cfg.file_id}` : '未选择文件')}</div>
          {cfg.sheet && <div className="text-[10px] text-[#6f6f78]">sheet: {cfg.sheet}</div>}
          {!cfg.file_id && <div className="text-[10px] text-[#fcd34d]">↑ 属性面板上传 Excel/CSV</div>}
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
    case 'window': {
      const fnLabel = WINDOW_LABEL[cfg.function] || cfg.function || '未设置函数'
      const parts = cfg.partition_by?.length ? `按 ${(cfg.partition_by || []).join(', ')} 分区` : '全表'
      return (
        <div className="break-words text-[11px] text-[#a1a1aa]">
          {fnLabel}
          <div className="text-[#6f6f78]">
            {parts}
            {cfg.alias ? ` → ${cfg.alias}` : ''}
          </div>
        </div>
      )
    }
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

    case 'validate':
      return (
        <div className="text-[11px] text-[#6f6f78]">
          {(cfg.rules || []).length} 条规则 · {cfg.mode === 'rows' ? '异常行' : '校验报告'}
        </div>
      )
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

const WINDOW_LABEL: Record<string, string> = {
  row_number: '编号 row_number',
  rank: '排名 rank',
  dense_rank: '排名 dense_rank',
  lag: '前一行 lag',
  lead: '后一行 lead',
}
