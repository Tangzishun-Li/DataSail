/* ResultTable：共享结果表格 —— 表头吸顶 + 列宽拖拽（试运行输出 / 运行详情 / 调试台共用）。
 * Run20-B：原三处朴素 <table>（RunDetailDrawer 结果区 / FlowCanvasOverlays 试运行输出 / DebugDrawer 调用历史）
 * 列多时滚动后表头不可见、列宽不可调。本组件统一提供：
 * - stickyHeader：容器 overflow-auto，thead th position sticky top-0，背景 var(--bg1) 不透明防穿透，z-index 隔离；
 * - resizable：表头单元格右侧 4px 拖拽手柄（onMouseDown 记起始 X+列宽 → window mousemove 更新 → mouseup 结束），
 *   夹取 60–600px；table-layout fixed + width max-content 配合，整表宽超出容器时横向滚动；
 *   拖动中 e.preventDefault + body 级 user-select none，不选中文本、不滚动表外元素；
 * - sortable（Run21-A）：表头按钮点击 升序→降序→取消 循环，▲/▼ 指示 + aria-label；
 *   数值按数值排（避免字符串序）、字符串 localeCompare('zh-CN')（ISO 日期串按字符串比即可）、
 *   空值（null/undefined）恒排最后；useMemo 派生 sortedRows 不改原始 rows；
 *   与列宽拖拽共存——按钮占表头主体、拖拽手柄独立 4px 右缘（z-index 4 优先），互不抢事件；
 * - 默认单元格：null/undefined→「—」、数值千分位、对象 JSON 化、字符串 >200 字符截断 + title 全文；
 * - emptyText：空数据行（表头保留，空态下仍可识别列含义）。 */
import { useEffect, useMemo, useRef, useState } from 'react'
import type { CSSProperties, MouseEvent as ReactMouseEvent, ReactNode } from 'react'

export interface ResultColumn {
  key: string
  label: string
  align?: 'left' | 'center' | 'right'
  /** 初始列宽（px）；resizable 时作为拖拽起点，未给则取渲染实测宽 */
  width?: number
  /** 单元格等宽字体（数据帧字段类） */
  mono?: boolean
  /** 自定义单元格渲染（保留既有格式化，如徽标/时间），默认走 formatCell */
  render?: (row: Record<string, unknown>, value: unknown) => ReactNode
}

export interface ResultTableProps {
  columns: ResultColumn[]
  rows: Record<string, unknown>[]
  /** 表头吸顶（默认 true） */
  stickyHeader?: boolean
  /** 列宽拖拽（默认 false） */
  resizable?: boolean
  /** 列排序（默认 true）：表头点击 升序→降序→取消 循环，▲/▼ 指示 */
  sortable?: boolean
  /** 容器最大高度（px），超出后纵向滚动 */
  maxHeight?: number
  /** 空数据文案（默认「无数据」） */
  emptyText?: string
  /** 行 key（默认行下标） */
  rowKey?: (row: Record<string, unknown>, index: number) => string | number
  /** 追加到滚动容器的 class（如边框、内边距） */
  wrapperClassName?: string
  /** 追加到 <table> 的 class（如字号 !text-xs） */
  tableClassName?: string
}

const MIN_COL_W = 60
const MAX_COL_W = 600
const MAX_TEXT_LEN = 200

/** 默认单元格文本：null/undefined→「—」、数值千分位、对象 JSON 化、其余 String() */
export function formatCell(v: unknown): string {
  if (v === null || v === undefined) return '—'
  if (typeof v === 'number' && Number.isFinite(v)) {
    if (Number.isInteger(v)) return v.toLocaleString('zh-CN')
    return Number(v.toFixed(6)).toLocaleString('zh-CN', { maximumFractionDigits: 6 })
  }
  if (typeof v === 'object') {
    try {
      return JSON.stringify(v)
    } catch {
      return String(v)
    }
  }
  return String(v)
}

export default function ResultTable({
  columns,
  rows,
  stickyHeader = true,
  resizable = false,
  sortable = true,
  maxHeight,
  emptyText = '无数据',
  rowKey,
  wrapperClassName = '',
  tableClassName = '',
}: ResultTableProps) {
  /* 列宽状态：初始取 columns[].width（resizable 时兜底 140，保证 table-layout fixed 每列有显式宽） */
  const [widths, setWidths] = useState<Record<string, number>>(() => {
    const init: Record<string, number> = {}
    for (const c of columns) init[c.key] = typeof c.width === 'number' ? c.width : resizable ? 140 : 0
    return resizable ? init : {}
  })
  const dragRef = useRef<{ key: string; startX: number; startW: number } | null>(null)

  /* Run21-A 列排序：表头点击 升序→降序→取消 循环（null=未排序） */
  const [sort, setSort] = useState<{ key: string; dir: 'asc' | 'desc' } | null>(null)
  const onSortToggle = (key: string) => {
    setSort((s) => {
      if (!s || s.key !== key) return { key, dir: 'asc' }
      if (s.dir === 'asc') return { key, dir: 'desc' }
      return null
    })
  }

  /* 排序派生行：不改原始 rows（副本排序，Array.sort 稳定 → 等值保持原序）；
   * 数值按数值比（避免「10」<「9」字符串序）、字符串 localeCompare('zh-CN')（ISO 日期串按字符串比即可）、
   * 空值（null/undefined）恒排最后（升/降序都最后）。 */
  const sortedRows = useMemo(() => {
    if (!sortable || !sort) return rows
    const { key, dir } = sort
    const sign = dir === 'asc' ? 1 : -1
    return [...rows].sort((a, b) => {
      const va = a?.[key]
      const vb = b?.[key]
      const aEmpty = va === null || va === undefined
      const bEmpty = vb === null || vb === undefined
      if (aEmpty && bEmpty) return 0
      if (aEmpty) return 1
      if (bEmpty) return -1
      const cmp =
        typeof va === 'number' && typeof vb === 'number'
          ? va - vb
          : String(va).localeCompare(String(vb), 'zh-CN')
      return cmp * sign
    })
  }, [rows, sort, sortable])

  /* 拖动期间挂 window 级 mousemove/mouseup：表内表外都能跟手；
   * body 加 .ds-col-resizing（user-select none + cursor col-resize），拖出表外不选中文本、光标不变。 */
  useEffect(() => {
    if (!resizable) return
    const onMove = (e: MouseEvent) => {
      const d = dragRef.current
      if (!d) return
      const w = Math.min(MAX_COL_W, Math.max(MIN_COL_W, d.startW + (e.clientX - d.startX)))
      setWidths((prev) => (prev[d.key] === w ? prev : { ...prev, [d.key]: w }))
    }
    const onUp = () => {
      dragRef.current = null
      document.body.classList.remove('ds-col-resizing')
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
    return () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
      document.body.classList.remove('ds-col-resizing')
    }
  }, [resizable])

  const onHandleMouseDown = (e: ReactMouseEvent<HTMLSpanElement>, key: string) => {
    if (!resizable) return
    e.preventDefault() // 阻止文本选中 / 原生拖拽
    e.stopPropagation()
    const th = e.currentTarget.parentElement as HTMLTableCellElement
    dragRef.current = {
      key,
      startX: e.clientX,
      startW: widths[key] ?? th.getBoundingClientRect().width,
    }
    document.body.classList.add('ds-col-resizing')
  }

  const containerStyle: CSSProperties = { maxHeight: maxHeight != null ? maxHeight : undefined }
  const tableStyle: CSSProperties | undefined = resizable
    ? { tableLayout: 'fixed', width: 'max-content', minWidth: '100%' }
    : undefined

  const headStyle = (c: ResultColumn): CSSProperties => ({
    width: widths[c.key] ?? c.width,
    textAlign: c.align ?? 'left',
    position: stickyHeader ? 'sticky' : 'relative',
    top: stickyHeader ? 0 : undefined,
    zIndex: stickyHeader ? 3 : undefined,
    background: stickyHeader ? 'var(--bg1)' : undefined,
  })

  const alignClass = (c: ResultColumn) =>
    c.align === 'right' ? 'justify-end' : c.align === 'center' ? 'justify-center' : ''

  const active = sort ? sort.key : null
  const sortLabel = (c: ResultColumn) =>
    active === c.key ? `，当前${sort!.dir === 'asc' ? '升序' : '降序'}` : ''
  const sortTitle = (c: ResultColumn) => {
    if (active !== c.key) return `按${c.label}排序`
    return sort!.dir === 'asc' ? `按${c.label}排序（当前升序，再次点击降序）` : `按${c.label}排序（当前降序，再次点击取消）`
  }

  return (
    <div className={`overflow-auto ${wrapperClassName}`.trim()} style={containerStyle}>
      <table className={`tbl ${tableClassName}`.trim()} style={tableStyle}>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c.key} style={headStyle(c)}>
                {sortable ? (
                  <button
                    type="button"
                    onClick={() => onSortToggle(c.key)}
                    aria-label={`按${c.label}排序${sortLabel(c)}`}
                    title={sortTitle(c)}
                    className={`flex w-full cursor-pointer select-none items-center gap-1 transition-colors ${alignClass(c)} ${
                      active === c.key ? 'text-[var(--text-2)]' : 'hover:text-[var(--text-2)]'
                    }`}
                  >
                    {c.label}
                    {active === c.key && (
                      <span
                        aria-label={`排序指示：按${c.label}${sort!.dir === 'asc' ? '升序' : '降序'}`}
                        className="text-[9px] leading-none text-[var(--accent)]"
                      >
                        {sort!.dir === 'asc' ? '▲' : '▼'}
                      </span>
                    )}
                  </button>
                ) : (
                  <span className={`flex items-center ${alignClass(c)}`}>{c.label}</span>
                )}
                {resizable && (
                  <span
                    className="ds-col-resizer"
                    onMouseDown={(e) => onHandleMouseDown(e, c.key)}
                    title="拖拽调整列宽"
                    aria-hidden="true"
                  />
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sortedRows.length === 0 ? (
            <tr>
              <td colSpan={columns.length} className="py-6 text-center text-[12px] text-[var(--text-3)]">
                {emptyText}
              </td>
            </tr>
          ) : (
            sortedRows.map((r, i) => (
              <tr key={rowKey ? rowKey(r, i) : i}>
                {columns.map((c) => {
                  const v = r?.[c.key]
                  const text = formatCell(v)
                  return (
                    <td
                      key={c.key}
                      className={`truncate ${c.mono ? 'font-mono' : ''}`.trim()}
                      style={{ textAlign: c.align ?? 'left' }}
                      title={text}
                    >
                      {c.render
                        ? c.render(r, v)
                        : text.length > MAX_TEXT_LEN
                          ? `${text.slice(0, MAX_TEXT_LEN)}…`
                          : text}
                    </td>
                  )
                })}
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  )
}
