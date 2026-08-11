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
 * - emptyText：空数据行（表头保留，空态下仍可识别列含义）。
 * Run23-C：单元格右键菜单（复制单元格 / 复制整行·制表符 / 复制整行·JSON）——
 * 自绘轻量菜单 createPortal 到 body（z-[120]，高于抽屉/Toast，不受 overflow 裁剪），
 * 复制走 lib/clipboard.copyText 降级链（Clipboard API → execCommand）；空单元格（null/undefined）
 * 菜单项显示「（空）」并复制空串；表格外左键点击 / 任意右键自动关闭菜单。
 * Run24-A：行内搜索过滤（大结果集定位）——
 * - searchable（默认 true）工具条：搜索输入框（≥1 字符即过滤）+ 行数统计「共 N 行 · 匹配 M 行」，
 *   Esc / × / 空态「清除」一键清空；
 * - 任意可见列值子串匹配（大小写不敏感，数值/日期转字符串后匹配），命中单元格关键字高亮（<mark> 分段）；
 * - 先过滤后排序（filteredRows 派生自 rows → sortedRows 派生自 filteredRows，均不改原始 rows 引用）；
 * - 过滤无命中显示「无匹配行」（rows 本身为空仍显示 emptyText）。 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { CSSProperties, KeyboardEvent as ReactKeyboardEvent, MouseEvent as ReactMouseEvent, ReactNode } from 'react'
import { copyText } from '../lib/clipboard'
import { toast } from '../lib/toast'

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
  /** 行内搜索工具栏（默认 true）：输入 ≥1 字符即按任意列值子串过滤（大小写不敏感），命中行高亮关键字 */
  searchable?: boolean
  /** 容器最大高度（px），超出后纵向滚动 */
  maxHeight?: number
  /** 空数据文案（默认「无数据」） */
  emptyText?: string
  /** 行 key（默认行下标） */
  rowKey?: (row: Record<string, unknown>, index: number) => string | number
  /** 追加到外层容器的 class（如边框、内边距） */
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

/** Run23-C 单元格复制文本：null/undefined→空串；对象→JSON；其余 String()。
 * 数值不带千分位（与显示 formatCell 不同），保证 Excel 粘贴得到数字而非文本。 */
export function cellCopyText(v: unknown): string {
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

/** Run23-C 整行复制·制表符分隔：仅表格可见列（列序与表格一致），末尾 \n 便于 Excel 多行粘贴。 */
export function rowCopyText(row: Record<string, unknown>, columns: ResultColumn[]): string {
  return columns.map((c) => cellCopyText(row?.[c.key])).join('\t') + '\n'
}

/** Run23-C 整行复制·JSON：仅表格可见列，列序与表格一致。 */
export function rowCopyJson(row: Record<string, unknown>, columns: ResultColumn[]): string {
  const obj: Record<string, unknown> = {}
  for (const c of columns) obj[c.key] = row?.[c.key]
  return JSON.stringify(obj)
}

/** Run24-A 命中关键字高亮：<mark> 分段包裹（大小写不敏感，最多 50 段防病态输入）。 */
function HighlightText({ text, keyword }: { text: string; keyword: string }) {
  if (!keyword) return <>{text}</>
  const kw = keyword.toLowerCase()
  const lower = text.toLowerCase()
  const parts: ReactNode[] = []
  let i = 0
  let idx = lower.indexOf(kw)
  let n = 0
  while (idx >= 0 && n < 50) {
    if (idx > i) parts.push(text.slice(i, idx))
    parts.push(
      <mark key={n} className="rounded-[2px] bg-[var(--accent)]/30 px-px text-inherit">
        {text.slice(idx, idx + kw.length)}
      </mark>
    )
    i = idx + kw.length
    idx = lower.indexOf(kw, i)
    n += 1
  }
  if (i < text.length) parts.push(text.slice(i))
  return <>{parts}</>
}

export default function ResultTable({
  columns,
  rows,
  stickyHeader = true,
  resizable = false,
  sortable = true,
  searchable = true,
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

  /* Run23-C 单元格右键菜单状态：右键时记录光标位置 + 行对象引用 + 列 key。
   * 行对象直接引用 sortedRows 中的原对象（排序不改引用），菜单动作时无需再查行。 */
  const [ctx, setCtx] = useState<{ x: number; y: number; row: Record<string, unknown>; colKey: string } | null>(null)
  const menuRef = useRef<HTMLDivElement | null>(null)

  const openCtxMenu = useCallback(
    (e: ReactMouseEvent<HTMLTableCellElement>, row: Record<string, unknown>, colKey: string) => {
      e.preventDefault() // 屏蔽浏览器默认右键菜单
      e.stopPropagation()
      setCtx({ x: e.clientX, y: e.clientY, row, colKey })
    },
    []
  )

  /* 菜单打开期间挂 window 级监听（capture 阶段：先于页面任何 handler 执行，画布/面板
   * stopPropagation 也拦不住）：表格外左键点击 / 任意右键 → 关闭（菜单内点击由容器 stopPropagation 拦截）。 */
  useEffect(() => {
    if (!ctx) return
    const onDocClick = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) setCtx(null)
    }
    const onDocCtx = () => setCtx(null)
    window.addEventListener('click', onDocClick, true)
    window.addEventListener('contextmenu', onDocCtx, true)
    return () => {
      window.removeEventListener('click', onDocClick, true)
      window.removeEventListener('contextmenu', onDocCtx, true)
    }
  }, [ctx])

  const doCopy = useCallback(async (text: string, okText: string) => {
    const ok = await copyText(text)
    if (ok) toast.success(okText)
    else toast.error('复制失败：剪贴板不可用')
    setCtx(null)
  }, [])

  const copyCell = useCallback(
    (row: Record<string, unknown>, colKey: string) => {
      const v = row?.[colKey]
      const empty = v === null || v === undefined
      return doCopy(cellCopyText(v), empty ? '已复制单元格（空）' : '已复制单元格')
    },
    [doCopy]
  )
  const copyRow = useCallback(
    (row: Record<string, unknown>) => doCopy(rowCopyText(row, columns), `已复制整行（${columns.length} 列）`),
    [doCopy, columns]
  )
  const copyRowAsJson = useCallback(
    (row: Record<string, unknown>) => doCopy(rowCopyJson(row, columns), '已复制整行 JSON'),
    [doCopy, columns]
  )

  /* Run21-A 列排序：表头点击 升序→降序→取消 循环（null=未排序） */
  const [sort, setSort] = useState<{ key: string; dir: 'asc' | 'desc' } | null>(null)
  const onSortToggle = (key: string) => {
    setSort((s) => {
      if (!s || s.key !== key) return { key, dir: 'asc' }
      if (s.dir === 'asc') return { key, dir: 'desc' }
      return null
    })
  }

  /* Run24-A 行内搜索状态：输入即过滤（不防抖——纯前端内存过滤，无网络开销） */
  const [query, setQuery] = useState('')
  const onSearchKeyDown = (e: ReactKeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Escape') {
      setQuery('')
      e.stopPropagation() // 不冒泡给外层（如画布快捷键），但文档级 capture 监听（抽屉 Esc 关闭）不受影响
    }
  }

  /* Run24-A 行内过滤：query trim 后 ≥1 字符即过滤——任意可见列值子串匹配（大小写不敏感，
   * 数值/日期转字符串后匹配，跨列拼接用 \0 分隔防「深圳」被 深+圳 两列拼出）；
   * 空查询直接返回原 rows 引用（不复制，与 sortedRows 同模式）。 */
  const kw = query.trim().toLowerCase()
  const filteredRows = useMemo(() => {
    if (!kw) return rows
    return rows.filter((r) =>
      columns.some((c) => {
        const v = r?.[c.key]
        const s =
          v === null || v === undefined
            ? ''
            : typeof v === 'object'
              ? (() => {
                  try {
                    return JSON.stringify(v)
                  } catch {
                    return String(v)
                  }
                })()
              : String(v)
        return s.toLowerCase().includes(kw)
      })
    )
  }, [rows, columns, kw])

  /* 排序派生行：先过滤后排序（Run24-A 语义：排序作用于过滤后的行）；不改原始 rows
   * （副本排序，Array.sort 稳定 → 等值保持原序）；
   * 数值按数值比（避免「10」<「9」字符串序）、字符串 localeCompare('zh-CN')（ISO 日期串按字符串比即可）、
   * 空值（null/undefined）恒排最后（升/降序都最后）。 */
  const sortedRows = useMemo(() => {
    if (!sortable || !sort) return filteredRows
    const { key, dir } = sort
    const sign = dir === 'asc' ? 1 : -1
    return [...filteredRows].sort((a, b) => {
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
  }, [filteredRows, sort, sortable])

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
    <div className={wrapperClassName}>
      {/* Run24-A 行内搜索工具栏：搜索框（≥1 字符即过滤）+ 行数统计随过滤联动 */}
      {searchable && (
        <div
          data-testid="result-toolbar"
          className="flex items-center gap-2 border-b border-[var(--border)] bg-[var(--bg2)]/60 px-2 py-1.5"
        >
          <div className="relative min-w-0 flex-1">
            <svg
              className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
              width="12"
              height="12"
              viewBox="0 0 16 16"
              fill="none"
              aria-hidden="true"
            >
              <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.5" />
              <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
            <input
              data-testid="result-search"
              className="input !h-6 !rounded-md !py-0 pl-7 pr-6 text-[11px]"
              placeholder="搜索任意列…"
              aria-label="搜索表格内容"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={onSearchKeyDown}
            />
            {query !== '' && (
              <button
                type="button"
                data-testid="result-search-clear"
                onClick={() => setQuery('')}
                className="absolute right-1 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--text-3)] transition-colors hover:text-[var(--text)]"
                title="清除搜索"
                aria-label="清除搜索"
              >
                <svg width="10" height="10" viewBox="0 0 12 12" fill="none" aria-hidden="true">
                  <path d="M2 2L10 10M10 2L2 10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
              </button>
            )}
          </div>
          <span
            data-testid="result-stats"
            className="shrink-0 whitespace-nowrap text-[10px] text-[var(--text-3)]"
          >
            共 {rows.length} 行 · 匹配 {filteredRows.length} 行
          </span>
        </div>
      )}
      <div className="overflow-auto" style={containerStyle}>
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
                  {rows.length === 0 ? (
                    emptyText
                  ) : (
                    // Run24-A：过滤无命中——区别于「无数据」，提供一键清除
                    <span className="flex items-center justify-center gap-2">
                      无匹配行
                      <button
                        type="button"
                        data-testid="result-empty-clear"
                        onClick={() => setQuery('')}
                        className="rounded-md border border-[var(--border)] px-2 py-0.5 text-[11px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                      >
                        清除
                      </button>
                    </span>
                  )}
                </td>
              </tr>
            ) : (
              sortedRows.map((r, i) => (
                <tr key={rowKey ? rowKey(r, i) : i}>
                  {columns.map((c) => {
                    const v = r?.[c.key]
                    const text = formatCell(v)
                    const display = text.length > MAX_TEXT_LEN ? `${text.slice(0, MAX_TEXT_LEN)}…` : text
                    return (
                      <td
                        key={c.key}
                        className={`truncate ${c.mono ? 'font-mono' : ''}`.trim()}
                        style={{ textAlign: c.align ?? 'left' }}
                        title={text}
                        onContextMenu={(e) => openCtxMenu(e, r, c.key)}
                      >
                        {c.render ? c.render(r, v) : <HighlightText text={display} keyword={kw} />}
                      </td>
                    )
                  })}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
      {/* Run23-C 单元格右键菜单：自绘轻量（参照 FlowCanvas T2 Menu 风格），createPortal 到 body
       * 避免被表格 overflow-auto 容器 / 抽屉 transform 裁剪；z-[120] 高于抽屉(z-100)与 Toast(z-100)。 */}
      {ctx &&
        createPortal(
          <div
            ref={menuRef}
            data-testid="ds-result-ctx-menu"
            className="ds-pop fixed z-[120] w-48 overflow-hidden rounded-xl border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_92%,transparent)] py-1 shadow-[0_16px_48px_rgba(0,0,0,0.6),0_2px_8px_rgba(0,0,0,0.4),inset_0_1px_0_rgba(255,255,255,0.05)] backdrop-blur-xl"
            style={{
              left: Math.min(ctx.x, (window.innerWidth || 1200) - 184 - 8),
              top: Math.min(ctx.y, (window.innerHeight || 800) - 128),
            }}
            onClick={(e) => e.stopPropagation()}
            onContextMenu={(e) => e.stopPropagation()}
          >
            <button
              data-testid="menu-copy-cell"
              onClick={() => copyCell(ctx.row, ctx.colKey)}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <path d="M5 5h9v9H5z M2 11V2h9" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              </svg>
              复制单元格
              {(ctx.row?.[ctx.colKey] === null || ctx.row?.[ctx.colKey] === undefined) && (
                <span className="ml-auto text-[var(--text-3)]">（空）</span>
              )}
            </button>
            <button
              data-testid="menu-copy-row"
              onClick={() => copyRow(ctx.row)}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <path d="M2 3h12v10H2z M2 6.5h12 M2 10h12 M6 3v10" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              </svg>
              复制整行（制表符）
            </button>
            <button
              data-testid="menu-copy-row-json"
              onClick={() => copyRowAsJson(ctx.row)}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <path d="M5.5 2C4 2 3.5 3 3.5 4.5V6c0 1.2-.6 2-2 2 .6 0 2 .8 2 2v1.5c0 1.5.5 2.5 2 2.5M10.5 2c1.5 0 2 1 2 2.5V6c0 1.2.6 2 2 2-.6 0-2 .8-2 2v1.5c0 1.5-.5 2.5-2 2.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              </svg>
              复制整行（JSON）
            </button>
          </div>,
          document.body
        )}
    </div>
  )
}
