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
 * - 过滤无命中显示「无匹配行」（rows 本身为空仍显示 emptyText）。
 * Run25-C：列显隐（大结果集按需显示列）——
 * - columnToggle（默认 false）+ storageKey（场景命名空间）：工具条「列设置」按钮 + 表头右键菜单
 *   （隐藏此列 / 列设置…）；面板列出全部列名 + 勾选显隐 + 「重置默认」恢复全部列；
 * - 隐藏列不参与渲染（thead/tbody 均跳过）但数据保留：搜索仍匹配隐藏列值、排序仍生效、
 *   CSV 导出（后端快照）不受影响；整行复制只含当前可见列（所见即所拷）；
 * - 选择持久化 localStorage（ds.resulttable.hidden.<storageKey>，按表格场景区分 key 避免串扰），
 *   读取容错 + 清空即移除；面板/表头菜单均 portal 到 body（z-[130]），Esc / 外部点击关闭。
 * Run36-E：大结果集渲染保护——经搜索/排序后的行数超过 RENDER_LIMIT(2000) 时仅渲染前 N 行 +
 *   底部提示条「结果共 N 行，仅显示前 2000 行（可在搜索/导出中查看完整数据）」（搜索命中超限时
 *   文案为「匹配 M 行」）；搜索/排序/数值汇总仍基于全量数据，不受渲染截断影响（纯 UI 层保护，
 *   后端 max_rows 上限 5 万行，全量 DOM 渲染会卡死浏览器；流式输出/分块 API 见 roadmap #8）。
 * Run51-E：大结果分页浏览——capped（行数超过 renderLimit）时页脚提示条升级为分页条：
 *   上一页/下一页 + 「第 X / N 页（共 M 行，仅渲染前 R 行）」+ 页大小下拉（默认 2000，
 *   可切 5000/10000 放大单页）；分页作用于 sortedRows 切片（先过滤后排序后分页派生链），
 *   搜索/排序/页大小变化回第 1 页；未超限时不分页（行为与 Run36-E 一致）；全屏模式兼容
 *   （ResultFullscreen 传 rows 每次渲染新建 slice，故不随 rows 引用重置页码，仅安全夹取）。
 * Run43-C：首列冻结（横向滚动锁首列对照行身份）——默认 'auto'：可见列 ≥6 且表宽超容器
 * （真实存在横向滚动）时自动冻结 columns[0]；首列 th/td sticky left-0 + var(--bg1) 不透明防穿透，
 * 表头角部 th top+left 双 sticky（z=4 高于普通表头 3），冻结 td z=1、汇总行首列 z=3；
 * 冻结列不参与列宽拖拽（宽度固定取初始宽）；列显隐隐藏首列 / 空表 / 单列自动解除。
 * Run55-E：导出当前视图（所见即所导）——exportVisible（默认 false）时工具条新增「导出当前 N 行」
 * 按钮（data-testid=result-export-visible，与既有后端全量导出入口并存）：基于 sortedRows
 * （已含筛选+排序）与 visibleColumns（列显隐一致，隐藏列不导出）前端生成 CSV（utf-8-sig BOM，
 * 复用 formatCell 语义），Blob 下载 result_filtered_{storageKey 或实例序号}.csv；
 * RENDER_LIMIT 截断时仅导出当前已加载的前 renderLimit 行，按钮旁提示「当前仅已加载 N 行」；
 * 空结果禁用；无工具条（searchable=false）时按钮落在底部导出条（data-testid=result-export-bar）。 */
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
  /** 列显隐控制（默认 false）：工具条「列设置」按钮 + 表头右键菜单；
   * 隐藏列不参与渲染但数据保留（搜索/排序/CSV 导出不受影响）；
   * 选择按 storageKey 持久化到 localStorage，按表格场景区分 key 避免多表串扰。 */
  columnToggle?: boolean
  /** 列显隐 localStorage 命名空间（表格场景标识，如 'run-detail-preview'）；columnToggle 时建议显式传入 */
  storageKey?: string
  /** Run30-B 数值列汇总行（默认 true）：底部固定行（tfoot，纵向吸底、横向随表滚动对齐列），
   * 对每列自动判型——可解析数值（number / 字符串数字如 "123.45"，NaN/空串跳过）≥1 个即视为
   * number 类列，显示 合计/均值/最小/最大/计数；非数值列仅计数（null/undefined/空串视为空）。
   * 与行内搜索同一数据源（匹配行），过滤联动重算；无匹配行 / 全非数值列时隐藏。 */
  summary?: boolean
  /** Run36-E 渲染行数上限（默认 RENDER_LIMIT=2000）：经搜索/排序后的行数超过该值时
   * 仅渲染前 N 行 + 底部提示条；搜索/排序/汇总仍基于全量数据，不受渲染截断影响。 */
  renderLimit?: number
  /** Run40-E 脱敏列名清单：命中列列头显示 🔒 图标 + tooltip「已脱敏」（输出层打码结果展示） */
  maskedColumns?: string[]
  /** Run43-C 首列冻结（横向滚动锁首列对照行身份，默认 'auto'）：
   * - 'auto'（默认）：可见列数 ≥ 6 且表宽超容器（真实存在横向滚动）时自动冻结首列——宽结果表
   *   自动锁首列，字段字典等小表 / 宽容器不冻结，调用方零改动；
   * - true：无条件冻结（仍受 空表/单列/首列被隐藏 限制）；
   * - false：关闭。
   * 冻结列 = columns[0]；列显隐隐藏首列即自动解除冻结（不迁移到新首列）。 */
  freezeFirstColumn?: boolean | 'auto'
  /** Run55-E 导出当前视图（默认 false）：工具条（无工具条时底部导出条）新增「导出当前 N 行」按钮——
   * 基于 sortedRows（已含筛选+排序）与 visibleColumns（隐藏列不导出）前端生成 CSV
   * （utf-8-sig BOM，复用 formatCell 语义），Blob 下载 result_filtered_{storageKey 或实例序号}.csv；
   * RENDER_LIMIT 截断时仅导出当前已加载的前 renderLimit 行并提示；空结果禁用。
   * 与既有后端全量导出（导出全量）互不影响，二者并存。 */
  exportVisible?: boolean
}

const MIN_COL_W = 60
const MAX_COL_W = 600
const MAX_TEXT_LEN = 200

/** Run36-E 结果表渲染行数上限：超过仅渲染前 N 行（防 5 万行全量 DOM 卡死浏览器；
 * 流式输出/分块 API 属 roadmap #8 大项暂不做，本值为纯 UI 层保护）。 */
export const RENDER_LIMIT = 2000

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

/** Run55-E 前端 CSV 生成（导出当前视图）：utf-8-sig BOM；表头 = 列 label；单元格 = formatCell 语义
 * （所见即所导——显示什么导出什么，null→「—」、数值千分位、对象 JSON）；
 * RFC 4180 转义：含 , " \r \n 的字段整体加引号、内部 " 翻倍，\r\n 行尾（Excel 兼容）。 */
export function rowsToCsv(rows: Record<string, unknown>[], columns: ResultColumn[]): string {
  const esc = (s: string) => (/[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s)
  const out: string[] = [columns.map((c) => esc(c.label)).join(',')]
  for (const r of rows) out.push(columns.map((c) => esc(formatCell(r?.[c.key]))).join(','))
  return '\uFEFF' + out.join('\r\n')
}

/** Run55-E 导出文件名兜底序号：无 storageKey 的组件实例依次 +1（导出文件互不覆盖）。 */
let resultTableSeq = 0

/** Run30-B 数值解析：number 直接纳入；字符串数字（"123.45"、"-5"、".5"、"1e3"）按可解析数值纳入；
 * NaN/Infinity/空串/非数字串（"N/A"、"12px"、"0x1F" 十六进制等）跳过。 */
export function parseNumeric(v: unknown): number | null {
  if (typeof v === 'number') return Number.isFinite(v) ? v : null
  if (typeof v !== 'string') return null
  const s = v.trim()
  if (s === '') return null
  if (!/^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/.test(s)) return null
  const n = Number(s)
  return Number.isFinite(n) ? n : null
}

/** Run30-B 汇总数值展示：整数千分位、浮点最多 6 位小数（与 formatCell 口径一致）。 */
export function fmtSummary(n: number): string {
  if (!Number.isFinite(n)) return '—'
  if (Number.isInteger(n)) return n.toLocaleString('zh-CN')
  return Number(n.toFixed(6)).toLocaleString('zh-CN', { maximumFractionDigits: 6 })
}

/** Run30-B 单列统计（循环求 min/max 防大数组 spread 爆栈）。 */
function sumMinMax(nums: number[]): { sum: number; avg: number; min: number; max: number } {
  let sum = 0
  let min = Infinity
  let max = -Infinity
  for (const n of nums) {
    sum += n
    if (n < min) min = n
    if (n > max) max = n
  }
  return { sum, avg: sum / nums.length, min, max }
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
  columnToggle = false,
  storageKey,
  summary = true,
  renderLimit = RENDER_LIMIT,
  maxHeight,
  emptyText = '无数据',
  rowKey,
  wrapperClassName = '',
  tableClassName = '',
  maskedColumns,
  freezeFirstColumn = 'auto',
  exportVisible = false,
}: ResultTableProps) {
  /* Run40-E：脱敏列名集合（列头锁图标提示「已脱敏」） */
  const maskedSet = useMemo(() => new Set(maskedColumns ?? []), [maskedColumns])

  /* Run43-C 首列冻结：横向滚动锁首列对照行身份（th/td sticky left-0 + 不透明底防穿透）。
   * 触发决策（卡内写明）：'auto' 按列数触发式——可见列 ≥6 且表宽超容器（scrollWidth>clientWidth，
   * 真实存在横向滚动）才冻结；显式 true 无条件；false 关闭。冻结列 = columns[0]（首列），
   * 列显隐隐藏首列即解除冻结（不迁移到新首列）；空表 / 单列不冻结。 */
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const [hOverflow, setHOverflow] = useState(false)
  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    const measure = () => setHOverflow(el.scrollWidth > el.clientWidth + 1)
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    /* 列宽拖拽 / 数据变化会改变表宽 → 溢出状态随之更新（防冻结残留或漏触发） */
    const tbl = el.querySelector('table')
    if (tbl) ro.observe(tbl)
    return () => ro.disconnect()
  }, [])
  /* 列宽状态：初始取 columns[].width（resizable 时兜底 140，保证 table-layout fixed 每列有显式宽） */
  const [widths, setWidths] = useState<Record<string, number>>(() => {
    const init: Record<string, number> = {}
    for (const c of columns) init[c.key] = typeof c.width === 'number' ? c.width : resizable ? 140 : 0
    return resizable ? init : {}
  })
  const dragRef = useRef<{ key: string; startX: number; startW: number } | null>(null)

  /* Run25-C 列显隐：隐藏列不渲染但数据保留（搜索/排序/CSV 导出不受影响）。
   * 持久化：localStorage key = ds.resulttable.hidden.<storageKey>（场景隔离，避免多表串扰）；
   * 读取容错（损坏 JSON / 隐私模式 / 旧列名残留列自然被过滤忽略）；清空即移除 key。 */
  const lsKey = columnToggle ? `ds.resulttable.hidden.${storageKey || 'default'}` : null
  const [hiddenKeys, setHiddenKeys] = useState<Set<string>>(() => {
    if (!lsKey) return new Set()
    try {
      const raw = window.localStorage.getItem(lsKey)
      if (!raw) return new Set()
      const arr: unknown = JSON.parse(raw)
      return new Set(Array.isArray(arr) ? arr.filter((k): k is string => typeof k === 'string') : [])
    } catch {
      return new Set()
    }
  })
  useEffect(() => {
    if (!lsKey) return
    try {
      if (hiddenKeys.size === 0) window.localStorage.removeItem(lsKey)
      else window.localStorage.setItem(lsKey, JSON.stringify([...hiddenKeys]))
    } catch {
      /* localStorage 不可用（隐私模式等）静默降级为仅本次会话生效 */
    }
  }, [lsKey, hiddenKeys])

  const visibleColumns = useMemo(
    () => (columnToggle ? columns.filter((c) => !hiddenKeys.has(c.key)) : columns),
    [columns, hiddenKeys, columnToggle]
  )

  /* Run43-C 首列冻结生效判定：'auto' = 可见列 ≥6 且表宽超容器（真实横向滚动）；显式 true 无条件。
   * 冻结列 = columns[0]（首列）；空表 / 单列 / 首列被列显隐隐藏时自动解除（不迁移到新首列）。 */
  const firstColKey = columns[0]?.key ?? ''
  const freezeOn =
    freezeFirstColumn === true ||
    (freezeFirstColumn !== false && visibleColumns.length >= 6 && hOverflow)
  const frozen = freezeOn && rows.length > 0 && visibleColumns.length >= 2 && !hiddenKeys.has(firstColKey)
  const isFrozenCol = (key: string) => frozen && key === firstColKey
  const toggleColumn = useCallback((key: string) => {
    setHiddenKeys((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }, [])
  const resetColumns = useCallback(() => setHiddenKeys(new Set()), [])

  /* Run25-C「列设置」面板 + 表头右键菜单状态（与 Run23-C 单元格菜单并存、互不干扰） */
  const [settingsOpen, setSettingsOpen] = useState(false)
  const settingsOpenRef = useRef(false)
  const [panelPos, setPanelPos] = useState<{ right: number; top: number }>({ right: 8, top: 40 })
  const settingsBtnRef = useRef<HTMLButtonElement | null>(null)
  const panelRef = useRef<HTMLDivElement | null>(null)
  const [headCtx, setHeadCtx] = useState<{ x: number; y: number; colKey: string } | null>(null)
  const headMenuRef = useRef<HTMLDivElement | null>(null)

  const openSettings = useCallback(() => {
    const r = settingsBtnRef.current?.getBoundingClientRect()
    setPanelPos(r ? { right: Math.max(8, window.innerWidth - r.right), top: r.bottom + 6 } : { right: 8, top: 40 })
    settingsOpenRef.current = true
    setSettingsOpen(true)
  }, [])
  const closeSettings = useCallback(() => {
    settingsOpenRef.current = false
    setSettingsOpen(false)
  }, [])
  const openHeadCtx = useCallback((e: ReactMouseEvent<HTMLTableCellElement>, colKey: string) => {
    e.preventDefault() // 屏蔽浏览器默认右键菜单
    e.stopPropagation()
    setHeadCtx({ x: e.clientX, y: e.clientY, colKey })
  }, [])

  /* 面板/表头菜单打开期间挂 window 级 capture 监听：表格外左键点击 / 任意右键 / Esc → 关闭；
   * 点「列设置」按钮本身不拦截（按钮自管开关）；菜单内点击由容器 contains 判定保留。 */
  useEffect(() => {
    if (!columnToggle) return
    const onDocClick = (e: MouseEvent) => {
      const t = e.target as Node
      if (settingsBtnRef.current && settingsBtnRef.current.contains(t)) return
      const inPanel = panelRef.current?.contains(t) ?? false
      const inHeadMenu = headMenuRef.current?.contains(t) ?? false
      if (inPanel) {
        // 面板内点击：保留面板（勾选项/重置按钮自管），关闭表头菜单
        setHeadCtx(null)
        return
      }
      if (inHeadMenu) return // 表头菜单内点击：两者都保留（菜单项自己收尾，如「列设置…」要沿用面板）
      closeSettings()
      setHeadCtx(null)
    }
    const onDocCtx = (e: MouseEvent) => {
      if (headMenuRef.current && !headMenuRef.current.contains(e.target as Node)) setHeadCtx(null)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        closeSettings()
        setHeadCtx(null)
      }
    }
    window.addEventListener('click', onDocClick, true)
    window.addEventListener('contextmenu', onDocCtx, true)
    window.addEventListener('keydown', onKey, true)
    return () => {
      window.removeEventListener('click', onDocClick, true)
      window.removeEventListener('contextmenu', onDocCtx, true)
      window.removeEventListener('keydown', onKey, true)
    }
  }, [columnToggle, closeSettings])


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
    (row: Record<string, unknown>) => doCopy(rowCopyText(row, visibleColumns), `已复制整行（${visibleColumns.length} 列）`),
    [doCopy, visibleColumns]
  )
  const copyRowAsJson = useCallback(
    (row: Record<string, unknown>) => doCopy(rowCopyJson(row, visibleColumns), '已复制整行 JSON'),
    [doCopy, visibleColumns]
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

  /* Run36-E 渲染保护 + Run51-E 分页：capped（行数超过 renderLimit）时按页切片渲染，
   * 未超限时 renderRows = sortedRows 全量（与 Run36-E 行为一致）。分页作用于 sortedRows
   * 切片（先过滤后排序后分页派生链，slice 保持原序，行 key 语义不变）；搜索/排序/汇总
   * 仍基于全量 filteredRows/sortedRows（搜索/导出不受渲染截断影响）。 */
  const capped = sortedRows.length > renderLimit
  /* Run51-E 分页状态：page 0 基页码；pageSize 默认 renderLimit（2000），可下拉放大单页。
   * 页大小选项 = [renderLimit, 2000, 5000, 10000] 去重升序（renderLimit 兜底覆盖自定义值）。 */
  const [page, setPage] = useState(0)
  const [pageSize, setPageSize] = useState(renderLimit)
  const pageSizeOptions = useMemo(
    () => Array.from(new Set([renderLimit, 2000, 5000, 10000])).sort((a, b) => a - b),
    [renderLimit]
  )
  const totalPages = Math.max(1, Math.ceil(sortedRows.length / pageSize))
  /* 安全夹取：数据变少（rows 更新/过滤命中减少）导致页码越界时夹到末页，不随 rows 引用
   * 重置页码——ResultFullscreen 每次渲染都新建 rows slice，依赖 rows 会冲掉翻页状态。 */
  const safePage = Math.min(page, totalPages - 1)
  /* 搜索/排序/页大小变化 → 回第 1 页（覆盖输入/Esc/清除按钮/空态清除全部路径） */
  useEffect(() => {
    setPage(0)
  }, [kw, sort, pageSize])
  const renderRows = capped ? sortedRows.slice(safePage * pageSize, (safePage + 1) * pageSize) : sortedRows

  /* Run55-E 导出当前视图：所见即所导——基于 sortedRows（已含筛选+排序）与 visibleColumns
   * （列显隐一致，隐藏列不导出）前端生成 CSV（utf-8-sig BOM，复用 formatCell 语义），Blob 下载
   * result_filtered_{storageKey 或实例序号}.csv；RENDER_LIMIT 截断时仅导出当前已加载的前
   * renderLimit 行（按钮旁提示「当前仅已加载 N 行」）；空结果禁用。 */
  const [exportFileBase] = useState(() => storageKey ?? `tbl${++resultTableSeq}`)
  const exportRowCount = capped ? renderLimit : sortedRows.length
  const doExportVisible = useCallback(() => {
    if (sortedRows.length === 0) return
    const out = capped ? sortedRows.slice(0, renderLimit) : sortedRows
    const csv = rowsToCsv(out, visibleColumns)
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `result_filtered_${exportFileBase}.csv`
    a.click()
    URL.revokeObjectURL(url)
    toast.success(`已导出当前视图 ${out.length} 行（${visibleColumns.length} 列）`)
  }, [capped, sortedRows, renderLimit, visibleColumns, exportFileBase])

  /* Run30-B 数值列汇总：与「共 N 行 · 匹配 M 行」同一数据源（filteredRows），随行内搜索过滤联动重算。
   * 列判型：至少 1 个可解析数值 → number 类列（合计/均值/最小/最大，计数=纳入数值个数）；
   * 否则非数值列仅计数（null/undefined/空串视为空）。无匹配行 / 全非数值列时整体隐藏。 */
  const summaryMap = useMemo(() => {
    if (!summary || filteredRows.length === 0) return null
    const map: Record<string, { parsed: number[]; nonEmpty: number }> = {}
    for (const c of visibleColumns) {
      const parsed: number[] = []
      let nonEmpty = 0
      for (const r of filteredRows) {
        const v = r?.[c.key]
        if (v !== null && v !== undefined && v !== '') nonEmpty++
        const n = parseNumeric(v)
        if (n !== null) parsed.push(n)
      }
      map[c.key] = { parsed, nonEmpty }
    }
    return map
  }, [summary, filteredRows, visibleColumns])
  const hasNumericCol =
    summaryMap != null && visibleColumns.some((c) => (summaryMap[c.key]?.parsed.length ?? 0) > 0)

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

  const headStyle = (c: ResultColumn): CSSProperties => {
    const fc = isFrozenCol(c.key)
    return {
      width: widths[c.key] ?? c.width,
      textAlign: c.align ?? 'left',
      position: stickyHeader || fc ? 'sticky' : 'relative',
      top: stickyHeader ? 0 : undefined,
      /* Run43-C：冻结首列表头 = 角部单元格，top+left 双 sticky，z 高于普通表头(3)、低于弹层 */
      left: fc ? 0 : undefined,
      zIndex: fc ? 4 : stickyHeader ? 3 : undefined,
      background: stickyHeader || fc ? 'var(--bg1)' : undefined,
    }
  }

  const alignClass = (c: ResultColumn) =>
    c.align === 'right' ? 'justify-end' : c.align === 'center' ? 'justify-center' : ''

  const active = sort ? sort.key : null
  const sortLabel = (c: ResultColumn) =>
    active === c.key ? `，当前${sort!.dir === 'asc' ? '升序' : '降序'}` : ''
  const sortTitle = (c: ResultColumn) => {
    if (active !== c.key) return `按${c.label}排序`
    return sort!.dir === 'asc' ? `按${c.label}排序（当前升序，再次点击降序）` : `按${c.label}排序（当前降序，再次点击取消）`
  }

  /* Run55-E 导出当前视图按钮组：工具条（有工具条时）与底部导出条（无工具条时）共用；
   * 截断（capped）时按钮旁提示「当前仅已加载 N 行」；空结果禁用。 */
  const exportControl = exportVisible ? (
    <span data-testid="result-export-group" className="flex shrink-0 items-center gap-1.5">
      <button
        type="button"
        data-testid="result-export-visible"
        disabled={sortedRows.length === 0}
        onClick={doExportVisible}
        title={
          sortedRows.length === 0
            ? '无结果可导出'
            : capped
              ? `结果共 ${sortedRows.length} 行，当前仅已加载前 ${renderLimit} 行`
              : `导出当前视图（${sortedRows.length} 行，${visibleColumns.length} 列）为 CSV`
        }
        aria-label={`导出当前 ${exportRowCount} 行`}
        className={`flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
          'border-[var(--border)] text-[var(--text-2)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)]'
        }`}
      >
        <svg width="11" height="11" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <path d="M8 2v8M4.5 6.5 8 10l3.5-3.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
          <path d="M2.5 13h11" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
        </svg>
        导出当前 {exportRowCount} 行
      </button>
      {capped && (
        <span data-testid="result-export-hint" className="whitespace-nowrap text-[10px] text-[var(--text-3)]">
          当前仅已加载 {renderLimit} 行
        </span>
      )}
    </span>
  ) : null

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
          {columnToggle && (
            <button
              ref={settingsBtnRef}
              type="button"
              data-testid="result-col-toggle"
              onClick={() => (settingsOpenRef.current ? closeSettings() : openSettings())}
              className={`flex shrink-0 items-center gap-1 rounded-md border px-2 py-1 text-[11px] transition-colors ${
                settingsOpen
                  ? 'border-[var(--accent)]/40 bg-[var(--accent)]/10 text-[var(--accent)]'
                  : 'border-[var(--border)] text-[var(--text-2)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)]'
              }`}
              title="列设置：勾选控制各列显示/隐藏"
              aria-label="列设置"
              aria-expanded={settingsOpen}
            >
              <svg width="11" height="11" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <path d="M2 4.5h12M2 8h12M2 11.5h12" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                <circle cx="6" cy="4.5" r="1.7" fill="var(--bg-panel)" stroke="currentColor" strokeWidth="1.2" />
                <circle cx="10.5" cy="8" r="1.7" fill="var(--bg-panel)" stroke="currentColor" strokeWidth="1.2" />
                <circle cx="5" cy="11.5" r="1.7" fill="var(--bg-panel)" stroke="currentColor" strokeWidth="1.2" />
              </svg>
              列设置
              {visibleColumns.length < columns.length && (
                <span className="rounded bg-[var(--accent)]/20 px-1 text-[9px] leading-[14px] text-[var(--accent)]">
                  {visibleColumns.length}/{columns.length}
                </span>
              )}
            </button>
          )}
          {exportControl}
        </div>
      )}
      <div ref={scrollRef} className="overflow-auto" style={containerStyle}>
        <table className={`tbl ${tableClassName}`.trim()} style={tableStyle}>
          <thead>
            <tr>
              {visibleColumns.map((c) => (
                <th
                  key={c.key}
                  style={headStyle(c)}
                  onContextMenu={columnToggle ? (e) => openHeadCtx(e, c.key) : undefined}
                  title={columnToggle ? '右键：隐藏此列 / 列设置' : undefined}
                >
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
                      {/* Run40-E：脱敏列锁图标 + tooltip「已脱敏」（输出层打码结果） */}
                      {maskedSet.has(c.key) && (
                        <span
                          title="已脱敏（数据源 mask_fields 配置，输出层打码）"
                          aria-label={`${c.label}已脱敏`}
                          className="inline-flex shrink-0 text-[var(--text-warn)]"
                        >
                          <svg width="10" height="10" viewBox="0 0 16 16" fill="none" aria-hidden>
                            <rect x="3" y="7" width="10" height="7" rx="1.5" stroke="currentColor" strokeWidth="1.4" />
                            <path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" stroke="currentColor" strokeWidth="1.4" />
                          </svg>
                        </span>
                      )}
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
                    <span className={`flex items-center ${alignClass(c)}`}>
                      {c.label}
                      {maskedSet.has(c.key) && (
                        <span
                          title="已脱敏（数据源 mask_fields 配置，输出层打码）"
                          aria-label={`${c.label}已脱敏`}
                          className="inline-flex shrink-0 text-[var(--text-warn)]"
                        >
                          <svg width="10" height="10" viewBox="0 0 16 16" fill="none" aria-hidden>
                            <rect x="3" y="7" width="10" height="7" rx="1.5" stroke="currentColor" strokeWidth="1.4" />
                            <path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" stroke="currentColor" strokeWidth="1.4" />
                          </svg>
                        </span>
                      )}
                    </span>
                  )}
                  {/* Run43-C：冻结列不参与列宽拖拽——首列宽度固定（取初始宽），拖拽仅作用于其余列 */}
                  {resizable && !isFrozenCol(c.key) && (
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
                <td colSpan={visibleColumns.length || 1} className="py-6 text-center text-[12px] text-[var(--text-3)]">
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
              renderRows.map((r, i) => (
                <tr key={rowKey ? rowKey(r, i) : i}>
                  {visibleColumns.map((c) => {
                    const v = r?.[c.key]
                    const text = formatCell(v)
                    const display = text.length > MAX_TEXT_LEN ? `${text.slice(0, MAX_TEXT_LEN)}…` : text
                    return (
                      <td
                        key={c.key}
                        className={`truncate ${c.mono ? 'font-mono' : ''}`.trim()}
                        /* Run43-C：冻结首列单元格 sticky left-0 + 不透明底（防横向滚动穿透），
                         * z 高于普通单元格、低于表头 sticky 行(3)与汇总行(3) */
                        style={{
                          textAlign: c.align ?? 'left',
                          ...(isFrozenCol(c.key)
                            ? { position: 'sticky' as const, left: 0, zIndex: 1, background: 'var(--bg1)' }
                            : {}),
                        }}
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
          {/* Run30-B 数值列汇总行：tfoot 底部固定（纵向吸底、横向随表滚动与列对齐）。
           * 空表 / 过滤无命中 / 全非数值列时隐藏；数据源 = 匹配行（与搜索统计联动）。 */}
          {summaryMap && hasNumericCol && (
            <tfoot>
              <tr data-testid="result-summary">
                {visibleColumns.map((c) => {
                  const s = summaryMap[c.key]
                  const numeric = (s?.parsed.length ?? 0) > 0
                  const st = numeric ? sumMinMax(s!.parsed) : null
                  return (
                    <td
                      key={c.key}
                      data-testid={`result-summary-${c.key}`}
                      data-numeric={numeric ? '1' : '0'}
                      data-count={String(numeric ? s!.parsed.length : s!.nonEmpty)}
                      {...(st
                        ? {
                            'data-sum': String(st.sum),
                            'data-avg': String(st.avg),
                            'data-min': String(st.min),
                            'data-max': String(st.max),
                          }
                        : {})}
                      className="ds-summary-cell"
                      /* Run43-C：汇总行首列同样冻结（吸底+吸左双 sticky），z=3 高于其余汇总格(2)与
                       * 冻结主体格(1)，低于表头角部(4)——横向滚动时「合计/计数」不脱离首列身份 */
                      style={{
                        textAlign: c.align ?? 'left',
                        ...(isFrozenCol(c.key)
                          ? { left: 0, zIndex: 3, background: 'var(--bg1)' }
                          : {}),
                      }}
                    >
                      {numeric ? (
                        <span className="flex flex-col gap-0.5 leading-tight">
                          <span className="whitespace-nowrap">合计 {fmtSummary(st!.sum)}</span>
                          <span className="whitespace-nowrap">均值 {fmtSummary(st!.avg)}</span>
                          <span className="whitespace-nowrap">
                            最小 {fmtSummary(st!.min)} · 最大 {fmtSummary(st!.max)}
                          </span>
                          <span className="whitespace-nowrap text-[var(--text-3)]">计数 {s!.parsed.length}</span>
                        </span>
                      ) : (
                        <span className="whitespace-nowrap text-[var(--text-3)]">计数 {s!.nonEmpty}</span>
                      )}
                    </td>
                  )
                })}
              </tr>
            </tfoot>
          )}
        </table>
      </div>
      {/* Run36-E 大结果集渲染保护 + Run51-E 分页条：capped 时提示条升级为分页条——
       * 左侧「第 X / N 页（共 M 行，仅渲染前 R 行）」+ 原「可在搜索/导出中查看完整数据」
       * 提示文案；右侧 页大小下拉（2000/5000/10000，默认 renderLimit）+ 上一页/下一页。
       * 样式延续原提示条（弱化小字 text-[10px] text-[var(--text-3)]，镜像搜索工具条
       * 底部边框/底色）；role=navigation + 原生 button/select 保证键盘与读屏可访问。 */}
      {capped && (
        <div
          data-testid="result-render-limit"
          role="navigation"
          aria-label="结果分页"
          className="flex items-center justify-between gap-2 border-t border-[var(--border)] bg-[var(--bg2)]/60 px-2 py-1.5 text-[10px] leading-tight text-[var(--text-3)]"
        >
          <span data-testid="result-page-info" className="min-w-0 truncate">
            第 {safePage + 1} / {totalPages} 页（共 {sortedRows.length} 行，仅渲染前 {pageSize} 行）
            <span className="ml-1.5">可在搜索/导出中查看完整数据</span>
          </span>
          <span className="flex shrink-0 items-center gap-1.5">
            <select
              data-testid="result-page-size"
              aria-label="每页行数"
              value={pageSize}
              onChange={(e) => setPageSize(Number(e.target.value))}
              className="h-5 rounded-md border border-[var(--border)] bg-[var(--bg1)] px-1 text-[10px] text-[var(--text-2)] outline-none transition-colors hover:border-[var(--border-strong)]"
            >
              {pageSizeOptions.map((n) => (
                <option key={n} value={n}>
                  {n} 行/页
                </option>
              ))}
            </select>
            <button
              type="button"
              data-testid="result-page-prev"
              aria-label="上一页"
              disabled={safePage === 0}
              onClick={() => setPage(Math.max(0, safePage - 1))}
              className="rounded-md border border-[var(--border)] bg-[var(--bg1)] px-1.5 py-0.5 text-[10px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)] disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-[var(--bg1)] disabled:hover:text-[var(--text-2)]"
            >
              ‹ 上一页
            </button>
            <button
              type="button"
              data-testid="result-page-next"
              aria-label="下一页"
              disabled={safePage >= totalPages - 1}
              onClick={() => setPage(Math.min(totalPages - 1, safePage + 1))}
              className="rounded-md border border-[var(--border)] bg-[var(--bg1)] px-1.5 py-0.5 text-[10px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)] disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-[var(--bg1)] disabled:hover:text-[var(--text-2)]"
            >
              下一页 ›
            </button>
          </span>
        </div>
      )}
      {/* Run55-E 无工具条（searchable=false）时的底部导出条：按钮组与工具条同一实现，落在表格下方 */}
      {exportVisible && !searchable && (
        <div
          data-testid="result-export-bar"
          className="flex items-center justify-end gap-2 border-t border-[var(--border)] bg-[var(--bg2)]/60 px-2 py-1.5"
        >
          {exportControl}
        </div>
      )}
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
      {/* Run25-C 表头右键菜单：隐藏此列 / 打开列设置（z-[130] 高于单元格菜单 z-[120]，避免覆盖） */}
      {columnToggle &&
        headCtx &&
        createPortal(
          <div
            ref={headMenuRef}
            data-testid="result-head-ctx-menu"
            className="ds-pop fixed z-[140] w-48 overflow-hidden rounded-xl border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_92%,transparent)] py-1 shadow-[0_16px_48px_rgba(0,0,0,0.6),0_2px_8px_rgba(0,0,0,0.4),inset_0_1px_0_rgba(255,255,255,0.05)] backdrop-blur-xl"
            style={{
              left: Math.min(headCtx.x, (window.innerWidth || 1200) - 184 - 8),
              top: Math.min(headCtx.y, (window.innerHeight || 800) - 96),
            }}
            onClick={(e) => e.stopPropagation()}
            onContextMenu={(e) => e.stopPropagation()}
          >
            <button
              type="button"
              data-testid="head-menu-hide"
              onClick={() => {
                toggleColumn(headCtx.colKey)
                setHeadCtx(null)
              }}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <path d="M2 8h12" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                <circle cx="6.5" cy="8" r="2.2" fill="var(--bg-panel)" stroke="currentColor" strokeWidth="1.3" />
              </svg>
              隐藏「{columns.find((c) => c.key === headCtx.colKey)?.label ?? headCtx.colKey}」列
            </button>
            <button
              type="button"
              data-testid="head-menu-settings"
              onClick={() => {
                setHeadCtx(null)
                openSettings()
              }}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <path d="M2 4.5h12M2 8h12M2 11.5h12" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                <circle cx="6" cy="4.5" r="1.7" fill="var(--bg-panel)" stroke="currentColor" strokeWidth="1.2" />
                <circle cx="10.5" cy="8" r="1.7" fill="var(--bg-panel)" stroke="currentColor" strokeWidth="1.2" />
                <circle cx="5" cy="11.5" r="1.7" fill="var(--bg-panel)" stroke="currentColor" strokeWidth="1.2" />
              </svg>
              列设置…
            </button>
          </div>,
          document.body
        )}
      {/* Run25-C「列设置」面板：全部列名 + 勾选显隐 + 重置默认（portal 到 body 防 overflow 裁剪） */}
      {columnToggle &&
        settingsOpen &&
        createPortal(
          <div
            ref={panelRef}
            data-testid="result-col-settings"
            className="ds-pop fixed z-[130] w-64 overflow-hidden rounded-xl border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_97%,transparent)] shadow-[0_16px_48px_rgba(0,0,0,0.6),0_2px_8px_rgba(0,0,0,0.4),inset_0_1px_0_rgba(255,255,255,0.05)] backdrop-blur-xl"
            style={{ right: panelPos.right, top: panelPos.top, maxHeight: 'min(60vh, 380px)' }}
            onClick={(e) => e.stopPropagation()}
            onContextMenu={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-[var(--border)] px-3 py-2">
              <span className="text-[12px] font-medium text-[var(--text)]">列设置</span>
              <span data-testid="result-col-count" className="text-[10px] text-[var(--text-3)]">
                显示 {visibleColumns.length} / {columns.length} 列
              </span>
            </div>
            <div className="max-h-56 overflow-y-auto p-1">
              {columns.map((c) => (
                <label
                  key={c.key}
                  data-col-key={c.key}
                  className="flex cursor-pointer select-none items-center gap-2 rounded-md px-2 py-1.5 text-[12px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                >
                  <input
                    type="checkbox"
                    data-testid="result-col-check"
                    checked={!hiddenKeys.has(c.key)}
                    onChange={() => toggleColumn(c.key)}
                    className="accent-[var(--accent)]"
                  />
                  <span className="truncate" title={c.label}>
                    {c.label}
                  </span>
                </label>
              ))}
            </div>
            <div className="border-t border-[var(--border)] px-2 py-1.5">
              <button
                type="button"
                data-testid="result-col-reset"
                onClick={resetColumns}
                className="w-full rounded-md border border-[var(--border)] px-2 py-1 text-[11px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
              >
                重置默认（显示全部列）
              </button>
            </div>
          </div>,
          document.body
        )}
    </div>
  )
}
