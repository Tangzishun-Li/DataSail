/* 试运行侧栏：参数输入 + 输出表格 + CSV/JSON 导出。
 * 从 FlowEditorPage 拆出（A6 结构优化）：页面内复用组件就近归位到 pages/flow/。 */
import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import { Toggle } from '../../components/ui'
import { NODE_META } from '../../types'
import type { DebugResult, FlowNode, NodeType, StartParam } from '../../types'

// 按需加载 ECharts：只有试运行结果是图表节点时才拉取（避免全量打包爆体积）
const ChartView = lazy(() => import('../../components/ChartView'))

/* ============ 试运行侧栏 ============ */

export function DebugParamInput({
  param,
  value,
  invalid,
  onChange,
}: {
  param: StartParam
  value: any
  invalid?: boolean
  onChange: (v: any) => void
}) {
  const cls = `input !w-40 font-mono text-xs ${invalid ? '!border-[#ef4444]' : ''}`
  if (param.type === 'boolean') {
    return (
      <label data-invalid={invalid ? 'true' : undefined} className={`flex cursor-pointer items-center gap-2 rounded-md border px-2.5 py-1.5 text-xs ${invalid ? '!border-[#ef4444]' : 'border-[#333338] bg-[#232327]'} ${value ? 'text-[#86efac]' : 'text-[#6f6f78]'}`} title={param.description}>
        <Toggle checked={!!value} onChange={onChange} />
        {param.name}
        {param.required && <span className="text-[#ef4444]">*</span>}
      </label>
    )
  }
  return (
    <div data-invalid={invalid ? 'true' : undefined} className="flex items-center gap-1" title={param.description}>
      <span className="text-[11px] text-[#a1a1aa]">
        {param.name}
        {param.required && <span className="ml-0.5 text-[#ef4444]">*</span>}
      </span>
      <input
        className={cls}
        type={param.type === 'integer' || param.type === 'float' ? 'number' : 'text'}
        value={value ?? ''}
        placeholder={param.default !== null && param.default !== undefined ? `默认 ${param.default}` : param.type}
        onChange={(e) => onChange(param.type === 'integer' || param.type === 'float' ? (e.target.value === '' ? undefined : Number(e.target.value)) : e.target.value)}
      />
    </div>
  )
}

export function DebugPanel({
  debug,
  onClose,
  fieldNotes,
  nodeMeta,
  nodes,
  onSelectNode,
}: {
  debug: DebugResult
  onClose: () => void
  fieldNotes?: Record<string, string>
  /** 节点 id → 显示名/类型（试运行中间输出可读，问题5） */
  nodeMeta?: Record<string, { label: string; type: NodeType }>
  /** 画布节点列表（C3：定位高亮用，可空） */
  nodes?: FlowNode[]
  /** 点击节点输出时的高亮回调（默认派发 datasail:select-node 事件） */
  onSelectNode?: (id: string) => void
}) {
  // 稳定引用：debug 不变时 records 数组引用不变（否则 useMemo 每次渲染都会重算）
  const output = useMemo(() => debug.output?.records ?? [], [debug])
  // 全部列：跨所有记录取并集（不只从前 20 行采样，避免遗漏后续行才出现的字段）
  const allCols = useMemo(() => {
    const names = new Set<string>()
    for (const r of output) for (const k of Object.keys(r)) names.add(k)
    return [...names]
  }, [output])
  // A3：默认仅展示 8 列 × 20 行；「查看全部」展开为全列 + 分段加载（200 行/段）
  const [expanded, setExpanded] = useState(false)
  const [rowLimit, setRowLimit] = useState(20)
  useEffect(() => {
    // 新的试运行结果到达时复位，避免旧结果的展开/分页残留
    setExpanded(false)
    setRowLimit(20)
  }, [debug])
  const truncated = allCols.length > 8 || output.length > 20
  const cols = expanded ? allCols : allCols.slice(0, 8)
  const visibleRows = expanded ? output.slice(0, rowLimit) : output.slice(0, 20)

  const focusNode = (nid: string) =>
    onSelectNode ? onSelectNode(nid) : window.dispatchEvent(new CustomEvent('datasail:select-node', { detail: { id: nid } }))

  /* Run 13：输出 CSV 下载（前端生成，含 BOM 方便 Excel 打开中文） */
  const downloadCsv = () => {
    if (!output.length) return
    const names = new Set<string>()
    for (const r of output) for (const k of Object.keys(r)) names.add(k)
    const header = [...names]
    const lines = [header.join(',')]
    for (const r of output) {
      lines.push(header.map((h) => `"${String(r[h] ?? '').replace(/"/g, '""')}"`).join(','))
    }
    const blob = new Blob(['\ufeff' + lines.join('\n')], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `datasail-output-${Date.now()}.csv`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="flex w-[380px] shrink-0 flex-col border-l border-[#333338] bg-[#1c1c1f]">
      <div className="flex items-center justify-between border-b border-[#333338] px-4 py-2.5">
        <span className="text-[13px] font-semibold text-[#e4e4e7]">试运行结果</span>
        <div className="flex items-center gap-1.5">
          {output.length > 0 && (
            <button onClick={downloadCsv} className="btn px-2 py-1 text-[11px]" title="下载当前输出为 CSV（Excel 可直接打开）">
              下载 CSV
            </button>
          )}
          <button onClick={onClose} className="btn btn-ghost px-2 py-1 text-[11px]">
            关闭
          </button>
        </div>
      </div>
      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        <div className="text-[11px] text-[#6f6f78]">
          耗时 {debug.duration_ms} ms · 输出 {debug.output?.count ?? 0} 条
        </div>

        {/* B2：图表节点试运行直接出图（引擎侧聚合结果渲染） */}
        {debug.output?.chart && (
          <div>
            <div className="label mb-1.5">图表预览</div>
            <div className="rounded-md border border-[#333338] bg-[#151517] p-2">
              <Suspense fallback={<div className="h-[260px] animate-pulse bg-[#1c1c1f]" />}>
                <ChartView chart={debug.output.chart} />
              </Suspense>
            </div>
          </div>
        )}

        <div>
          <div className="label mb-1.5">最终输出</div>
          {output.length === 0 ? (
            <div className="rounded-md border border-dashed border-[#333338] p-4 text-center text-xs text-[#6f6f78]">无记录</div>
          ) : (
            <>
              {/* A3：截断提示 + 查看全部 / 导出（导出不受截断限制，导出完整数据） */}
              <div className="mb-1.5 flex items-center justify-between gap-2">
                <span className="text-[10px] leading-tight text-[#6f6f78]">
                  {truncated
                    ? expanded
                      ? `已展开全部 ${allCols.length} 列 · 已加载 ${visibleRows.length} / ${output.length} 行`
                      : `仅显示前 8 列 · 前 20 行（共 ${output.length} 行 ${allCols.length} 列）`
                    : `共 ${output.length} 行 ${allCols.length} 列`}
                </span>
                <span className="flex shrink-0 gap-1">
                  {truncated && (
                    <button
                      onClick={() => {
                        if (expanded) {
                          setExpanded(false)
                          setRowLimit(20)
                        } else {
                          setExpanded(true)
                          setRowLimit(200)
                        }
                      }}
                      className="btn btn-ghost px-1.5 py-0.5 text-[10px]"
                      title={expanded ? '收起，回到 8 列 × 20 行预览' : '展开全部列，全部行分段加载'}
                    >
                      {expanded ? '收起' : '查看全部'}
                    </button>
                  )}
                  <button
                    onClick={() => exportCsv(output, allCols, `试运行输出_${stamp()}.csv`)}
                    className="btn btn-ghost px-1.5 py-0.5 text-[10px]"
                    title={`导出全部 ${output.length} 行 × ${allCols.length} 列（不受截断限制）`}
                  >
                    导出 CSV
                  </button>
                  <button
                    onClick={() => exportJson(output, `试运行输出_${stamp()}.json`)}
                    className="btn btn-ghost px-1.5 py-0.5 text-[10px]"
                    title={`导出全部 ${output.length} 行 × ${allCols.length} 列（不受截断限制）`}
                  >
                    导出 JSON
                  </button>
                </span>
              </div>
              <div className="overflow-x-auto rounded-md border border-[#333338]">
                <table className="tbl !text-xs">
                  <thead>
                    <tr>
                      {cols.map((c) => (
                        <th key={c} title={`字段名：${c}`}>
                          {/* 问题9：表头显示字段中文备注（字段字典），原文小字在下 */}
                          {fieldNotes?.[c] ? (
                            <span className="block leading-tight">{fieldNotes[c]}</span>
                          ) : null}
                          <span className={`${fieldNotes?.[c] ? 'block font-mono text-[9px] font-normal text-[#6f6f78]' : 'font-mono'}`}>
                            {c}
                          </span>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {visibleRows.map((r, i) => (
                      <tr key={i}>
                        {cols.map((c) => (
                          <td key={c} className="max-w-[140px] truncate font-mono text-[11px]" title={cellText(r[c])}>
                            {/* 问题6：数值浮点噪声 → 千分位 + 最多 6 位小数；title 悬浮显示完整原值 */}
                            {formatCell(r[c])}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {expanded && output.length > rowLimit && (
                <button
                  onClick={() => setRowLimit((l) => l + 200)}
                  className="mt-1.5 w-full rounded-md border border-[#333338] bg-[#232327] px-2 py-1.5 text-[11px] text-[#a1a1aa] hover:text-[#e4e4e7]"
                >
                  加载更多（已显示 {rowLimit} / {output.length} 行）
                </button>
              )}
            </>
          )}
        </div>

        <div>
          <div className="label mb-1.5">各节点中间输出（点击定位画布节点）</div>
          <div className="space-y-2">
            {Object.entries(debug.node_outputs || {}).map(([nid, df]) => {
              const meta = nodeMeta?.[nid] ?? (nodes ? nodes.find((n) => n.id === nid) : undefined)
              const label = meta && 'label' in meta ? meta.label : (meta as any)?.data?.label ?? nid
              const type = (meta && 'type' in meta ? meta.type : (meta as any)?.data?.nodeType) as NodeType | undefined
              const color = type ? NODE_META[type]?.color : '#6f6f78'
              return (
                <details key={nid} className="group rounded-md border border-[#333338] bg-[#232327]">
                  <summary
                    className="flex cursor-pointer items-center gap-2 px-3 py-2 text-xs text-[#a1a1aa] hover:text-[#e4e4e7]"
                    title="点击查看该节点输出；点右侧定位按钮可高亮画布节点"
                  >
                    <span className="inline-block h-2 w-2 shrink-0 rounded-full" style={{ background: color }} />
                    {/* 问题5：显示节点显示名（替代裸 ID），ID 只做悬浮 */}
                    <span className="truncate">{label}</span>
                    <span className="ml-auto shrink-0 text-[#6f6f78]">
                      {df.records.length} 行 · {df.schema.length} 字段
                    </span>
                    <button
                      onClick={(e) => {
                        e.preventDefault()
                        e.stopPropagation()
                        focusNode(nid)
                      }}
                      className="shrink-0 rounded border border-[#333338] bg-[#2b2b30] px-1.5 py-0.5 text-[10px] text-[#a1a1aa] hover:text-[#e4e4e7]"
                      title={`定位画布节点 ${nid}`}
                    >
                      定位
                    </button>
                  </summary>
                  <pre className="max-h-48 overflow-auto border-t border-[#333338] p-2 font-mono text-[10px] leading-relaxed text-[#a1a1aa]">
                    {JSON.stringify(
                      df.records.slice(0, 15).map((r) => cleanNumbers(r)),
                      null,
                      1
                    )}
                  </pre>
                  {df.records.length > 15 && (
                    <div className="border-t border-[#333338] px-2 py-1 text-[9px] text-[#6f6f78]">
                      仅预览前 15 条（共 {df.records.length} 条）
                    </div>
                  )}
                </details>
              )
            })}
          </div>
        </div>
      </div>
    </div>
  )
}

/* ---------- 数值格式化（问题6：浮点噪声 → 千分位 + 最多 6 位小数） ---------- */
export function formatCell(v: any): string {
  if (typeof v === 'number' && Number.isFinite(v)) {
    if (Number.isInteger(v) && Math.abs(v) < 1e15) return v.toLocaleString('zh-CN')
    const rounded = Number(v.toFixed(6))
    return rounded.toLocaleString('zh-CN', { maximumFractionDigits: 6 })
  }
  return cellText(v)
}

/* ---------- A3：单元格完整文本 / 导出 CSV / JSON ---------- */

/** 单元格的完整原值文本：对象/数组 JSON 序列化，其余直接转字符串（悬浮 title / 导出用） */
export function cellText(v: any): string {
  if (v === null || v === undefined) return ''
  if (typeof v === 'object') {
    try {
      return JSON.stringify(v)
    } catch {
      return String(v)
    }
  }
  return String(v)
}

/** 当前时间戳（导出文件名用），如 20260809_143000 */
export function stamp(): string {
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}_${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`
}

/** 触发浏览器下载（Blob + 临时 <a>） */
export function downloadFile(name: string, mime: string, content: BlobPart) {
  const url = URL.createObjectURL(new Blob([content], { type: mime }))
  const a = document.createElement('a')
  a.href = url
  a.download = name
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 2000)
}

/** 导出 CSV：BOM 让 Excel 正确识别 UTF-8 中文；含逗号/引号/换行的字段按 RFC4180 转义 */
export function exportCsv(rows: any[], cols: string[], filename: string) {
  const esc = (v: any) => {
    const s = cellText(v)
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
  }
  const lines = [cols.map((c) => esc(c)).join(',')]
  for (const r of rows) lines.push(cols.map((c) => esc(r[c])).join(','))
  downloadFile(filename, 'text/csv;charset=utf-8', '\uFEFF' + lines.join('\r\n'))
}

/** 导出 JSON：完整原始记录（不受截断限制，保留浮点原值） */
export function exportJson(rows: any[], filename: string) {
  downloadFile(filename, 'application/json;charset=utf-8', JSON.stringify(rows, null, 2))
}

/** 递归清理记录里的浮点噪声（JSON 预览用） */
export function cleanNumbers(v: any): any {
  if (typeof v === 'number' && Number.isFinite(v) && !Number.isInteger(v)) return Number(v.toFixed(6))
  if (Array.isArray(v)) return v.map(cleanNumbers)
  if (v && typeof v === 'object') {
    const out: Record<string, any> = {}
    for (const [k, val] of Object.entries(v)) out[k] = cleanNumbers(val)
    return out
  }
  return v
}
