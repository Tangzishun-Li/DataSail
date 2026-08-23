import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { MouseEvent as ReactMouseEvent } from 'react'
import { dataSourceApi } from '../api/client'
import { ActionSheet } from '../components/ActionSheet'
import { BatchActionBar } from '../components/BatchActionBar'
import { CardGrid } from '../components/CardGrid'
import EmptyState from '../components/EmptyState'
import { cellCopyText } from '../components/ResultTable'
import { CardListSkeleton, LoadError, TableSkeleton } from '../components/Skeleton'
import { MobilePageHeader } from '../components/MobilePageHeader'
import { ConfirmDialog, Modal, Select } from '../components/ui'
import { copyText } from '../lib/clipboard'
import { useMediaQuery } from '../lib/mobile'
import { Stagger } from '../lib/motion'
import { fmtTime, parseServerTime } from '../lib/time'
import { toast } from '../lib/toast'
import type { DataSource, DataSourceTestLog, TablePreview, TableSchema } from '../types'

const EMPTY = { name: '', db_type: 'mysql', host: '', port: 3306, database: '', username: '', password: '', options: {}, tags: [], mask_fields: [] }

const DB_LABELS: Record<string, string> = { mysql: 'MySQL', postgresql: 'PostgreSQL', sqlite: 'SQLite', mssql: 'SQL Server' }

/** Run40-E：列名是否命中脱敏配置（精确列名或 glob，如 phone*）——与后端 fnmatch 同语义 */
function maskHits(name: string, patterns: string[]): boolean {
  if (!patterns.length) return false
  return patterns.some((p) => {
    if (!p.includes('*')) return p === name
    const re = new RegExp('^' + p.split('*').map((s) => s.replace(/[.+^${}()|[\]\\]/g, '\\$&')).join('.*') + '$')
    return re.test(name)
  })
}

/** Run40-E：脱敏列 🔒 图标（列头提示「已脱敏」，表结构浏览 / 数据源卡片共用） */
const LockIcon = ({ className = '' }: { className?: string }) => (
  <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" className={className}>
    <rect x="3" y="11" width="18" height="11" rx="2" />
    <path d="M7 11V7a5 5 0 0 1 10 0v4" />
  </svg>
)

/** F4 标签输入：回车 / 逗号（中英文）生成 chip，可点 × 删除，退格删最后一个。
 * Run40-E：placeholder 可定制（脱敏字段输入复用同一组件，提示 glob 示例）。 */
function TagInput({ value, onChange, placeholder }: { value: string[]; onChange: (tags: string[]) => void; placeholder?: string }) {
  const [text, setText] = useState('')

  const commit = (raw: string) => {
    const parts = raw
      .split(/[,，]/)
      .map((s) => s.trim())
      .filter(Boolean)
    if (parts.length === 0) return
    onChange([...value, ...parts.filter((p) => !value.includes(p))])
    setText('')
  }

  return (
    <div className="input flex flex-wrap items-center gap-1.5 py-1.5 sm:col-span-2">
      {value.map((t) => (
        <span key={t} className="ds-fade-in inline-flex items-center gap-1 rounded-md bg-[var(--bg-hover)] px-1.5 py-0.5 text-[11px] text-[var(--text-2)]">
          {t}
          <button
            type="button"
            aria-label={`删除标签 ${t}`}
            onClick={() => onChange(value.filter((x) => x !== t))}
            className="rounded-full text-[var(--text-3)] transition-colors hover:bg-[var(--border)] hover:text-[var(--text)]"
          >
            <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </span>
      ))}
      <input
        className="min-w-[120px] flex-1 bg-transparent text-[12px] outline-none placeholder:text-[var(--text-3)]"
        placeholder={value.length === 0 ? placeholder || '标签（回车或逗号分隔，如：测试 / 订单域）' : '继续添加…'}
        value={text}
        onChange={(e) => {
          const v = e.target.value
          if (/[,，]/.test(v)) commit(v)
          else setText(v)
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ',') {
            e.preventDefault()
            commit(text)
          } else if (e.key === 'Backspace' && text === '' && value.length > 0) {
            onChange(value.slice(0, -1))
          }
        }}
      />
    </div>
  )
}

/** 类型徽章：色点 + 弱底色（MySQL 蓝 / PostgreSQL 紫 / SQLite 青 / SQL Server 红） */
const DB_DOT: Record<string, string> = { mysql: '#3b82f6', postgresql: '#8b5cf6', sqlite: '#14b8a6', mssql: '#cc2927' }
const DB_BADGE: Record<string, string> = {
  mysql: 'border-[rgba(59,130,246,0.4)] bg-[rgba(59,130,246,0.12)] text-[var(--text-info)]',
  postgresql: 'border-[rgba(139,92,246,0.4)] bg-[rgba(139,92,246,0.12)] text-[var(--text-violet)]',
  sqlite: 'border-[rgba(20,184,166,0.4)] bg-[rgba(20,184,166,0.12)] text-[var(--text-teal)]',
  mssql: 'border-[rgba(204,41,39,0.4)] bg-[rgba(204,41,39,0.12)] text-[var(--text-danger)]',
}

/** W1：表名/列名一键复制图标（样式对齐 ApiKeysPage 复制先例） */
const IconCopy = ({ className = '' }: { className?: string }) => (
  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className}>
    <rect x="9" y="9" width="13" height="13" rx="2" />
    <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
  </svg>
)

const IconCheck = ({ className = '' }: { className?: string }) => (
  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" className={className}>
    <polyline points="20 6 9 17 4 12" />
  </svg>
)

/** Run42-D：测试历史入口图标（时钟回卷，同 lucide history） */
const IconHistory = ({ className = '' }: { className?: string }) => (
  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className}>
    <path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" />
    <path d="M3 3v5h5" />
    <path d="M12 7v5l4 2" />
  </svg>
)

/** 连接状态点：未测试灰 / 测试中蓝脉冲 / 成功绿脉动 / 失败红 */
function StatusDot({ state }: { state: 'none' | 'testing' | 'ok' | 'fail' }) {
  const title = state === 'ok' ? '连接正常' : state === 'fail' ? '连接失败' : state === 'testing' ? '测试中…' : '未测试'
  if (state === 'ok') return <span title={title} className="ds-pulse-dot shrink-0" />
  return (
    <span
      title={title}
      className={`h-2 w-2 shrink-0 rounded-full ${
        state === 'testing' ? 'animate-pulse bg-[var(--accent)]' : state === 'fail' ? 'bg-[var(--danger)]' : 'bg-[var(--border-strong)]'
      }`}
    />
  )
}

/** 相对时间：刚刚 / N 分钟前 / N 小时前 / N 天前 */
const fmtAgo = (ms: number): string => {
  const mins = Math.max(0, Math.floor((Date.now() - ms) / 60000))
  if (mins < 1) return '刚刚'
  if (mins < 60) return `${mins} 分钟前`
  if (mins < 1440) return `${Math.floor(mins / 60)} 小时前`
  return `${Math.floor(mins / 1440)} 天前`
}

/**
 * H3 健康徽标（色板对齐 monitor 页绿/红语义 + 灰=未测试）：
 * 绿「正常（x 分钟前测）」/ 红「失败（x 分钟前）」/ 灰「未测试」/ 蓝「测试中…」。
 * 数据来自后端持久化的 last_tested_at / last_test_ok，测试连接后即时刷新。
 */
function HealthBadge({ ds, testing }: { ds: DataSource; testing: boolean }) {
  if (testing) {
    return (
      <span data-testid={`ds-health-${ds.id}`} data-state="testing" className="badge badge-blue ds-fade-in inline-flex shrink-0 items-center gap-1">
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--accent-hover)]" />
        测试中…
      </span>
    )
  }
  const ts = ds.last_tested_at ? (parseServerTime(ds.last_tested_at)?.getTime() ?? null) : null
  if (ts === null) {
    return (
      <span data-testid={`ds-health-${ds.id}`} data-state="none" className="badge inline-flex shrink-0 items-center gap-1" title="从未测试过连接">
        <span className="h-1.5 w-1.5 rounded-full bg-[var(--border-strong)]" />
        未测试
      </span>
    )
  }
  const ago = fmtAgo(ts)
  const title = `最近测试：${fmtTime(ds.last_tested_at)}`
  if (ds.last_test_ok === true) {
    return (
      <span data-testid={`ds-health-${ds.id}`} data-state="ok" title={title} className="badge badge-green ds-fade-in inline-flex shrink-0 items-center gap-1">
        <span className="h-1.5 w-1.5 rounded-full bg-[var(--ok)]" />
        正常（{ago}测）
      </span>
    )
  }
  return (
    <span data-testid={`ds-health-${ds.id}`} data-state="fail" title={title} className="badge badge-red ds-fade-in inline-flex shrink-0 items-center gap-1">
      <span className="h-1.5 w-1.5 rounded-full bg-[var(--danger)]" />
      失败（{ago}）
    </span>
  )
}

/** Run24-D 健康状态筛选档位：全部 / 正常 / 连接失败 / 未测试（口径=测试落库的 last_test_ok） */
type HealthFilter = 'all' | 'ok' | 'fail' | 'none'
const HEALTH_FILTERS: { value: HealthFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'ok', label: '正常' },
  { value: 'fail', label: '连接失败' },
  { value: 'none', label: '未测试' },
]
/** 数据源当前健康状态（与 HealthBadge 同一口径：ok / fail / none） */
const healthOf = (ds: DataSource): Exclude<HealthFilter, 'all'> =>
  ds.last_test_ok === true ? 'ok' : ds.last_test_ok === false ? 'fail' : 'none'
const HEALTH_LABEL: Record<string, string> = { ok: '正常', fail: '连接失败', none: '未测试' }

/* ---------- Run25-D 列表排序（纯前端内存态，作用于搜索/筛选之后；三态循环 升序→降序→取消） ---------- */
type SortKey = 'name' | 'db_type' | 'health' | 'last_tested_at' | 'created_at'
type SortDir = 'asc' | 'desc'
type SortState = { key: SortKey; dir: SortDir } | null
const SORT_COLUMNS: { key: SortKey; label: string }[] = [
  { key: 'name', label: '名称' },
  { key: 'db_type', label: '类型' },
  { key: 'health', label: '健康状态' },
  { key: 'last_tested_at', label: '最近测试' },
  { key: 'created_at', label: '创建时间' },
]

/** 排序列取值：名称/类型按显示文本、健康按语义序（正常→异常→未知）、时间按时间戳（空值恒排最后） */
const sortValue = (ds: DataSource, key: SortKey): string | number | null => {
  switch (key) {
    case 'name':
      return ds.name
    case 'db_type':
      return DB_LABELS[ds.db_type] || ds.db_type
    case 'health':
      return healthOf(ds) === 'ok' ? 0 : healthOf(ds) === 'fail' ? 1 : 2
    case 'last_tested_at':
      return ds.last_tested_at ? (parseServerTime(ds.last_tested_at)?.getTime() ?? null) : null
    case 'created_at':
      return ds.created_at ? (parseServerTime(ds.created_at)?.getTime() ?? null) : null
  }
}

/** 排序条按钮（卡片网格布局无表格表头，用筛选条同款交互承载排序；点击 升序→降序→取消 循环） */
function SortBar({ sort, onToggle }: { sort: SortState; onToggle: (k: SortKey) => void }) {
  return (
    <div data-testid="ds-sort-bar" className="mb-4 flex flex-wrap items-center gap-1.5">
      <span className="mr-1 text-[11px] text-[var(--text-3)]">排序</span>
      {SORT_COLUMNS.map((col) => {
        const active = sort?.key === col.key
        const dir = active ? sort!.dir : null
        const sortLabel = active ? `，当前${dir === 'asc' ? '升序' : '降序'}` : ''
        return (
          <button
            key={col.key}
            type="button"
            data-testid={`ds-sort-${col.key}`}
            onClick={() => onToggle(col.key)}
            aria-label={`按${col.label}排序${sortLabel}`}
            aria-pressed={active}
            title={
              !active
                ? `按${col.label}排序`
                : dir === 'asc'
                  ? `按${col.label}排序（当前升序，再次点击降序）`
                  : `按${col.label}排序（当前降序，再次点击取消）`
            }
            className={`inline-flex cursor-pointer select-none items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] transition-colors ${
              active
                ? 'border-[var(--accent)] bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] text-[var(--accent)]'
                : 'border-[var(--border)] bg-[var(--bg-card)] text-[var(--text-2)] hover:border-[var(--text-3)]'
            }`}
          >
            {col.label}
            {active && (
              <span aria-label={`排序指示：按${col.label}${dir === 'asc' ? '升序' : '降序'}`} className="text-[9px] leading-none text-[var(--accent)]">
                {dir === 'asc' ? '▲' : '▼'}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}

/* Run24-D 多选：卡片首复选框（同 SchedulesPage K3 / ApiKeysPage Run23-E——全站「无原生 checkbox」约定，设计令牌自绘） */
function RowCheck({ checked, onChange, title, testId }: { checked: boolean; onChange: () => void; title?: string; testId?: string }) {
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={checked}
      aria-label={title}
      title={title}
      data-testid={testId}
      onClick={(e) => {
        e.stopPropagation()
        onChange()
      }}
      className={`flex h-[16px] w-[16px] shrink-0 items-center justify-center rounded-[5px] border transition-all duration-150 ${
        checked
          ? 'border-[var(--accent)] bg-[var(--accent)] shadow-[0_0_8px_color-mix(in_srgb,var(--accent)_40%,transparent)]'
          : 'border-[var(--border-strong)] bg-transparent hover:border-[var(--accent)]'
      }`}
    >
      {checked && (
        <svg width="10" height="10" viewBox="0 0 16 16" fill="none" stroke="white" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
          <path d="M3 8.5l3.2 3.2L13 4.5" />
        </svg>
      )}
    </button>
  )
}

export default function DataSourcesPage() {
  const [items, setItems] = useState<DataSource[]>([])
  const [form, setForm] = useState<any>(EMPTY)
  const [editing, setEditing] = useState<DataSource | null>(null)
  const [showForm, setShowForm] = useState(false)
  const [showPwd, setShowPwd] = useState(false)
  /** B21：测试中状态机——单行测试与批量测试共用同一集合；非空即视为有测试在跑 */
  const [testingIds, setTestingIds] = useState<Set<number>>(new Set())
  /** B21：批量测试进行中（禁用「全部测试」防连点，行内测试按钮同步禁用防并发） */
  const [batchTesting, setBatchTesting] = useState(false)
  const isTesting = (id: number) => testingIds.has(id)
  const [deleting, setDeleting] = useState<DataSource | null>(null)
  const [refs, setRefs] = useState<{ total: number; flows: { id: number; name: string }[] } | null>(null)
  const [refsLoading, setRefsLoading] = useState(false)
  /** D2：列表加载态 / 加载失败态 */
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  /** F4：标签筛选（null = 全部） */
  const [filterTag, setFilterTag] = useState<string | null>(null)
  /** B23：名称搜索——输入即时回显、过滤用 300ms 防抖值（与 tag 筛选 AND 叠加，大小写不敏感） */
  const [keyword, setKeyword] = useState('')
  const [debouncedKeyword, setDebouncedKeyword] = useState('')
  useEffect(() => {
    const t = setTimeout(() => setDebouncedKeyword(keyword), 300)
    return () => clearTimeout(t)
  }, [keyword])
  /** W1：浏览表结构弹窗（表列表 → 展开列结构；表名/列名一键复制） */
  const [browsing, setBrowsing] = useState<DataSource | null>(null)
  const [tables, setTables] = useState<TableSchema[] | null>(null)
  const [tablesLoading, setTablesLoading] = useState(false)
  const [tablesError, setTablesError] = useState('')
  /** Run40-E：浏览时返回的数据源脱敏配置（mask_fields），命中列名显示 🔒 */
  const [browseMaskFields, setBrowseMaskFields] = useState<string[]>([])
  const [expandedTables, setExpandedTables] = useState<Set<string>>(new Set())
  /** Run51-A：浏览弹窗内搜索——表名/字段名子串过滤（大小写不敏感，≥1 字即时生效；Esc/清空复原；不改变展开语义） */
  const [browseSearch, setBrowseSearch] = useState('')
  /** 最近复制的标识（`table:<名>` / `col:<表>.<列>`），用于按钮勾选反馈 */
  const [copiedKey, setCopiedKey] = useState<string | null>(null)
  /** Run52-B：表数据预览——previewFor=预览中的表名（弹窗叠加在浏览弹窗之上，可点其他表预览按钮直接切换） */
  const [previewFor, setPreviewFor] = useState<string | null>(null)
  const [previewData, setPreviewData] = useState<TablePreview | null>(null)
  const [previewLoading, setPreviewLoading] = useState(false)
  const [previewError, setPreviewError] = useState('')
  /** Run53-D：预览关键词——≥1 字防抖 300ms 后 SQL 层过滤（搜索仅作用于当前表，切换表/关闭清空；Esc/× 清空复原） */
  const [previewKeyword, setPreviewKeyword] = useState('')
  const [debouncedPreviewKeyword, setDebouncedPreviewKeyword] = useState('')
  /** Run53-D：预览 limit 分档 50 → 200 → 500（「加载更多」逐档提升，到 500 隐藏；搜索中禁用） */
  const [previewLimit, setPreviewLimit] = useState(50)
  /** Run53-D：加载更多进行中——保留已渲染表格不闪屏，仅按钮转加载态 */
  const [previewMoreLoading, setPreviewMoreLoading] = useState(false)
  /** Run54-C：预览列排序——表头点击 升序→降序→取消 三态循环（key=列下标，rows 为数组行）；
   * 纯客户端排序作用于「已加载行」（当前 limit 内），不重新请求后端；切换表/搜索词变化取消 */
  const [previewSort, setPreviewSort] = useState<{ key: number; dir: 'asc' | 'desc' } | null>(null)
  const onPreviewSortToggle = (colIndex: number) => {
    setPreviewSort((s) => {
      if (!s || s.key !== colIndex) return { key: colIndex, dir: 'asc' }
      if (s.dir === 'asc') return { key: colIndex, dir: 'desc' }
      return null
    })
  }
  /** Run24-D：健康状态筛选（all = 全部；与名称搜索、标签筛选 AND 叠加） */
  const [filterHealth, setFilterHealth] = useState<HealthFilter>('all')
  /** Run25-D：列表排序（纯前端内存态；点击循环 升序→降序→取消，null=未排序恢复后端顺序） */
  const [sort, setSort] = useState<SortState>(null)
  const onSortToggle = (key: SortKey) => {
    setSort((s) => {
      if (!s || s.key !== key) return { key, dir: 'asc' }
      if (s.dir === 'asc') return { key, dir: 'desc' }
      return null
    })
  }
  /** Run24-D：多选批量删除（Set<number>，K3 同款交互；批量操作只作用于当前筛选下可见的选中项） */
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [batchBusy, setBatchBusy] = useState(false)
  const [batchDeleteOpen, setBatchDeleteOpen] = useState(false)
  /** Run31-F 复制数据源：dupSource=待复制的源（弹窗打开），dupDone=复制成功后的新数据源（成功面板 + 一键跳转编辑） */
  const [dupSource, setDupSource] = useState<DataSource | null>(null)
  const [dupName, setDupName] = useState('')
  const [dupBusy, setDupBusy] = useState(false)
  const [dupDone, setDupDone] = useState<DataSource | null>(null)
  /** Run42-D 测试历史：historyFor=查看对象（弹窗打开），historyLogs=最近 N 次（倒序，null=未加载） */
  const [historyFor, setHistoryFor] = useState<DataSource | null>(null)
  const [historyLogs, setHistoryLogs] = useState<DataSourceTestLog[] | null>(null)
  const [historyLoading, setHistoryLoading] = useState(false)
  const [historyError, setHistoryError] = useState('')
  /** Run58-A 数据源定义导出/导入 JSON：导出直接下载 datasources.json；导入先解析文件
   *  确认条数（importPreview）→ 提交 → toast 汇总 + 刷新列表 */
  const importFileRef = useRef<HTMLInputElement>(null)
  const [importPreview, setImportPreview] = useState<{ payload: any; count: number } | null>(null)
  const [importBusy, setImportBusy] = useState(false)

  /* M3 移动形态：渲染层分叉开关（<768px 卡片网格 + ActionSheet；≥1024 桌面 DOM 零回归）。
     sheetDs=点中的数据源（ActionSheet 承载桌面卡片底部的 6 个行内动作）；moreOpen=页头「更多」菜单 */
  const isMobile = useMediaQuery('(max-width: 767px)')
  const [sheetDs, setSheetDs] = useState<DataSource | null>(null)
  const [moreOpen, setMoreOpen] = useState(false)

  /** Run42-D：打开「测试历史」弹窗并拉取最近 20 次（失败 400 不影响——历史端点独立于测试结果） */
  const openHistory = async (ds: DataSource) => {
    setHistoryFor(ds)
    setHistoryLogs(null)
    setHistoryError('')
    setHistoryLoading(true)
    try {
      setHistoryLogs(await dataSourceApi.testHistory(ds.id))
    } catch (err: any) {
      setHistoryError(err?.message || String(err))
    } finally {
      setHistoryLoading(false)
    }
  }

  const load = async () => {
    setLoading(true)
    setLoadError('')
    try {
      setItems(await dataSourceApi.list())
    } catch (err: any) {
      setLoadError(err.message)
    } finally {
      setLoading(false)
    }
  }
  useEffect(() => {
    load()
  }, [])

  const openCreate = () => {
    setEditing(null)
    setForm(EMPTY)
    setShowPwd(false)
    setShowForm(true)
  }

  const openEdit = (ds: DataSource) => {
    setEditing(ds)
    setForm({
      name: ds.name,
      db_type: ds.db_type,
      host: ds.host || '',
      port: ds.port || 3306,
      database: ds.database || '',
      username: ds.username || '',
      password: '', // 留空 = 保持原密码不变
      options: ds.options || {},
      tags: ds.tags || [],
      mask_fields: ds.mask_fields || [],
    })
    setShowPwd(false)
    setShowForm(true)
  }

  const closeForm = () => {
    setShowForm(false)
    setEditing(null)
    setForm(EMPTY)
  }

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      if (editing) {
        await dataSourceApi.patch(editing.id, form)
        const refs = await dataSourceApi.referencingFlows(editing.id)
        closeForm()
        load()
        if (refs.length > 0) {
          toast.success(
            `已保存。该数据源被 ${refs.length} 个流程引用：${refs.map((r) => `「${r.name}」`).join('、')}。如修改了连接信息，请到相关流程重新测试运行。`,
          )
        } else {
          toast.success('已保存。')
        }
      } else {
        await dataSourceApi.create(form)
        closeForm()
        toast.success(`已创建数据源「${form.name}」`)
        load()
      }
    } catch (err: any) {
      toast.error(err.message)
    }
  }

  /**
   * H3/B21：测试单条连接并落库健康状态；返回是否成功（批量汇总用）。
   * 单行测试与批量测试共用同一流转：灰 → 蓝脉冲（测试中）→ 绿/红。
   * 失败 400 的 detail 也带 tested_at，即时刷新卡片徽标。
   * silent=true 时抑制单条 toast（批量场景由末尾汇总 toast 统一汇报）。
   */
  const test = async (id: number, opts: { silent?: boolean } = {}): Promise<boolean> => {
    setTestingIds((prev) => new Set(prev).add(id))
    let ok = false
    try {
      const r = await dataSourceApi.test(id)
      setItems((prev) => prev.map((ds) => (ds.id === id ? { ...ds, last_test_ok: true, last_tested_at: r.tested_at ?? new Date().toISOString() } : ds)))
      ok = true
      if (!opts.silent) toast.success(`数据源 #${id}: ${r.message}`)
    } catch (err: any) {
      const detail = err?.message
      const testedAt = detail && typeof detail === 'object' ? detail.tested_at : undefined
      setItems((prev) => prev.map((ds) => (ds.id === id ? { ...ds, last_test_ok: false, last_tested_at: testedAt ?? new Date().toISOString() } : ds)))
      if (!opts.silent) toast.error(`数据源 #${id}: ${detail && typeof detail === 'object' ? detail.message : detail}`)
    } finally {
      setTestingIds((prev) => {
        const next = new Set(prev)
        next.delete(id)
        return next
      })
    }
    return ok
  }

  /** B21：一键全部测试——串行逐条调用既有测试端点（避免并发打爆连接），结束 toast 汇总「N 个成功 / M 个失败」。 */
  const testAll = async () => {
    if (batchTesting || testingIds.size > 0 || items.length === 0) return
    setBatchTesting(true)
    const results: { name: string; ok: boolean }[] = []
    try {
      for (const ds of items) {
        results.push({ name: ds.name, ok: await test(ds.id, { silent: true }) })
      }
    } finally {
      setBatchTesting(false)
    }
    const failed = results.filter((r) => !r.ok)
    if (failed.length === 0) {
      toast.success(`全部测试通过：${results.length} 个成功 / 0 个失败`)
    } else {
      toast.error(`测试完成：${results.length - failed.length} 个成功 / ${failed.length} 个失败：${failed.map((f) => `「${f.name}」`).join('、')}`)
    }
  }

  /** W1：打开「浏览表结构」弹窗并拉取表结构（失败 400 detail 透传展示，不白屏） */
  const openBrowse = async (ds: DataSource) => {
    setBrowsing(ds)
    setTables(null)
    setTablesError('')
    setExpandedTables(new Set())
    setBrowseSearch('') // Run51-A：每次打开弹窗重置搜索词
    setCopiedKey(null)
    setPreviewFor(null) // Run52-B：换数据源浏览时关闭残留预览区
    setTablesLoading(true)
    try {
      const r = await dataSourceApi.tables(ds.id)
      setTables(r.tables)
      setBrowseMaskFields(r.mask_fields || [])
      // 加载完成后默认展开第一张表，减少一次点击（对齐 SQL 编辑器表结构侧栏行为）
      setExpandedTables(new Set(r.tables.slice(0, 1).map((t) => t.name)))
    } catch (err: any) {
      setTablesError(err?.message || String(err))
    } finally {
      setTablesLoading(false)
    }
  }

  const toggleTable = (name: string) =>
    setExpandedTables((prev) => {
      const next = new Set(prev)
      if (next.has(name)) next.delete(name)
      else next.add(name)
      return next
    })

  /** Run53-D：预览查询单一入口——openPreview / 关键词防抖 / 加载更多 共用（SQL 层过滤 + limit 分档） */
  const fetchPreview = useCallback(
    async (table: string, limit: number, kw: string) => {
      if (!browsing) return
      setPreviewError('')
      setPreviewLoading(true)
      try {
        setPreviewData(await dataSourceApi.previewTable(browsing.id, table, limit, kw.trim() || undefined))
      } catch (err: any) {
        setPreviewError(err?.message || String(err))
      } finally {
        setPreviewLoading(false)
        setPreviewMoreLoading(false)
      }
    },
    [browsing],
  )

  /** Run53-D：关键词防抖（≥1 字生效 300ms；空串 = 不过滤）；切换表时在 openPreview 里同步清空 */
  useEffect(() => {
    if (!previewFor) return
    const t = setTimeout(() => setDebouncedPreviewKeyword(previewKeyword), 300)
    return () => clearTimeout(t)
  }, [previewKeyword, previewFor])

  /** Run53-D：预览表 / limit 档位 / 防抖后关键词变化 → 重新查询（打开预览、加载更多、搜索过滤共用） */
  useEffect(() => {
    if (previewFor && browsing) {
      fetchPreview(previewFor, previewLimit, debouncedPreviewKeyword)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [previewFor, previewLimit, debouncedPreviewKeyword])

  /** Run52-B：打开/切换表数据预览（纯查询；弹窗已开时点其他表预览按钮直接换内容）
   * Run53-D：切换表清空搜索词与 limit 档位（搜索仅作用于当前表）
   * Run54-C：切换表取消列排序（回默认序） */
  const openPreview = (table: string) => {
    if (!browsing) return
    setPreviewFor(table)
    setPreviewData(null)
    setPreviewError('')
    setPreviewKeyword('')
    setDebouncedPreviewKeyword('')
    setPreviewLimit(50)
    setPreviewMoreLoading(false)
    setPreviewSort(null)
    setPreviewCtx(null) // Run55-A：切换表关闭可能悬空的右键菜单
  }

  /** Run53-D：「加载更多」——limit 50 → 200 → 500 逐档重查（整体替换渲染；保留旧表格不闪屏）；
   * 已到 500 / 搜索中（过滤结果集重查防语义混乱）/ 加载中 均不可点 */
  const loadMorePreview = () => {
    if (!previewFor || previewMoreLoading || previewLimit >= 500 || previewKeyword.trim()) return
    setPreviewMoreLoading(true)
    setPreviewLimit((prev) => (prev < 200 ? 200 : 500))
  }

  /* Run54-C 预览列排序派生行：先过滤（后端 SQL 层 keyword 过滤，previewData.rows 即已过滤集）后排序——
   * 客户端排序仅作用于「已加载行」（当前 limit 内），不重新请求后端；副本排序不改原始 rows（稳定）；
   * 空值（null/undefined）恒排最后（升/降序都最后）、数值按数值比（避免「10」<「9」字符串序）、
   * 字符串 localeCompare('zh-CN')（ISO 日期串按字符串比即可）、混合类型转字符串比不抛错（仿 ResultTable）。 */
  const previewSortedRows = useMemo(() => {
    if (!previewData || !previewSort) return previewData?.rows ?? []
    const { key, dir } = previewSort
    const sign = dir === 'asc' ? 1 : -1
    return [...previewData.rows].sort((a, b) => {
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
  }, [previewData, previewSort])

  /** Run54-C：搜索词变化 → 取消排序回默认序（切换表在 openPreview 里同步清空；limit 变化不重置——加载更多后排序保持） */
  useEffect(() => {
    setPreviewSort(null)
  }, [debouncedPreviewKeyword])

  /* ---------- Run55-A：预览单元格右键复制 + 导出当前预览 CSV（所见即所导） ---------- */
  /** 右键菜单状态：光标位置 + 行数组引用 + 列下标（仅 td 上右键弹出，空白区不弹） */
  const [previewCtx, setPreviewCtx] = useState<{ x: number; y: number; row: any[]; col: number } | null>(null)
  const previewMenuRef = useRef<HTMLDivElement | null>(null)

  const openPreviewCtx = useCallback((e: ReactMouseEvent<HTMLTableCellElement>, row: any[], col: number) => {
    e.preventDefault() // 屏蔽浏览器默认右键菜单
    e.stopPropagation()
    setPreviewCtx({ x: e.clientX, y: e.clientY, row, col })
  }, [])

  /* 菜单打开期间挂 window 级监听（capture 阶段）：表格外左键点击 / 任意右键 → 关闭（菜单内点击由容器 stopPropagation 拦截） */
  useEffect(() => {
    if (!previewCtx) return
    const onDocClick = (e: MouseEvent) => {
      if (previewMenuRef.current && !previewMenuRef.current.contains(e.target as Node)) setPreviewCtx(null)
    }
    const onDocCtx = () => setPreviewCtx(null)
    window.addEventListener('click', onDocClick, true)
    window.addEventListener('contextmenu', onDocCtx, true)
    return () => {
      window.removeEventListener('click', onDocClick, true)
      window.removeEventListener('contextmenu', onDocCtx, true)
    }
  }, [previewCtx])

  /** Run55-A 复制单元格值（空值提示（空）；语义与 ResultTable 一致——数值不带千分位） */
  const previewCopyCell = useCallback(async () => {
    if (!previewCtx) return
    const v = previewCtx.row?.[previewCtx.col]
    const empty = v === null || v === undefined
    const ok = await copyText(cellCopyText(v))
    if (ok) toast.success(empty ? '已复制单元格（空）' : '已复制单元格')
    else toast.error('复制失败：剪贴板不可用')
    setPreviewCtx(null)
  }, [previewCtx])

  /** Run55-A 复制整行：TSV 制表符分隔（列序与预览表格一致），末尾 \n 便于 Excel 多行粘贴 */
  const previewCopyRow = useCallback(async () => {
    if (!previewCtx || !previewData) return
    const cols = previewData.columns
    const tsv = cols.map((_, ci) => cellCopyText(previewCtx.row?.[ci])).join('\t') + '\n'
    const ok = await copyText(tsv)
    if (ok) toast.success(`已复制整行（${cols.length} 列）`)
    else toast.error('复制失败：剪贴板不可用')
    setPreviewCtx(null)
  }, [previewCtx, previewData])

  /** Run55-A 导出 CSV：基于当前「搜索过滤 + 排序后」的 previewSortedRows（所见即所导）；
   * UTF-8 BOM（\uFEFF）防 Excel 中文乱码；表头 = 当前列；空值导出空串；
   * Blob + a[download] 触发下载 preview_{table}.csv；无数据时按钮禁用（此 handler 兜底不执行）。 */
  const exportPreviewCsv = useCallback(() => {
    if (!previewFor || !previewData || previewSortedRows.length === 0) return
    const cols = previewData.columns
    const csvCell = (v: unknown) => {
      const s = cellCopyText(v)
      return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
    }
    const lines = [cols.map((c) => csvCell(c.name)).join(',')]
    for (const row of previewSortedRows) {
      lines.push(cols.map((_, ci) => csvCell(row?.[ci])).join(','))
    }
    const blob = new Blob(['\uFEFF' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `preview_${previewFor.replace(/[\\/:*?"<>|\s]/g, '_')}.csv`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
    toast.success(`已导出 ${previewSortedRows.length} 行（${a.download}）`)
  }, [previewFor, previewData, previewSortedRows])

  /* ---------- Run51-A：浏览弹窗表结构搜索过滤（前端本地，零后端改动） ---------- */
  // 搜索词：trim + 小写，空串 = 不过滤
  const browseTerm = browseSearch.trim().toLowerCase()
  // 表名命中 → 整表展示全列；仅字段命中 → 表保留、只展示命中列（类型/可空/脱敏标识不丢）
  const filteredBrowseTables = useMemo(() => {
    if (!browseTerm) return tables ?? []
    return (tables ?? []).filter(
      (t) =>
        t.name.toLowerCase().includes(browseTerm) ||
        t.columns.some((c) => c.name.toLowerCase().includes(browseTerm)),
    )
  }, [tables, browseTerm])
  const browseVisibleCols = (t: TableSchema) => {
    if (!browseTerm || t.name.toLowerCase().includes(browseTerm)) return t.columns
    return t.columns.filter((c) => c.name.toLowerCase().includes(browseTerm))
  }

  /** W1：表名/列名一键复制（Clipboard API + execCommand 降级，成功 toast + 按钮勾选反馈） */
  const copyName = async (key: string, text: string) => {
    if (await copyText(text)) {
      setCopiedKey(key)
      toast.success(`已复制「${text}」`)
      setTimeout(() => setCopiedKey((prev) => (prev === key ? null : prev)), 1200)
    } else {
      toast.error('复制失败，请手动选择复制')
    }
  }

  /** B3：点删除先查引用它的流程（后端扫描 flows.dsl），弹窗里列出影响面 */
  const confirmDelete = async (ds: DataSource) => {
    setDeleting(ds)
    setRefs(null)
    setRefsLoading(true)
    try {
      setRefs(await dataSourceApi.refs(ds.id))
    } catch {
      setRefs(null) // 查询失败则退化为现状文案，不阻断删除
    } finally {
      setRefsLoading(false)
    }
  }

  const remove = async (ds: DataSource) => {
    try {
      await dataSourceApi.remove(ds.id)
      setDeleting(null)
      setRefs(null)
      toast.success(`已删除数据源「${ds.name}」`)
      load()
    } catch (err: any) {
      toast.error(`删除失败：${err.message}`)
    }
  }

  const set = (k: string, v: any) => setForm({ ...form, [k]: v })
  /** Run39-E：options 子字段合并写入（避免整对象替换互相覆盖，如 sqlite path 与 connect_timeout） */
  const setOption = (k: string, v: any) => set('options', { ...(form.options || {}), [k]: v })
  /** Run39-E：高级折叠区展开态（默认收起） */
  const [showAdvanced, setShowAdvanced] = useState(false)

  /** F4：全部出现过的标签（按首次出现顺序去重），供筛选条使用 */
  const allTags = useMemo(() => {
    const seen = new Set<string>()
    items.forEach((ds) => (ds.tags || []).forEach((t) => seen.add(t)))
    return [...seen]
  }, [items])
  /** B23/Run24-D：名称搜索 + 标签筛选 + 健康状态叠加（AND）；hasFilter 驱动过滤条件指示器 */
  const hasFilter = debouncedKeyword.trim() !== '' || filterTag !== null || filterHealth !== 'all'
  /** B23/Run24-D：无匹配 EmptyState 的当前条件描述（如：关键词「x」 + 标签「y」 + 状态「连接失败」） */
  const filterDesc = [
    debouncedKeyword.trim() !== '' ? `关键词「${debouncedKeyword.trim()}」` : '',
    filterTag ? `标签「${filterTag}」` : '',
    filterHealth !== 'all' ? `状态「${HEALTH_LABEL[filterHealth]}」` : '',
  ]
    .filter(Boolean)
    .join(' + ')
  const filteredItems = useMemo(() => {
    const q = debouncedKeyword.trim().toLowerCase()
    return items.filter((ds) => {
      if (q && !ds.name.toLowerCase().includes(q)) return false
      if (filterTag && !(ds.tags || []).includes(filterTag)) return false
      if (filterHealth !== 'all' && healthOf(ds) !== filterHealth) return false
      return true
    })
  }, [items, debouncedKeyword, filterTag, filterHealth])
  /** Run25-D：排序派生（副本排序不改原始 items；Array.sort 稳定 → 等值保持后端顺序；作用于筛选结果之后，与搜索/筛选叠加不丢行） */
  const sortedItems = useMemo(() => {
    if (!sort) return filteredItems
    const { key, dir } = sort
    const sign = dir === 'asc' ? 1 : -1
    return [...filteredItems].sort((a, b) => {
      const va = sortValue(a, key)
      const vb = sortValue(b, key)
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
  }, [filteredItems, sort])
  /** H3：上次测试失败的数据源（异常汇总条） */
  const failedItems = items.filter((ds) => ds.last_test_ok === false)
  /** Run24-D：全选本页（以当前筛选结果为准）；visibleSelected = 当前可见且被勾选（搜索/筛选变化后隐藏的选中项不参与批量操作） */
  const allSelected = filteredItems.length > 0 && filteredItems.every((ds) => selected.has(ds.id))
  const visibleSelected = useMemo(() => filteredItems.filter((ds) => selected.has(ds.id)), [filteredItems, selected])
  const toggleAll = () => setSelected(allSelected ? new Set() : new Set(filteredItems.map((ds) => ds.id)))
  const toggleOne = (id: number) =>
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  /** Run24-D：批量删除——一次请求走后端 batch-delete（越权/不存在跳过）；结束后清空选中并刷新（列表与健康统计联动） */
  const batchRemove = async () => {
    if (batchBusy || visibleSelected.length === 0) return
    setBatchBusy(true)
    try {
      const r = await dataSourceApi.batchDelete(visibleSelected.map((ds) => ds.id))
      setBatchDeleteOpen(false)
      const skippedNames = r.skipped.map((s) => items.find((ds) => ds.id === s.id)?.name ?? `#${s.id}`)
      const suffix = skippedNames.length ? `，${skippedNames.length} 项跳过（${skippedNames.join('、')}）` : ''
      toast.success(`已删除 ${r.deleted} 个数据源${suffix}`)
      setSelected(new Set())
      load()
    } catch (err: any) {
      toast.error(`批量删除失败：${err.message}`)
    } finally {
      setBatchBusy(false)
    }
  }

  /** Run31-F：打开复制弹窗（名称预填「原名（副本）」，可改） */
  const openDuplicate = (ds: DataSource) => {
    setDupSource(ds)
    setDupName(`${ds.name}（副本）`)
    setDupDone(null)
    setDupBusy(false)
  }

  const closeDuplicate = () => {
    if (dupBusy) return
    setDupSource(null)
    setDupDone(null)
  }

  /** Run31-F：调用复制端点 → 列表刷新 + toast（提示密码需重新填写）+ 成功面板提供「一键跳转编辑」 */
  const doDuplicate = async () => {
    if (!dupSource || dupBusy) return
    const name = dupName.trim()
    if (!name) {
      toast.error('名称不能为空')
      return
    }
    setDupBusy(true)
    try {
      const copy = await dataSourceApi.duplicate(dupSource.id, { name })
      setDupDone(copy)
      load()
      toast.success(`已复制为「${copy.name}」：密码未复制，需重新填写`)
    } catch (err: any) {
      toast.error(`复制失败：${err.message}`)
    } finally {
      setDupBusy(false)
    }
  }

  /** Run31-F：复制成功后一键跳转编辑（表单密码留空 → 直接补填） */
  const dupJumpToEdit = () => {
    if (!dupDone) return
    const copy = dupDone
    setDupSource(null)
    setDupDone(null)
    openEdit(copy)
  }

  /** Run58-A：导出数据源定义（datasources.json）——连接参数全量，密码/密文绝不随包；
   *  toast 明确提示「密码需导入后重新配置」（与 Run57-A 流程包同一语义） */
  const doExportDatasources = async () => {
    try {
      await dataSourceApi.exportDatasources()
      toast.success(`已导出 datasources.json（${items.length} 条数据源定义；密码不随包，导入后需重新配置）`)
    } catch (err: any) {
      toast.error(`导出失败：${err.message}`)
    }
  }

  /** Run58-A：文件选择 → 解析 JSON（兼容 export 形状 / {datasources:[...]} / 裸数组）→
   *  确认弹窗显示将新建 N 条；解析失败 toast 报错不提交 */
  const onImportFileSelected = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    if (!f) return
    try {
      const text = await f.text()
      const payload = JSON.parse(text)
      let list: unknown = Array.isArray(payload) ? payload : (payload as any)?.datasources
      if (!Array.isArray(list)) throw new Error('缺少 datasources 数组')
      const normalized = Array.isArray(payload) ? { datasources: payload } : payload
      setImportPreview({ payload: normalized, count: list.length })
    } catch (err: any) {
      toast.error(`导入文件解析失败：${err.message}`)
    } finally {
      if (importFileRef.current) importFileRef.current.value = ''
    }
  }

  /** Run58-A：确认导入 → toast 汇总（导入 N 条 / 跳过 M 条 / 警告数）+ 刷新列表 */
  const doImportDatasources = async () => {
    if (!importPreview || importBusy) return
    setImportBusy(true)
    try {
      const r = await dataSourceApi.importDatasources(importPreview.payload)
      const warnTxt = r.warnings.length ? `，${r.warnings.length} 条需注意（密码未随包，导入后需重新配置再测试）` : ''
      toast.success(`已导入 ${r.imported} 条数据源（跳过 ${r.skipped.length} 条非法条目）${warnTxt}`)
      setImportPreview(null)
      load()
    } catch (err: any) {
      toast.error(`导入失败：${err.message}`)
    } finally {
      setImportBusy(false)
    }
  }

  return (
    <div className="mx-auto max-w-6xl p-6 max-md:p-3">
      {/* M3 双形态页头：手机 = sticky 页头 + 「新增」主钮 + 更多菜单（导入/导出/全部测试）；
          桌面 page-head 原样保留。隐藏 file input 两形态共用（导入动作都要触发它）。 */}
      {isMobile ? (
        <>
          <MobilePageHeader
            title="数据源"
            subtitle="连接外部业务库，供流程节点查询"
            actions={
              <button onClick={openCreate} data-testid="ds-mobile-create" className="flex h-10 items-center gap-1 rounded-[10px] bg-[var(--accent)] px-3.5 text-[14px] font-medium text-white active:opacity-80">
                <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden>
                  <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
                </svg>
                新增
              </button>
            }
          />
          {/* 次要操作横条：搜索 + 全部测试 + ⋯（导入 / 导出 / 全部测试收进 ActionSheet） */}
          <div className="sticky top-[52px] z-30 flex items-center gap-2 border-b border-[var(--border)] bg-[color-mix(in_srgb,var(--bg1)_88%,transparent)] px-3 py-2 backdrop-blur-xl">
            <input
              data-testid="ds-search"
              inputMode="search"
              style={{ fontSize: 16 }}
              className="input min-w-0 flex-1"
              placeholder="搜索数据源名称…"
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
            />
            <button
              type="button"
              data-testid="ds-mobile-more"
              aria-label="更多操作"
              className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[10px] text-[var(--text-2)] active:bg-[var(--bg-hover)]"
              onClick={() => setMoreOpen(true)}
            >
              <svg width="16" height="16" viewBox="0 0 14 14" fill="currentColor" aria-hidden>
                <circle cx="7" cy="2.8" r="1.3" />
                <circle cx="7" cy="7" r="1.3" />
                <circle cx="7" cy="11.2" r="1.3" />
              </svg>
            </button>
          </div>
        </>
      ) : (
      /* 页面标题区：标题 + 说明 + 主操作（渐变按钮） */
      <div className="page-head">
        <div>
          <h1 className="text-[20px] font-bold tracking-tight text-[var(--text)]">数据源</h1>
          <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-[var(--text-3)]">
            连接外部业务库，供流程节点查询。连接密码加密存储。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={testAll}
            disabled={batchTesting || testingIds.size > 0 || items.length === 0}
            data-testid="ds-test-all"
            className="btn"
            title={items.length === 0 ? '暂无数据源' : batchTesting ? '测试进行中…' : '串行测试全部数据源连接'}
          >
            {batchTesting ? '测试中…' : '全部测试'}
          </button>
          {/* Run58-A：导出数据源定义 JSON（datasources.json，密码密文不随包） */}
          <button
            onClick={doExportDatasources}
            data-testid="ds-export"
            className="btn"
            title="导出数据源定义 JSON（数据源定义迁移/备份；密码不随包，导入后需重新配置）"
          >
            导出
          </button>
          {/* Run58-A：导入数据源定义 JSON（文件选择 → 确认弹窗 → 逐条重建） */}
          <button
            onClick={() => importFileRef.current?.click()}
            data-testid="ds-import"
            className="btn"
            title="从 datasources.json 导入数据源定义（名称冲突自动加「（导入）」后缀；密码需导入后重新配置）"
          >
            导入
          </button>
          <button onClick={openCreate} className="btn btn-primary">
            新增数据源
          </button>
        </div>
      </div>
      )}

      {/* B23：名称搜索（300ms 防抖，大小写不敏感）；任一过滤生效时展示当前条件并可一键清除。
          M3：手机已在页头横条渲染搜索框，此处仅桌面。 */}
      {!isMobile && (
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div className="relative">
          <svg
            aria-hidden="true"
            className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
            width="12"
            height="12"
            viewBox="0 0 16 16"
            fill="none"
          >
            <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.5" />
            <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
          <input
            data-testid="ds-search"
            className={`input w-56 pl-7 ${keyword ? 'pr-7' : ''}`}
            placeholder="搜索数据源名称…"
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
          />
          {keyword && (
            <button
              type="button"
              onClick={() => setKeyword('')}
              title="清空搜索"
              aria-label="清空搜索"
              className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
            >
              <svg width="9" height="9" viewBox="0 0 9 9" fill="none">
                <path d="M2 2L7 7M7 2L2 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
            </button>
          )}
        </div>
        {hasFilter && (
          <div
            data-testid="ds-filter-state"
            className="inline-flex flex-wrap items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--bg-card)] px-2.5 py-1 text-[11px] text-[var(--text-2)]"
          >
            <span className="text-[var(--text-3)]">过滤：</span>
            {debouncedKeyword.trim() !== '' && (
              <span className="rounded-md bg-[var(--bg-hover)] px-1.5 py-0.5">关键词「{debouncedKeyword.trim()}」</span>
            )}
            {filterTag && <span className="rounded-md bg-[var(--bg-hover)] px-1.5 py-0.5">标签「{filterTag}」</span>}
            {filterHealth !== 'all' && (
              <span className="rounded-md bg-[var(--bg-hover)] px-1.5 py-0.5">状态「{HEALTH_LABEL[filterHealth]}」</span>
            )}
            <button
              type="button"
              onClick={() => {
                setKeyword('')
                setFilterTag(null)
                setFilterHealth('all')
              }}
              className="rounded-md px-1.5 py-0.5 text-[var(--text-info)] transition-colors hover:bg-[var(--bg-hover)]"
            >
              清除
            </button>
          </div>
        )}
      </div>
      )}

      {/* Run24-D：健康状态筛选 chip 组（全部 / 正常 / 连接失败 / 未测试）；与搜索、标签筛选 AND 叠加 */}
      {items.length > 0 && (
        <div data-testid="ds-health-filter" className="mb-4 flex flex-wrap items-center gap-1.5">
          <span className="mr-1 text-[11px] text-[var(--text-3)]">按状态筛选</span>
          {HEALTH_FILTERS.map((opt) => (
            <button
              key={opt.value}
              type="button"
              data-testid={`ds-health-${opt.value}`}
              onClick={() => setFilterHealth(filterHealth === opt.value ? 'all' : opt.value)}
              aria-pressed={filterHealth === opt.value}
              className={`rounded-full border px-2.5 py-1 text-[11px] transition-colors ${
                filterHealth === opt.value
                  ? 'border-[var(--accent)] bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] text-[var(--accent)]'
                  : 'border-[var(--border)] bg-[var(--bg-card)] text-[var(--text-2)] hover:border-[var(--text-3)]'
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>
      )}

      {/* Run25-D：排序条（名称/类型/健康状态/最近测试/创建时间；点击 升序→降序→取消 循环，作用于筛选结果之上） */}
      {items.length > 0 && <SortBar sort={sort} onToggle={onSortToggle} />}

      {/* Run24-D 批量工具栏：勾选后出现（K3/ApiKeys 同款；空选择不渲染即天然禁用） */}
      {visibleSelected.length > 0 && (
        <div
          data-testid="ds-batch-toolbar"
          className="mb-4 flex flex-wrap items-center gap-2 rounded-xl border border-[color-mix(in_srgb,var(--accent)_30%,transparent)] bg-[color-mix(in_srgb,var(--accent)_7%,transparent)] px-3 py-2"
        >
          <span className="text-[12px] text-[var(--text-2)]">
            已选 <span className="tnum font-medium text-[var(--text)]">{visibleSelected.length}</span> 项
          </span>
          <button onClick={toggleAll} disabled={batchBusy} data-testid="ds-check-all" className="btn px-2 py-1 text-[11px]">
            {allSelected ? '取消全选' : '全选本页'}
          </button>
          <button
            onClick={() => setBatchDeleteOpen(true)}
            disabled={batchBusy}
            data-testid="btn-batch-delete-open"
            className="btn btn-danger px-2 py-1 text-[11px]"
          >
            批量删除
          </button>
          <button onClick={() => setSelected(new Set())} disabled={batchBusy} className="btn btn-ghost ml-auto px-2 py-1 text-[11px]">
            取消选择
          </button>
        </div>
      )}

      {/* F4：标签筛选条（仅当存在标签时展示；点击切换筛选） */}
      {allTags.length > 0 && (
        <div data-testid="ds-tag-filter" className="mb-4 flex flex-wrap items-center gap-1.5">
          <span className="mr-1 text-[11px] text-[var(--text-3)]">按标签筛选</span>
          <button
            onClick={() => setFilterTag(null)}
            className={`rounded-full border px-2.5 py-1 text-[11px] transition-colors ${
              filterTag === null
                ? 'border-[var(--accent)] bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] text-[var(--accent)]'
                : 'border-[var(--border)] bg-[var(--bg-card)] text-[var(--text-2)] hover:border-[var(--text-3)]'
            }`}
          >
            全部
          </button>
          {allTags.map((t) => (
            <button
              key={t}
              onClick={() => setFilterTag(filterTag === t ? null : t)}
              className={`rounded-full border px-2.5 py-1 text-[11px] transition-colors ${
                filterTag === t
                  ? 'border-[var(--accent)] bg-[var(--accent)]/12 text-[var(--accent)]'
                  : 'border-[var(--border)] bg-[var(--bg-card)] text-[var(--text-2)] hover:border-[var(--text-3)]'
              }`}
            >
              {t}
            </button>
          ))}
        </div>
      )}

      {/* H3：异常数据源汇总条（存在上次测试失败的数据源时展示） */}
      {failedItems.length > 0 && (
        <div
          data-testid="ds-health-alert"
          className="mb-4 flex flex-wrap items-center gap-1.5 rounded-[12px] border border-[rgba(239,68,68,0.35)] bg-[rgba(239,68,68,0.08)] px-3 py-2 text-[12px] text-[var(--text-danger)]"
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
            <line x1="12" y1="9" x2="12" y2="13" />
            <line x1="12" y1="17" x2="12.01" y2="17" />
          </svg>
          <span className="font-medium">{failedItems.length} 个数据源上次测试失败：</span>
          {failedItems.map((ds) => (
            <span key={ds.id} className="rounded-md bg-[rgba(239,68,68,0.15)] px-1.5 py-0.5 font-medium">
              {ds.name}
            </span>
          ))}
        </div>
      )}

      {loading && items.length === 0 ? (
        <CardListSkeleton count={6} />
      ) : loadError && items.length === 0 ? (
        <LoadError message={`数据源列表加载失败：${loadError}`} onRetry={load} />
      ) : items.length === 0 ? (
        <EmptyState
          dataTestId="ds-empty"
          title="还没有数据源"
          description="新增一个 MySQL / PostgreSQL / SQLite 连接，供流程查询节点使用。"
          action={
            <button onClick={openCreate} className="btn btn-primary" data-testid="btn-create-ds">
              新增数据源
            </button>
          }
        />
      ) : filteredItems.length === 0 ? (
        <EmptyState
          title="没有匹配的数据源"
          description={`当前筛选（${filterDesc}）没有匹配的数据源，试试更换条件或清除筛选。`}
          action={
            <button
              onClick={() => {
                setKeyword('')
                setFilterTag(null)
                setFilterHealth('all')
              }}
              className="btn"
            >
              清除筛选
            </button>
          }
        />
      ) : isMobile ? (
        /* M3 手机形态：数据源卡网格（2 列）——点卡弹 ActionSheet 承载全部动作；勾选进批量模式（BatchActionBar 浮底）。
           信息与桌面卡一致（状态/类型/连接信息/标签/脱敏），动作不再平铺行内按钮。 */
        <>
        {visibleSelected.length > 0 && (
          <BatchActionBar count={visibleSelected.length} onClose={() => setSelected(new Set())}>
            <button
              onClick={() => setBatchDeleteOpen(true)}
              disabled={batchBusy}
              data-testid="btn-batch-delete-open"
              className="min-h-[36px] flex-1 rounded-[10px] border border-[color-mix(in_srgb,var(--danger)_45%,transparent)] bg-[color-mix(in_srgb,var(--danger)_14%,transparent)] px-3 text-[13px] font-medium text-[var(--text-danger)] active:opacity-80"
            >
              删除
            </button>
          </BatchActionBar>
        )}
        <CardGrid cols={1}>
          {sortedItems.map((ds) => (
            <div
              key={ds.id}
              role="button"
              tabIndex={0}
              data-testid={`ds-card-${ds.id}`}
              onClick={() => setSheetDs(ds)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') setSheetDs(ds)
              }}
              className={`card card-hover flex cursor-pointer flex-col p-3.5 ${
                selected.has(ds.id) ? 'ring-1 ring-[var(--accent)]' : ''
              }`}
            >
              <div className="flex items-center gap-2">
                <RowCheck
                  checked={selected.has(ds.id)}
                  onChange={() => toggleOne(ds.id)}
                  title={selected.has(ds.id) ? `取消选择「${ds.name}」` : `选择「${ds.name}」`}
                  testId={`ds-check-${ds.id}`}
                />
                <StatusDot state={isTesting(ds.id) ? 'testing' : ds.last_test_ok === true ? 'ok' : ds.last_test_ok === false ? 'fail' : 'none'} />
                <span className="truncate text-[15px] font-semibold text-[var(--text)]">{ds.name}</span>
                <span className={`badge ds-fade-in ml-auto inline-flex shrink-0 items-center gap-1.5 ${DB_BADGE[ds.db_type] || ''}`}>
                  <span className="h-1.5 w-1.5 rounded-full" style={{ background: DB_DOT[ds.db_type] || '#a1a1aa' }} />
                  {DB_LABELS[ds.db_type] || ds.db_type}
                </span>
              </div>
              <div className="mt-2 space-y-1 font-mono text-[11px] text-[var(--text-2)]">
                {ds.db_type === 'sqlite' ? (
                  <div className="truncate">file: {ds.options?.path || ds.database || '-'}</div>
                ) : (
                  <>
                    <div className="truncate">
                      {ds.host}:{ds.port}/{ds.database}
                    </div>
                    <div className="text-[var(--text-3)]">用户: {ds.username || '-'}</div>
                  </>
                )}
              </div>
              <div className="mt-2.5 flex items-center gap-2 border-t border-[var(--border)] pt-2 text-[11px] text-[var(--text-3)]">
                <HealthBadge ds={ds} testing={isTesting(ds.id)} />
                {(ds.tags ?? []).length > 0 && (
                  <span className="ml-auto max-w-[50%] truncate" title={ds.tags!.join('、')}>
                    {ds.tags!.slice(0, 2).join(' · ')}
                    {(ds.tags ?? []).length > 2 ? ` +${ds.tags!.length - 2}` : ''}
                  </span>
                )}
              </div>
            </div>
          ))}
        </CardGrid>
        {/* 点卡 ActionSheet：浏览 / 测试连接 / 测试历史 / 编辑 / 复制 / 删除（与桌面卡片底部按钮一一对应） */}
        <ActionSheet
          open={!!sheetDs}
          title={sheetDs?.name}
          onClose={() => setSheetDs(null)}
          actions={
            sheetDs
              ? [
                  { label: '浏览表结构', onSelect: () => openBrowse(sheetDs) },
                  {
                    label: isTesting(sheetDs.id) ? '测试中…' : '测试连接',
                    disabled: batchTesting || isTesting(sheetDs.id),
                    onSelect: () => test(sheetDs.id),
                  },
                  { label: '测试历史', onSelect: () => openHistory(sheetDs) },
                  { label: '编辑', onSelect: () => openEdit(sheetDs) },
                  { label: '复制为副本', onSelect: () => openDuplicate(sheetDs) },
                  { label: '删除', danger: true, onSelect: () => confirmDelete(sheetDs) },
                ]
              : []
          }
        />
        </>
      ) : (
        /* Run33-F T3 卡片级联入场：key 随 id 集合变化，筛选/搜索后整组卡片重挂载重播（参照 FlowsPage）。
           注意：此处是三元分支的表达式位置，必须用块注释（花括号包裹的 JSX 注释会被解析为空对象字面量）。 */
        <Stagger
          key={sortedItems.map((ds) => ds.id).join(',')}
          delay={40}
          duration={200}
          variant="fade"
          className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3"
        >
          {sortedItems.map((ds) => (
            <div
              key={ds.id}
              className={`card card-hover rounded-[14px] flex h-full flex-col p-4 transition-shadow ${
                selected.has(ds.id) ? 'ring-1 ring-[var(--accent)]' : ''
              }`}
            >
              <div className="flex items-center gap-2">
                <RowCheck
                  checked={selected.has(ds.id)}
                  onChange={() => toggleOne(ds.id)}
                  title={selected.has(ds.id) ? `取消选择「${ds.name}」` : `选择「${ds.name}」`}
                  testId={`ds-check-${ds.id}`}
                />
                <StatusDot state={isTesting(ds.id) ? 'testing' : ds.last_test_ok === true ? 'ok' : ds.last_test_ok === false ? 'fail' : 'none'} />
                <HealthBadge ds={ds} testing={isTesting(ds.id)} />
                <span className="truncate text-[15px] font-semibold text-[var(--text)]">{ds.name}</span>
                <span className={`badge ds-fade-in ml-auto inline-flex shrink-0 items-center gap-1.5 ${DB_BADGE[ds.db_type] || ''}`}>
                  <span className="h-1.5 w-1.5 rounded-full" style={{ background: DB_DOT[ds.db_type] || '#a1a1aa' }} />
                  {DB_LABELS[ds.db_type] || ds.db_type}
                </span>
              </div>
              <div className="mt-2.5 space-y-1 font-mono text-[11px] text-[var(--text-2)]">
                {ds.db_type === 'sqlite' ? (
                  <div className="truncate">file: {ds.options?.path || ds.database || '-'}</div>
                ) : (
                  <>
                    <div>
                      {ds.host}:{ds.port}/{ds.database}
                    </div>
                    <div className="text-[var(--text-3)]">用户: {ds.username || '-'} · 密码已加密存储</div>
                  </>
                )}
              </div>
              {/* F4：标签 chips（空标签不渲染） */}
              {ds.tags && ds.tags.length > 0 && (
                <div className="mt-2.5 flex flex-wrap gap-1">
                  {ds.tags.map((t) => (
                    <span
                      key={t}
                      className="ds-fade-in rounded-md bg-[var(--bg-hover)] px-1.5 py-0.5 text-[10px] leading-4 text-[var(--text-2)]"
                    >
                      {t}
                    </span>
                  ))}
                </div>
              )}
              {/* Run40-E：脱敏字段配置（空配置不渲染）——列头提示数据安全状态 */}
              {ds.mask_fields && ds.mask_fields.length > 0 && (
                <div className="mt-2 flex flex-wrap items-center gap-1" title={`脱敏字段：${ds.mask_fields.join('、')}（输出层打码）`}>
                  <span className="inline-flex items-center gap-1 rounded-md border border-[rgba(245,158,11,0.35)] bg-[rgba(245,158,11,0.08)] px-1.5 py-0.5 text-[10px] leading-4 text-[var(--text-warn)]">
                    <LockIcon />
                    已脱敏 {ds.mask_fields.length} 项
                  </span>
                  {ds.mask_fields.slice(0, 4).map((m) => (
                    <span key={m} className="rounded bg-[var(--bg-hover)] px-1 py-0.5 font-mono text-[9px] text-[var(--text-3)]">
                      {m}
                    </span>
                  ))}
                </div>
              )}
              <div className="mt-3 flex gap-2 border-t border-[var(--border)] pt-2.5">
                <button onClick={() => openBrowse(ds)} className="btn text-[11px]">
                  浏览
                </button>
                <button onClick={() => test(ds.id)} disabled={batchTesting || isTesting(ds.id)} className="btn flex-1 justify-center text-[11px]">
                  {isTesting(ds.id) ? '测试中…' : '测试连接'}
                </button>
                {/* Run42-D：测试历史入口（图标按钮，与测试连接并列）→ 弹窗列出最近 N 次时间/成败/错误摘要 */}
                <button
                  onClick={() => openHistory(ds)}
                  data-testid={`ds-history-${ds.id}`}
                  title={`查看「${ds.name}」的测试历史`}
                  aria-label={`查看「${ds.name}」的测试历史`}
                  className="btn shrink-0 px-2 text-[11px]"
                >
                  <IconHistory />
                </button>
                <button onClick={() => openEdit(ds)} className="btn text-[11px]">
                  编辑
                </button>
                <button onClick={() => openDuplicate(ds)} className="btn text-[11px]" data-testid={`ds-dup-${ds.id}`} title="复制为副本（密码需重新填写）">
                  复制
                </button>
                <button onClick={() => confirmDelete(ds)} className="btn btn-danger text-[11px]">
                  删除
                </button>
              </div>
            </div>
          ))}
        </Stagger>
      )}

      {/* 新增 / 编辑表单弹窗 */}
      {showForm && (
        <Modal title={editing ? `编辑数据源「${editing.name}」` : '新增数据源'} width={560} onClose={closeForm}>
          <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
            <input autoFocus className="input sm:col-span-2" placeholder="名称（必填）" value={form.name} onChange={(e) => set('name', e.target.value)} required />
            <Select
              value={form.db_type}
              options={['mysql', 'postgresql', 'sqlite', 'mssql']}
              optionLabels={DB_LABELS}
              onChange={(v) => {
                // Run40-D：切到 SQL Server 时若端口还是其它方言默认值，自动换成 1433（用户手填值不动）。
                // 注意必须单次 setForm：两次 set 会用同一份旧 form 闭包互相覆盖（db_type 被重置回旧值）。
                const nextPort = v === 'mssql' && (form.port === 3306 || form.port === 5432 || form.port === 0) ? 1433 : form.port
                setForm({ ...form, db_type: v, port: nextPort })
              }}
              searchable={false}
            />
            <TagInput value={form.tags || []} onChange={(tags) => set('tags', tags)} />
            {/* Run40-E 脱敏字段：敏感字段名（精确列名或 glob），输出层统一打码 */}
            <div className="sm:col-span-2" data-testid="ds-mask-fields">
              <label className="mb-1 block text-[12px] text-[var(--text-2)]">脱敏字段</label>
              <TagInput
                value={form.mask_fields || []}
                onChange={(v) => set('mask_fields', v)}
                placeholder="phone*/id_card/email（回车添加，支持 * 通配）"
              />
              <p className="mt-1 text-[11px] leading-relaxed text-[var(--text-3)]">
                查询结果中这些字段将在输出层打码（手机号 / 身份证 / 邮箱按模式脱敏，其余整值打码），
                分享、开放端口与 CSV 导出同样生效；计算链（join 键 / 转换）仍使用原始值。
              </p>
            </div>
            {form.db_type === 'sqlite' ? (
              <input className="input sm:col-span-2" placeholder="SQLite 文件路径（容器内）" value={form.options?.path || ''} onChange={(e) => setOption('path', e.target.value)} />
            ) : (
              <>
                <input className="input" placeholder="主机" value={form.host} onChange={(e) => set('host', e.target.value)} />
                <input className="input" placeholder="端口" type="number" value={form.port} onChange={(e) => set('port', Number(e.target.value))} />
                <input className="input" placeholder="数据库名" value={form.database} onChange={(e) => set('database', e.target.value)} />
                <input className="input" placeholder="用户名" value={form.username} onChange={(e) => set('username', e.target.value)} />
                <div className="relative sm:col-span-2">
                  <input
                    className="input pr-9"
                    placeholder={editing ? '密码（留空则保持原密码不变）' : '密码（加密存储）'}
                    type={showPwd ? 'text' : 'password'}
                    value={form.password}
                    onChange={(e) => set('password', e.target.value)}
                  />
                  <button
                    type="button"
                    onClick={() => setShowPwd(!showPwd)}
                    title={showPwd ? '隐藏密码' : '显示密码'}
                    aria-label={showPwd ? '隐藏密码' : '显示密码'}
                    className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-1 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-2)] active:scale-90"
                  >
                    {showPwd ? (
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                        <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24" />
                        <line x1="1" y1="1" x2="23" y2="23" />
                      </svg>
                    ) : (
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                        <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
                        <circle cx="12" cy="12" r="3" />
                      </svg>
                    )}
                  </button>
                </div>
              </>
            )}
            {/* Run39-E 高级：连接超时（秒）——留空 = 默认 10s；新增/编辑均生效 */}
            <div className="sm:col-span-2">
              <button
                type="button"
                data-testid="ds-advanced-toggle"
                aria-expanded={showAdvanced}
                onClick={() => setShowAdvanced(!showAdvanced)}
                className="flex w-full items-center justify-between rounded-lg border border-[var(--border)] px-3 py-2 text-[12px] font-medium text-[var(--text-2)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
              >
                <span>高级</span>
                <svg
                  width="12"
                  height="12"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className={`transition-transform duration-200 ${showAdvanced ? 'rotate-180' : ''}`}
                >
                  <polyline points="6 9 12 15 18 9" />
                </svg>
              </button>
              {showAdvanced && (
                <div data-testid="ds-advanced-panel" className="mt-2 rounded-lg border border-[var(--border)] bg-[var(--bg-card)] p-3">
                  {/* Run43-A SSL/TLS：仅网络型数据源（sqlite 本地文件不渲染） */}
                  {form.db_type !== 'sqlite' && (
                    <div className="mb-3" data-testid="ds-ssl-block">
                      <label className="mb-1.5 block text-[12px] text-[var(--text-2)]">SSL 模式</label>
                      <Select
                        value={form.options?.ssl_mode ?? 'none'}
                        options={['none', 'require', 'verify-ca']}
                        optionLabels={{ none: '不加密', require: '必须加密', 'verify-ca': '校验 CA' }}
                        onChange={(v) => setOption('ssl_mode', v)}
                        searchable={false}
                      />
                      {form.options?.ssl_mode === 'verify-ca' && (
                        <input
                          className="input mt-2"
                          data-testid="ds-ssl-ca"
                          placeholder="/etc/ssl/ca.pem（服务端/容器内可读路径）"
                          value={form.options?.ssl_ca ?? ''}
                          onChange={(e) => setOption('ssl_ca', e.target.value)}
                        />
                      )}
                      <p className="mt-1 text-[11px] leading-relaxed text-[var(--text-3)]">
                        企业库强制 TLS 时选「必须加密」；自签 CA 选「校验 CA」并填写证书路径
                        ——路径须为后端所在容器/服务器上可读（Docker 部署挂载见 docs/build-docker.md）。
                      </p>
                    </div>
                  )}
                  <label className="mb-1.5 block text-[12px] text-[var(--text-2)]">连接超时（秒，留空默认）</label>
                  <input
                    type="number"
                    min={1}
                    max={300}
                    data-testid="ds-connect-timeout"
                    className="input"
                    placeholder="默认 10 秒"
                    value={form.options?.connect_timeout ?? ''}
                    onChange={(e) => {
                      const v = e.target.value
                      if (v === '') {
                        const opts = { ...(form.options || {}) }
                        delete opts.connect_timeout
                        set('options', opts)
                      } else {
                        setOption('connect_timeout', Number(v))
                      }
                    }}
                  />
                  <p className="mt-1 text-[11px] text-[var(--text-3)]">仅网络型数据源（MySQL / PostgreSQL / SQL Server）生效；超时后连接直接失败，不再无限等待。</p>
                </div>
              )}
            </div>
            {editing && (
              <div className="text-[11px] text-[var(--text-3)] sm:col-span-2">提示：修改连接信息后，引用该数据源的流程可能受影响，请保存后重新测试连接。</div>
            )}
            <div className="flex justify-end gap-2 sm:col-span-2">
              <button type="button" onClick={closeForm} className="btn">
                取消
              </button>
              <button type="submit" className="btn btn-primary">
                保存
              </button>
            </div>
          </form>
        </Modal>
      )}

      {/* M3 手机页头「更多」菜单：导入 / 导出 / 全部测试（桌面仍为顶栏平铺按钮） */}
      {isMobile && (
        <ActionSheet
          open={moreOpen}
          title="数据源操作"
          onClose={() => setMoreOpen(false)}
          actions={[
            { label: batchTesting ? '测试中…' : '全部测试', disabled: batchTesting || testingIds.size > 0 || items.length === 0, onSelect: testAll },
            { label: '导出定义 JSON', onSelect: doExportDatasources },
            { label: '导入定义 JSON', onSelect: () => importFileRef.current?.click() },
          ]}
        />
      )}

      {/* 删除确认：列出引用该数据源的流程（B3），无引用保持现状文案 */}
      {deleting && (
        <ConfirmDialog
          title="删除数据源"
          message={
            refsLoading ? (
              <div className="py-2">
                <div className="mb-2 text-xs text-[var(--text-3)]">正在查询引用该数据源的流程…</div>
                <TableSkeleton rows={2} cols={3} />
              </div>
            ) : refs && refs.total > 0 ? (
              <div>
                <div>
                  删除数据源「{deleting.name}」？以下 {refs.total} 个流程的查询节点引用了它，
                  删除后将无法运行：
                </div>
                <ul className="mt-2 max-h-40 space-y-1 overflow-y-auto">
                  {refs.flows.map((f) => (
                    <li
                      key={f.id}
                      className="code-chip block truncate rounded-md border border-[var(--border)] px-2 py-1 font-mono text-[12px] text-[var(--text-danger)]"
                    >
                      #{f.id} {f.name}
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              `删除数据源「${deleting.name}」？引用它的流程查询节点将无法运行。`
            )
          }
          confirmText="删除"
          danger
          onConfirm={() => remove(deleting)}
          onClose={() => {
            setDeleting(null)
            setRefs(null)
          }}
        />
      )}

      {/* Run24-D 批量删除确认（复用后端 batch-delete：越权/不存在跳过，{deleted, skipped} 精确反馈） */}
      {batchDeleteOpen && (
        <ConfirmDialog
          title={`批量删除 ${visibleSelected.length} 个数据源`}
          message={`确定删除选中的 ${visibleSelected.length} 个数据源？引用它们的流程查询节点将无法运行，此操作不可撤销。`}
          confirmText="批量删除"
          danger
          onConfirm={batchRemove}
          onClose={() => setBatchDeleteOpen(false)}
        />
      )}

      {/* Run58-A：导入文件选择（隐藏 input，与「导入」按钮共用同一 ref；选择后解析确认再提交） */}
      <input
        ref={importFileRef}
        type="file"
        accept=".json,application/json"
        className="hidden"
        data-testid="ds-import-input"
        onChange={onImportFileSelected}
      />

      {/* Run58-A：导入确认弹窗——显示将新建 N 条 + 密码/后缀说明 → 提交导入 → toast 汇总 + 刷新 */}
      {importPreview && (
        <ConfirmDialog
          title={`导入数据源定义 · 将新建 ${importPreview.count} 条`}
          message={`将从 datasources.json 新建 ${importPreview.count} 条数据源定义：连接参数（类型/主机/端口/库名/用户名/标签/高级选项）随包迁移，名称冲突自动加「（导入）」后缀，非法条目将跳过。密码不随包迁移——导入后需在连接配置中重新填写再测试。`}
          confirmText="导入"
          onConfirm={doImportDatasources}
          onClose={() => {
            if (!importBusy) setImportPreview(null)
          }}
        />
      )}

      {/* Run31-F 复制数据源：确认弹窗（可改名）→ 调用端点 → 列表刷新 + toast + 成功面板「一键跳转编辑」 */}
      {dupSource && (
        <Modal title={`复制数据源「${dupSource.name}」`} width={440} onClose={closeDuplicate}>
          {dupDone ? (
            <div data-testid="ds-dup-done" className="flex flex-col items-center gap-3 py-4 text-center">
              <span className="flex h-10 w-10 items-center justify-center rounded-full bg-[color-mix(in_srgb,var(--ok)_15%,transparent)]">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="var(--ok)" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                  <polyline points="20 6 9 17 4 12" />
                </svg>
              </span>
              <div className="text-[14px] font-semibold text-[var(--text)]">已复制为「{dupDone.name}」</div>
              <div className="text-[12px] leading-relaxed text-[var(--text-2)]">
                连接配置已完整复制，但<strong className="text-[var(--text-danger)]">密码未复制</strong>——如需连接，请重新填写密码（密钥/凭据类字段同理）。
              </div>
              <div className="mt-2 flex gap-2">
                <button onClick={closeDuplicate} className="btn">
                  留在列表
                </button>
                <button onClick={dupJumpToEdit} data-testid="ds-dup-edit" className="btn btn-primary">
                  去编辑新数据源（填写密码）
                </button>
              </div>
            </div>
          ) : (
            <div className="space-y-3">
              <div className="text-[12px] leading-relaxed text-[var(--text-2)]">
                将复制「{dupSource.name}」的全部连接配置（类型 / 主机 / 端口 / 库名 / 用户名 / 标签）。
                密码与密钥<strong className="text-[var(--text-danger)]">不会复制</strong>，复制后需重新填写。
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-[var(--text-3)]">新名称</label>
                <input
                  autoFocus
                  data-testid="ds-dup-name"
                  className="input"
                  value={dupName}
                  onChange={(e) => setDupName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      doDuplicate()
                    }
                  }}
                />
              </div>
              <div className="flex justify-end gap-2 pt-1">
                <button onClick={closeDuplicate} className="btn" disabled={dupBusy}>
                  取消
                </button>
                <button onClick={doDuplicate} data-testid="ds-dup-confirm" className="btn btn-primary" disabled={dupBusy}>
                  {dupBusy ? '复制中…' : '复制'}
                </button>
              </div>
            </div>
          )}
        </Modal>
      )}

      {/* W1：浏览表结构：表列表（表名 + 行数）→ 展开列结构（列名/类型/可空）；表名/列名一键复制；失败态展示后端 detail */}
      {browsing && (
        <Modal title={`浏览表结构：${browsing.name}`} width={560} onClose={() => setBrowsing(null)}>
          {tablesLoading ? (
            <TableSkeleton rows={4} cols={3} />
          ) : tablesError ? (
            <div
              data-testid="browse-error"
              className="flex items-start gap-2 rounded-md border border-[rgba(239,68,68,0.35)] bg-[rgba(239,68,68,0.08)] px-3 py-2.5"
            >
              <svg
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                className="mt-0.5 shrink-0 text-[var(--text-danger)]"
              >
                <path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
                <line x1="12" y1="9" x2="12" y2="13" />
                <line x1="12" y1="17" x2="12.01" y2="17" />
              </svg>
              <div className="min-w-0">
                <div className="text-[12px] font-medium text-[var(--text-danger)]">表结构加载失败</div>
                <div className="mt-0.5 break-all font-mono text-[11px] leading-relaxed text-[var(--text-danger)]">{tablesError}</div>
              </div>
            </div>
          ) : tables && tables.length === 0 ? (
            <EmptyState bare title="该数据源没有表" description="建表后可在这里浏览表结构与列信息。" />
          ) : (
            <>
              {/* Run51-A：浏览弹窗搜索框（≥1 字即时过滤；Esc / 清空按钮复原） */}
              <div className="relative mb-2">
                <svg
                  aria-hidden="true"
                  className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
                  width="12"
                  height="12"
                  viewBox="0 0 16 16"
                  fill="none"
                >
                  <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.5" />
                  <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
                <input
                  data-testid="browse-search-input"
                  className={`input w-full pl-7 ${browseSearch ? 'pr-7' : ''}`}
                  placeholder="搜索表名 / 字段…"
                  value={browseSearch}
                  onChange={(e) => setBrowseSearch(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Escape') {
                      e.stopPropagation() // Run51-A：输入中 Esc 只清空搜索，不触发弹窗关闭
                      setBrowseSearch('')
                    }
                  }}
                />
                {browseSearch && (
                  <button
                    type="button"
                    data-testid="browse-search-clear"
                    onClick={() => setBrowseSearch('')}
                    title="清空搜索"
                    aria-label="清空搜索"
                    className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                  >
                    <svg width="9" height="9" viewBox="0 0 9 9" fill="none">
                      <path d="M2 2L7 7M7 2L2 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                    </svg>
                  </button>
                )}
              </div>
              {filteredBrowseTables.length === 0 ? (
                <EmptyState
                  bare
                  dataTestId="browse-search-empty"
                  title="没有找到匹配的表"
                  description={`没有表名或字段包含「${browseSearch.trim()}」，换个关键词试试。`}
                  action={
                    <button type="button" className="btn" onClick={() => setBrowseSearch('')}>
                      清空搜索
                    </button>
                  }
                />
              ) : (
                <div data-testid="browse-tables" className="space-y-1.5">
                  {filteredBrowseTables.map((t) => {
                const open = expandedTables.has(t.name)
                const tKey = `table:${t.name}`
                return (
                  <div key={t.name} data-testid={`browse-table-${t.name}`} className="overflow-hidden rounded-md border border-[var(--border)] bg-[var(--bg-card)]">
                    <div className="flex items-center gap-2 px-2.5 py-2">
                      <button
                        onClick={() => toggleTable(t.name)}
                        title={open ? '收起列结构' : '展开列结构'}
                        className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                      >
                        <svg
                          width="10"
                          height="10"
                          viewBox="0 0 24 24"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="2.5"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          className={`shrink-0 text-[var(--text-3)] transition-transform ${open ? 'rotate-90' : ''}`}
                        >
                          <polyline points="9 18 15 12 9 6" />
                        </svg>
                        <span className="truncate font-mono text-[12px] font-medium text-[var(--text)]">{t.name}</span>
                        <span className="shrink-0 text-[10px] text-[var(--text-3)]">{t.row_count ?? '-'} 行</span>
                      </button>
                      <button
                        onClick={() => openPreview(t.name)}
                        data-testid={`preview-${t.name}`}
                        title="预览前 50 行数据"
                        aria-label={`预览表 ${t.name} 数据`}
                        className="shrink-0 rounded px-1.5 py-0.5 text-[10px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-info)]"
                      >
                        预览
                      </button>
                      <button
                        onClick={() => copyName(tKey, t.name)}
                        title={`复制表名 ${t.name}`}
                        aria-label={`复制表名 ${t.name}`}
                        className="shrink-0 rounded p-1 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-2)]"
                      >
                        {copiedKey === tKey ? <IconCheck className="ds-check text-[var(--text-ok)]" /> : <IconCopy />}
                      </button>
                    </div>
                    {open && (
                      <div className="border-t border-[var(--border)]">
                        <div className="grid grid-cols-[minmax(0,1fr)_110px_44px_28px] items-center gap-2 bg-[var(--bg-inset)] px-2.5 py-1 text-[10px] text-[var(--text-3)]">
                          <span>列名</span>
                          <span className="truncate">类型</span>
                          <span className="text-center">可空</span>
                          <span />
                        </div>
                        {browseVisibleCols(t).map((c) => {
                          const cKey = `col:${t.name}.${c.name}`
                          const masked = maskHits(c.name, browseMaskFields)
                          return (
                            <div
                              key={c.name}
                              className="grid grid-cols-[minmax(0,1fr)_110px_44px_28px] items-center gap-2 border-t border-[var(--border)] px-2.5 py-1.5"
                            >
                              <span className="flex min-w-0 items-center gap-1">
                                <span className="truncate font-mono text-[11px] text-[var(--text)]">{c.name}</span>
                                {masked && (
                                  <span title={`已脱敏（命中 ${browseMaskFields.join('、')}）`} className="shrink-0 text-[var(--text-warn)]">
                                    <LockIcon className="!h-2.5 !w-2.5" />
                                  </span>
                                )}
                              </span>
                              <span className="truncate font-mono text-[10px] text-[var(--text-2)]">{c.type}</span>
                              <span className={`text-center text-[10px] ${c.nullable ? 'text-[var(--text-3)]' : 'text-[var(--text-2)]'}`}>
                                {c.nullable ? '可空' : '非空'}
                              </span>
                              <button
                                onClick={() => copyName(cKey, c.name)}
                                title={`复制列名 ${c.name}`}
                                aria-label={`复制列名 ${c.name}`}
                                className="shrink-0 rounded p-1 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-2)]"
                              >
                                {copiedKey === cKey ? <IconCheck className="ds-check text-[var(--text-ok)]" /> : <IconCopy />}
                              </button>
                            </div>
                          )
                        })}
                      </div>
                    )}
                  </div>
                  )
                })}
                </div>
              )}

            {/* Run52-B：表数据预览——浏览弹窗下方嵌入预览区；列头 + 前 limit 行表格；
                空表「表为空」空态；超宽列截断 + title 提示；右上「共 N 行」+ 关闭；
                预览区打开时点其他表的预览按钮直接切换内容
                Run53-D：顶部搜索框（≥1 字防抖 300ms 后 SQL 层全列 LIKE 过滤；
                Esc/× 清空复原；无结果空态「清除搜索」；仅作用于当前表，切换表清空）；
                「加载更多」50 → 200 → 500 逐档（到 500 隐藏；搜索中禁用防语义混乱） */}
            {previewFor && (
              <div className="mt-3 border-t border-[var(--border)] pt-3" data-testid="preview-section">
                <div className="mb-2 flex items-center justify-between">
                  <span className="truncate font-mono text-[12px] font-semibold text-[var(--text)]">预览数据：{previewFor}</span>
                  <button
                    type="button"
                    data-testid="preview-close"
                    onClick={() => {
                      setPreviewFor(null)
                      setPreviewCtx(null) // Run55-A：关闭预览同时收起右键菜单
                    }}
                    className="shrink-0 rounded px-2 py-0.5 text-[11px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                  >
                    关闭
                  </button>
                </div>
                {/* Run53-D：预览搜索框——≥1 字生效（防抖 300ms）；Esc / × 清空复原 */}
                <div className="relative mb-2">
                  <svg
                    aria-hidden="true"
                    className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
                    width="12"
                    height="12"
                    viewBox="0 0 16 16"
                    fill="none"
                  >
                    <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.5" />
                    <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                  </svg>
                  <input
                    data-testid="preview-search-input"
                    className={`input w-full pl-7 ${previewKeyword ? 'pr-7' : ''}`}
                    placeholder="搜索表内数据（全列关键词匹配）…"
                    value={previewKeyword}
                    onChange={(e) => setPreviewKeyword(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Escape') {
                        e.stopPropagation() // 输入中 Esc 只清空搜索，不触发弹窗关闭
                        setPreviewKeyword('')
                      }
                    }}
                  />
                  {previewKeyword && (
                    <button
                      type="button"
                      data-testid="preview-search-clear"
                      onClick={() => setPreviewKeyword('')}
                      title="清空搜索"
                      aria-label="清空搜索"
                      className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                    >
                      <svg width="9" height="9" viewBox="0 0 9 9" fill="none">
                        <path d="M2 2L7 7M7 2L2 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                      </svg>
                    </button>
                  )}
                </div>
                {previewLoading && !previewData && !previewMoreLoading ? (
                  <TableSkeleton rows={4} cols={4} />
                ) : previewError ? (
                  <div
                    data-testid="preview-error"
                    className="flex items-start gap-2 rounded-md border border-[rgba(239,68,68,0.35)] bg-[rgba(239,68,68,0.08)] px-3 py-2.5"
                  >
                    <svg
                      width="14"
                      height="14"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      className="mt-0.5 shrink-0 text-[var(--text-danger)]"
                    >
                      <path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
                      <line x1="12" y1="9" x2="12" y2="13" />
                      <line x1="12" y1="17" x2="12.01" y2="17" />
                    </svg>
                    <div className="min-w-0">
                      <div className="text-[12px] font-medium text-[var(--text-danger)]">数据预览失败</div>
                      <div className="mt-0.5 break-all font-mono text-[11px] leading-relaxed text-[var(--text-danger)]">{previewError}</div>
                    </div>
                  </div>
                ) : previewData ? (
                  <div>
                    <div className="mb-2 flex items-center justify-between">
                      <span data-testid="preview-total" className="text-[11px] text-[var(--text-3)]">
                        {debouncedPreviewKeyword.trim()
                          ? `匹配 ${previewData.total ?? '-'} 行 · 前 ${previewData.rows.length} 行`
                          : `共 ${previewData.total ?? '-'} 行 · 前 ${previewData.rows.length} 行`}
                      </span>
                      {/* Run55-A：导出 CSV——所见即所导（当前搜索+排序后的 previewSortedRows）；无数据禁用 */}
                      <button
                        type="button"
                        data-testid="preview-export-csv"
                        disabled={previewData.rows.length === 0}
                        onClick={exportPreviewCsv}
                        title={
                          previewData.rows.length === 0
                            ? '没有可导出的数据'
                            : '导出当前筛选排序后的数据为 CSV（UTF-8 BOM，Excel 可直接打开）'
                        }
                        className="btn btn-ghost px-2.5 py-0.5 text-[11px]"
                      >
                        <svg
                          width="11"
                          height="11"
                          viewBox="0 0 16 16"
                          fill="none"
                          aria-hidden="true"
                          className="shrink-0 opacity-70"
                        >
                          <path d="M8 2v8M4.5 6.5 8 10l3.5-3.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                          <path d="M2.5 13.5h11" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                        </svg>
                        导出 CSV
                      </button>
                    </div>
                    {previewData.rows.length === 0 ? (
                      debouncedPreviewKeyword.trim() ? (
                        /* Run53-D：搜索无结果空态——「清除搜索」一键复原 */
                        <EmptyState
                          bare
                          dataTestId="preview-search-empty"
                          title="没有匹配的数据"
                          description={`这张表里没有行包含「${debouncedPreviewKeyword.trim()}」，换个关键词试试。`}
                          action={
                            <button type="button" data-testid="preview-search-reset" className="btn" onClick={() => setPreviewKeyword('')}>
                              清除搜索
                            </button>
                          }
                        />
                      ) : (
                        <EmptyState bare title="表为空" description="这张表里还没有数据。" />
                      )
                    ) : (
                      <div className="overflow-x-auto rounded-md border border-[var(--border)]">
                        <table data-testid="preview-table" className="tbl !text-[10px]">
                          <thead>
                            <tr>
                              {previewData.columns.map((c, ci) => {
                                const active = previewSort?.key === ci
                                const dir = active ? previewSort!.dir : null
                                return (
                                  <th key={c.name} className="align-bottom">
                                    {/* Run54-C：列头排序——点击 升序→降序→取消 三态循环，▲/▼ 指示（仿 ResultTable） */}
                                    <button
                                      type="button"
                                      data-testid={`preview-sort-${c.name}`}
                                      onClick={() => onPreviewSortToggle(ci)}
                                      aria-label={`按${c.name}排序${active ? `，当前${dir === 'asc' ? '升序' : '降序'}` : ''}`}
                                      title={
                                        !active
                                          ? `按${c.name}排序`
                                          : dir === 'asc'
                                            ? `按${c.name}排序（当前升序，再次点击降序）`
                                            : `按${c.name}排序（当前降序，再次点击取消）`
                                      }
                                      className={`flex w-full cursor-pointer select-none items-center gap-1 transition-colors ${
                                        active ? 'text-[var(--text-2)]' : 'hover:text-[var(--text-2)]'
                                      }`}
                                    >
                                      <span className="block truncate font-mono">{c.name}</span>
                                      {active && (
                                        <span
                                          aria-label={`排序指示：按${c.name}${dir === 'asc' ? '升序' : '降序'}`}
                                          className="text-[9px] leading-none text-[var(--accent)]"
                                        >
                                          {dir === 'asc' ? '▲' : '▼'}
                                        </span>
                                      )}
                                    </button>
                                    <span className="block truncate font-normal text-[9px] text-[var(--text-3)]">{c.type}</span>
                                  </th>
                                )
                              })}
                            </tr>
                          </thead>
                          <tbody>
                            {previewSortedRows.map((row, i) => (
                              <tr key={i}>
                                {row.map((v, j) => {
                                  const s = v === null || v === undefined ? '' : String(v)
                                  return (
                                    <td
                                      key={previewData.columns[j]?.name ?? j}
                                      title={s}
                                      className="max-w-[140px] truncate font-mono"
                                      /* Run55-A：单元格右键菜单（复制单元格值 / 复制整行 TSV）；仅 td 命中弹出 */
                                      onContextMenu={(e) => openPreviewCtx(e, row, j)}
                                    >
                                      {s}
                                    </td>
                                  )
                                })}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                    {/* Run53-D：「加载更多」——50 → 200 → 500 逐档；到 500 隐藏；搜索中/加载中禁用 */}
                    {!previewKeyword.trim() &&
                      previewLimit < 500 &&
                      previewData.total !== null &&
                      previewData.total !== undefined &&
                      previewData.rows.length < previewData.total && (
                        <div className="mt-2 flex justify-center">
                          <button
                            type="button"
                            data-testid="preview-load-more"
                            disabled={previewMoreLoading}
                            onClick={loadMorePreview}
                            className="btn btn-ghost px-3 py-1 text-[11px]"
                          >
                            {previewMoreLoading ? '加载中…' : `加载更多（当前 ${previewLimit} 行 → ${previewLimit < 200 ? 200 : 500} 行）`}
                          </button>
                        </div>
                      )}
                  </div>
                ) : (
                  <TableSkeleton rows={4} cols={4} />
                )}
              </div>
            )}
            {/* Run55-A 预览单元格右键菜单：自绘轻量（仿 ResultTable ds-pop 风格），createPortal 到 body
             * 避免被浏览弹窗 overflow 容器裁剪；z-[120] 高于弹窗与 Toast。仅 td 上右键弹出，
             * 空白区（表格外）右键不弹（浏览器默认菜单）。 */}
            {previewCtx && previewData && previewData.rows.length > 0 && (
              createPortal(
                <div
                  ref={previewMenuRef}
                  data-testid="preview-ctx-menu"
                  className="ds-pop fixed z-[120] w-48 overflow-hidden rounded-xl border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_92%,transparent)] py-1 shadow-[0_16px_48px_rgba(0,0,0,0.6),0_2px_8px_rgba(0,0,0,0.4),inset_0_1px_0_rgba(255,255,255,0.05)] backdrop-blur-xl"
                  style={{
                    left: Math.min(previewCtx.x, (window.innerWidth || 1200) - 184 - 8),
                    top: Math.min(previewCtx.y, (window.innerHeight || 800) - 96),
                  }}
                  onClick={(e) => e.stopPropagation()}
                  onContextMenu={(e) => e.stopPropagation()}
                >
                  <button
                    type="button"
                    data-testid="preview-menu-copy-cell"
                    onClick={previewCopyCell}
                    className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
                  >
                    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                      <path d="M5 5h9v9H5z M2 11V2h9" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                    </svg>
                    复制单元格
                    {(previewCtx.row?.[previewCtx.col] === null || previewCtx.row?.[previewCtx.col] === undefined) && (
                      <span className="ml-auto text-[var(--text-3)]">（空）</span>
                    )}
                  </button>
                  <button
                    type="button"
                    data-testid="preview-menu-copy-row"
                    onClick={previewCopyRow}
                    className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
                  >
                    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                      <path d="M2 3h12v10H2z M2 6.5h12 M2 10h12 M6 3v10" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                    </svg>
                    复制整行（制表符）
                  </button>
                </div>,
                document.body
              )
            )}
            </>
          )}
        </Modal>
      )}

      {/* Run42-D：测试历史弹窗——每次测试的时间/成败色点/失败错误摘要；空态引导；历史只增不删随删除级联清理 */}
      {historyFor && (
        <Modal title={`测试历史：${historyFor.name}`} width={560} onClose={() => setHistoryFor(null)}>
          {historyLoading ? (
            <TableSkeleton rows={4} cols={3} />
          ) : historyError ? (
            <div
              data-testid="ds-test-history-error"
              className="flex items-start gap-2 rounded-md border border-[rgba(239,68,68,0.35)] bg-[rgba(239,68,68,0.08)] px-3 py-2.5"
            >
              <svg
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                className="mt-0.5 shrink-0 text-[var(--text-danger)]"
              >
                <path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
                <line x1="12" y1="9" x2="12" y2="13" />
                <line x1="12" y1="17" x2="12.01" y2="17" />
              </svg>
              <div className="min-w-0">
                <div className="text-[12px] font-medium text-[var(--text-danger)]">测试历史加载失败</div>
                <div className="mt-0.5 break-all font-mono text-[11px] leading-relaxed text-[var(--text-danger)]">{historyError}</div>
              </div>
            </div>
          ) : historyLogs && historyLogs.length === 0 ? (
            <EmptyState
              bare
              dataTestId="ds-test-history-empty"
              title="还没有测试记录"
              description="点击「测试连接」后，每次测试成功 / 失败都会记录在这里，运维可追溯最近 20 次。"
            />
          ) : (
            <div data-testid="ds-test-history-list" className="space-y-1.5">
              {(historyLogs ?? []).map((log) => (
                <div
                  key={log.id}
                  data-testid={`ds-testlog-${log.id}`}
                  data-state={log.ok ? 'ok' : 'fail'}
                  className={`rounded-md border px-2.5 py-2 ${
                    log.ok
                      ? 'border-[var(--border)] bg-[var(--bg-card)]'
                      : 'border-[rgba(239,68,68,0.35)] bg-[rgba(239,68,68,0.06)]'
                  }`}
                >
                  <div className="flex items-center gap-2">
                    <span className={`h-2 w-2 shrink-0 rounded-full ${log.ok ? 'bg-[var(--ok)]' : 'bg-[var(--danger)]'}`} />
                    <span className={`text-[11px] font-medium ${log.ok ? 'text-[var(--text-ok)]' : 'text-[var(--text-danger)]'}`}>
                      {log.ok ? '成功' : '失败'}
                    </span>
                    <span className="ml-auto shrink-0 text-[11px] text-[var(--text-2)]">{log.tested_at ? fmtTime(log.tested_at) : '—'}</span>
                  </div>
                  {!log.ok && log.detail && (
                    <div className="mt-1 break-all font-mono text-[11px] leading-relaxed text-[var(--text-danger)]">{log.detail}</div>
                  )}
                  {log.ip && <div className="mt-1 text-[10px] text-[var(--text-3)]">来源 IP：{log.ip}</div>}
                </div>
              ))}
              <div className="pt-1 text-center text-[10px] text-[var(--text-3)]">
                最近 {historyLogs?.length ?? 0} 次 · 历史只增不删，随数据源删除一并清理
              </div>
            </div>
          )}
        </Modal>
      )}
    </div>
  )
}
