import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { ApiError, clearToken, flowApi, meApi, openApiUrl } from '../api/client'
import { ActionSheet } from '../components/ActionSheet'
import { BatchActionBar } from '../components/BatchActionBar'
import { CardGrid } from '../components/CardGrid'
import EmptyState from '../components/EmptyState'
import FlowStatsDrawer from '../components/FlowStatsDrawer'
import { MobilePageHeader } from '../components/MobilePageHeader'
import ShareDialog from '../components/ShareDialog'
import SharesDialog from '../components/SharesDialog'
import { LoadError } from '../components/Skeleton'
import VersionHistoryModal from '../components/VersionHistoryModal'
import { ConfirmDialog, Menu, Modal, Segmented } from '../components/ui'
import { copyText } from '../lib/clipboard'
import { flowSummary, formatTime } from '../lib/format'
import { useMediaQuery } from '../lib/mobile'
import { parseServerTime } from '../lib/time'
import { Skeleton, Stagger, useCountUp } from '../lib/motion'
import { getFlowsView, getPageSize, setFlowsView, type FlowsViewPref } from '../lib/prefs'
import { toast } from '../lib/toast'
import { bindTemplateDatasource, getTemplate } from '../lib/templates'
import { getAllTemplates } from '../lib/myTemplates'
import TemplatePickerModal from '../components/TemplatePickerModal'
import type { TemplatePick } from '../components/TemplatePickerModal'
import type { Flow, FlowDSL, ImportPreview } from '../types'

/** 新建流程模板：空白（带开始节点）/ 查询→过滤→输出骨架 / 常量→输出演示 */
const CREATE_TEMPLATES = [
  { key: 'blank', label: '空白（带开始节点）', hint: '从零开始编排' },
  { key: 'query-filter-output', label: '查询 → 过滤 → 输出', hint: '数据查询骨架' },
  { key: 'constant-output', label: '常量数据演示', hint: '无需数据源，立即试跑' },
] as const
type CreateTemplate = (typeof CREATE_TEMPLATES)[number]['key']

function templateDsl(key: CreateTemplate): FlowDSL {
  // 骨架类模板复用模板库（单一数据源，避免两处维护漂移）
  if (key === 'query-filter-output' || key === 'constant-output') {
    const tpl = getTemplate(key)
    if (tpl) return bindTemplateDatasource(tpl, null)
  }
  // 空白：自动带「开始」节点（Coze/Dify 新建 workflow 都自带开始节点）
  return {
    nodes: [{ id: 'n1', type: 'start', label: '开始', config: { params: [] } }],
    edges: [],
  }
}

/** 流程列表项 = Flow 去掉 owner_id（复用 types.ts 单一类型，防字段漂移） */
type FlowItem = Omit<Flow, 'owner_id'>

/** N3：最近运行状态徽标颜色——ok 绿 / error 红 / rate_limited 黄 / cancelled 灰 / 未知灰 */
function runDotClass(status: string | null | undefined): string {
  if (status === 'ok') return 'bg-[var(--ok)]'
  if (status === 'error') return 'bg-[var(--danger)]'
  if (status === 'rate_limited') return 'bg-[var(--warn)]'
  return 'bg-[var(--text-3)]'
}

/** N3：最近运行状态文案（与 MonitorPage 状态命名一致） */
function runStatusLabel(status: string | null | undefined): string {
  if (status === 'ok') return '成功'
  if (status === 'error') return '失败'
  if (status === 'rate_limited') return '限流'
  if (status === 'cancelled') return '已取消'
  return status || '未知'
}

type Filter = 'all' | 'published' | 'draft' | 'archived' | 'trash'

/* ---------- Run56-B：上次运行状态筛选（全部 / 成功 ok / 失败 error / 限流 rate_limited / 已取消 cancelled / 从未运行 null） ---------- */
type RunFilter = 'all' | 'ok' | 'error' | 'rate_limited' | 'cancelled' | 'never'
const RUN_FILTERS: { value: RunFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'ok', label: '成功' },
  { value: 'error', label: '失败' },
  { value: 'rate_limited', label: '限流' },
  { value: 'cancelled', label: '已取消' },
  { value: 'never', label: '从未运行' },
]

/* ---------- Run35-E 流程列表排序（纯前端内存态，作用于搜索/筛选之后；三态循环 升序→降序→取消） ---------- */
type FlowSortKey = 'updated_at' | 'created_at' | 'name'
type FlowSortDir = 'asc' | 'desc'
type FlowSortState = { key: FlowSortKey; dir: FlowSortDir } | null
const FLOW_SORT_COLUMNS: { key: FlowSortKey; label: string }[] = [
  { key: 'updated_at', label: '最近编辑' },
  { key: 'created_at', label: '创建时间' },
  { key: 'name', label: '名称' },
]

/** 排序列取值：时间按时间戳（空值恒排最后）、名称按显示文本（zh-CN 字典序） */
const flowSortValue = (f: FlowItem, key: FlowSortKey): string | number | null => {
  switch (key) {
    case 'name':
      return f.name
    case 'updated_at':
      return f.updated_at ? (parseServerTime(f.updated_at)?.getTime() ?? null) : null
    case 'created_at':
      return f.created_at ? (parseServerTime(f.created_at)?.getTime() ?? null) : null
  }
}

/** 排序条按钮（Run25-D 数据源列表同款交互：点击 升序→降序→取消 循环；与星标置顶并存——两组内同维度排序） */
function FlowSortBar({ sort, onToggle }: { sort: FlowSortState; onToggle: (k: FlowSortKey) => void }) {
  return (
    <div data-testid="flows-sort-bar" className="mb-4 flex flex-wrap items-center gap-1.5">
      <span className="mr-1 text-[11px] text-[var(--text-3)]">排序</span>
      {FLOW_SORT_COLUMNS.map((col) => {
        const active = sort?.key === col.key
        const dir = active ? sort!.dir : null
        const sortLabel = active ? `，当前${dir === 'asc' ? '升序' : '降序'}` : ''
        return (
          <button
            key={col.key}
            type="button"
            data-testid={`flows-sort-${col.key}`}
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
              <span
                aria-label={`排序指示：按${col.label}${dir === 'asc' ? '升序' : '降序'}`}
                className="text-[9px] leading-none text-[var(--accent)]"
              >
                {dir === 'asc' ? '▲' : '▼'}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}


/** 流程卡片图标：统一品牌渐变（accent → violet）小方片 + 流程线框 */
function FlowCardIcon({ dimmed }: { dimmed?: boolean }) {
  return (
    <div
      aria-hidden="true"
      className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] bg-[linear-gradient(135deg,var(--accent)_0%,#8b5cf6_100%)] shadow-[0_2px_10px_rgba(59,130,246,0.35)] transition-opacity duration-200 ${
        dimmed ? 'opacity-50' : ''
      } motion-reduce:transition-none`}
    >
      <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
        <circle cx="4" cy="4" r="1.8" stroke="white" strokeWidth="1.4" />
        <rect x="9.4" y="2.6" width="4.6" height="3.4" rx="1.1" stroke="white" strokeWidth="1.3" />
        <path d="M5.8 4h3.6M4 5.8v4.4a1.8 1.8 0 001.8 1.8h3.6" stroke="white" strokeWidth="1.3" strokeLinecap="round" />
        <circle cx="9.4" cy="12" r="1.8" stroke="white" strokeWidth="1.4" />
      </svg>
    </div>
  )
}

/** 加载骨架屏（T3 <Skeleton> shimmer）：与新版卡片布局对齐 */
function FlowsGridSkeleton({ count = 6 }: { count?: number }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3" data-testid="skeleton" role="status" aria-busy="true" aria-label="加载中">
      {Array.from({ length: count }).map((_, i) => (
        <div key={i} className="card rounded-[14px]! p-4">
          <div className="flex items-start gap-3">
            <Skeleton w={36} h={36} r={10} />
            <div className="min-w-0 flex-1">
              <div className="flex items-center justify-between gap-2">
                <Skeleton w="62%" h={15} r={6} />
                <Skeleton w={46} h={18} r={9} />
              </div>
              <Skeleton w="100%" h={11} r={6} className="mt-2.5" />
              <Skeleton w="82%" h={11} r={6} className="mt-1.5" />
              <div className="mt-3 flex items-center justify-between border-t border-[var(--border)] pt-2.5">
                <Skeleton w={110} h={10} r={5} />
                <Skeleton w={56} h={10} r={5} />
              </div>
            </div>
          </div>
        </div>
      ))}
    </div>
  )
}

/** 列表视图骨架屏（Run27-C）：表格行 shimmer，列结构与列表视图对齐 */
function FlowsListSkeleton({ count = 5 }: { count?: number }) {
  return (
    <div className="card rounded-[14px]! p-0" data-testid="skeleton" role="status" aria-busy="true" aria-label="加载中">
      <table className="tbl">
        <thead>
          <tr>
            <th className="w-10" />
            <th>名称</th>
            <th>版本</th>
            <th>上次运行</th>
            <th>更新时间</th>
            <th className="w-40" />
          </tr>
        </thead>
        <tbody>
          {Array.from({ length: count }).map((_, i) => (
            <tr key={i}>
              <td>
                <Skeleton w={16} h={16} r={4} />
              </td>
              <td>
                <Skeleton w="55%" h={13} r={6} />
              </td>
              <td>
                <Skeleton w={40} h={13} r={6} />
              </td>
              <td>
                <Skeleton w={120} h={13} r={6} />
              </td>
              <td>
                <Skeleton w={90} h={13} r={6} />
              </td>
              <td>
                <div className="flex justify-end gap-2">
                  <Skeleton w={44} h={22} r={6} />
                  <Skeleton w={44} h={22} r={6} />
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default function FlowsPage() {
  const [flows, setFlows] = useState<FlowItem[]>([])
  const [error, setError] = useState('')
  /** D2：列表加载态 / 加载失败态（与操作类 error 分离，失败可一键重试） */
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [msg, setMsg] = useState('')
  const [creating, setCreating] = useState(false)
  const [pickerOpen, setPickerOpen] = useState(false)
  const [name, setName] = useState('')
  const [template, setTemplate] = useState<CreateTemplate>('blank')
  const [busy, setBusy] = useState(false)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<Filter>('all')
  /** Run35-E：流程列表排序（纯前端内存态；点击循环 升序→降序→取消，null=未排序恢复默认=星标置顶+原顺序） */
  const [sort, setSort] = useState<FlowSortState>(null)
  const onFlowSortToggle = (key: FlowSortKey) => {
    setSort((s) => {
      if (!s || s.key !== key) return { key, dir: 'asc' }
      if (s.dir === 'asc') return { key, dir: 'desc' }
      return null
    })
  }
  /** Run31-D：标签筛选（多选 AND）——流程须同时包含全部已选标签；「全部」清空 */
  const [tagFilter, setTagFilter] = useState<Set<string>>(new Set())
  const toggleTag = (t: string) =>
    setTagFilter((prev) => {
      const next = new Set(prev)
      if (next.has(t)) next.delete(t)
      else next.add(t)
      return next
    })
  /** Run56-B：上次运行状态筛选（与搜索/标签/排序/星标 AND 叠加；回收站视图忽略——行内不展示运行状态） */
  const [runFilter, setRunFilter] = useState<RunFilter>('all')
  /** Run27-C：流程列表视图（卡片网格 / 表格列表），localStorage datasail:flows_view 持久化（刷新保持） */
  const [view, setView] = useState<FlowsViewPref>(getFlowsView)
  const changeView = (v: FlowsViewPref) => {
    setView(v)
    setFlowsView(v)
  }
  /** K1：名称搜索 300ms 防抖——本地过滤（与 all/published/draft/archived 筛选叠加），
   * 输入即时回显、过滤用防抖值，避免大列表每键重算 */
  const [debouncedQuery, setDebouncedQuery] = useState('')
  useEffect(() => {
    const t = setTimeout(() => setDebouncedQuery(query), 300)
    return () => clearTimeout(t)
  }, [query])
  /** K1：多选批量管理——selected 为选中 id 集合（跨页保留）；有选中时批量工具栏出现，
   * 此时卡片点击切换为勾选（防批量操作途中误导航） */
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [batchDeleting, setBatchDeleting] = useState(false)
  const [batchBusy, setBatchBusy] = useState(false)
  /** Run34-D：批量打标签弹窗——pending chips（逗号/回车提交）+ 模式（添加/移除/覆盖） */
  const [batchTagOpen, setBatchTagOpen] = useState(false)
  const [batchTagInput, setBatchTagInput] = useState('')
  const [batchTagList, setBatchTagList] = useState<string[]>([])
  const [batchTagMode, setBatchTagMode] = useState<'add' | 'remove' | 'set'>('add')
  /** Run44-E：标签管理弹窗——全量标签清单（服务端聚合：管理员全量 / 普通用户自己的） */
  const [tagManageOpen, setTagManageOpen] = useState(false)
  const [allTags, setAllTags] = useState<{ tag: string; count: number }[]>([])
  const [tagManageBusy, setTagManageBusy] = useState(false)
  /** Run44-E：行内重命名态——正在重命名的标签名 + 输入值（预填原名，保存按钮同名禁用） */
  const [renamingTag, setRenamingTag] = useState<string | null>(null)
  const [renameTagInput, setRenameTagInput] = useState('')
  /** Run44-E：删除标签二次确认（danger 弹窗，仿批量删除先例） */
  const [deletingTag, setDeletingTag] = useState<{ tag: string; count: number } | null>(null)
  const toggleSelect = (id: number) =>
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  const clearSelection = () => setSelected(new Set())
  const [renaming, setRenaming] = useState<FlowItem | null>(null)
  const [renameText, setRenameText] = useState('')
  const [deleting, setDeleting] = useState<FlowItem | null>(null)
  /** H6：回收站「彻底删除」二次确认（不可恢复） */
  const [permanentDeleting, setPermanentDeleting] = useState<FlowItem | null>(null)
  const [templateOpen, setTemplateOpen] = useState(false)
  const [tplBusy, setTplBusy] = useState(false)
  const [sharing, setSharing] = useState<FlowItem | null>(null)
  /** H5：分享管理一览（全部活跃分享 + 过期倒计时 + 一键撤销） */
  const [sharesOpen, setSharesOpen] = useState(false)
  /** X2：版本历史弹窗（流程卡菜单入口）——版本列表 + 当前版本标记 + diff 对比 + 一键回滚 */
  const [versionsFlow, setVersionsFlow] = useState<FlowItem | null>(null)
  /** Run44-D：流程统计抽屉（打开时才拉取 /stats，列表页无逐行请求） */
  const [statsFlow, setStatsFlow] = useState<FlowItem | null>(null)
  const [flowVersions, setFlowVersions] = useState<{ version: string; created_at: string | null; note?: string | null }[]>([])
  /** X2：回滚二次确认（仿删除确认弹窗样式） */
  const [rollbackTarget, setRollbackTarget] = useState<{ flow: FlowItem; version: string } | null>(null)
  /* Run42-C：回滚确认弹窗的可选版本说明（缺省服务端自动「回滚至 vX」） */
  const [rollbackNote, setRollbackNote] = useState('')
  const [importing, setImporting] = useState(false)
  const importRef = useRef<HTMLInputElement>(null)
  /** Run41-F 通知按流程订阅：弹窗（流程列表多选 + 保存）；按钮角标显示当前订阅数 */
  const [subOpen, setSubOpen] = useState(false)
  const [subBusy, setSubBusy] = useState(false)
  const [subAllFlows, setSubAllFlows] = useState<FlowItem[]>([])
  const [subSelected, setSubSelected] = useState<Set<number>>(new Set())
  const [subCount, setSubCount] = useState(0)
  /** Run38-D：导入两阶段——preview 结果（确认导入前展示）与待确认的源文件 */
  const [importPreview, setImportPreview] = useState<ImportPreview | null>(null)
  const [pendingImportFile, setPendingImportFile] = useState<File | null>(null)
  const [copiedId, setCopiedId] = useState<number | null>(null)
  const navigate = useNavigate()
  /* S1 设置页偏好：列表每页条数（localStorage，翻页浏览） */
  const pageSize = getPageSize()
  const [page, setPage] = useState(1)

  /* M3 移动形态：渲染层分叉开关（<768px 工具栏折叠双钮 + 卡网格 + ActionSheet；桌面渲染路径零改动）。
     sheetFlow=点中的流程（ActionSheet 复用 menuItemsFor 单一数据源）；moreOpen=页头「更多」菜单 */
  const isMobile = useMediaQuery('(max-width: 767px)')
  const [sheetFlow, setSheetFlow] = useState<FlowItem | null>(null)
  const [moreOpen, setMoreOpen] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError('')
    try {
      // H6：回收站视图走 trash=1（软删除，deleted_at 倒序）
      setFlows(await flowApi.list(filter === 'archived', filter === 'trash'))
    } catch (err: any) {
      toast.error(err.message)
      setLoadError(err.message)
      setError(err.message)
      if (err instanceof ApiError && err.status === 401) {
        clearToken()
        navigate('/login')
      }
    } finally {
      setLoading(false)
    }
  }, [filter, navigate])

  useEffect(() => {
    load()
  }, [load])

  /* F8 工作台「新建流程」→ /flows?new=1：自动打开新建弹窗（处理完即清参数，避免刷新重复弹） */
  const location = useLocation()
  const [searchParams] = useSearchParams()
  const handledNewRef = useRef(false)
  useEffect(() => {
    if (searchParams.get('new') === '1' && !handledNewRef.current) {
      handledNewRef.current = true
      setCreating(true)
      navigate(location.pathname, { replace: true })
    }
  }, [searchParams, location.pathname, navigate])

  const createFlow = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim()) return
    setBusy(true)
    try {
      // 按模板创建：空白模板自动带「开始」节点（不再发空 DSL 导致 422）
      const flow = await flowApi.create({ name: name.trim(), dsl: templateDsl(template) })
      setCreating(false)
      setName('')
      setTemplate('blank')
      navigate(`/flows/${flow.id}`)
    } catch (err: any) {
      toast.error(`创建失败：${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  /* ---------- Run 12：从模板库创建流程（旧模板弹窗） ---------- */

  const createWithDsl = async (flowName: string, dsl: FlowDSL, description = '') => {
    setTplBusy(true)
    try {
      const flow = await flowApi.create({ name: flowName, description, dsl })
      setTemplateOpen(false)
      navigate(`/flows/${flow.id}`)
    } catch (err: any) {
      toast.error(`创建失败：${err.message}`)
    } finally {
      setTplBusy(false)
    }
  }

  const createFromLegacyTemplate = (key: string) => {
    const tpl = getAllTemplates().find((t) => t.key === key)
    if (!tpl) return
    // 深拷贝，避免多个流程共享同一对象引用
    createWithDsl(tpl.name, JSON.parse(JSON.stringify(tpl.dsl)), tpl.description)
  }

  /** C3：从场景模板新建（模板 DSL 深拷贝 + 绑定所选数据源） */
  const createFromTemplate = async (pick: TemplatePick) => {
    setBusy(true)
    try {
      const dsl = bindTemplateDatasource(pick.tpl, pick.dsId)
      const flow = await flowApi.create({
        name: pick.name,
        description: pick.tpl.description,
        dsl,
      })
      setPickerOpen(false)
      navigate(`/flows/${flow.id}`)
    } catch (err: any) {
      setError(`从模板创建失败：${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  /* ---------- C2：导入流程包（服务端校验+脱敏+重名后缀）/ 导出 / 分享 ---------- */

  const exportFlow = async (f: FlowItem) => {
    try {
      await flowApi.download(f.id, f.name)
    } catch (err: any) {
      toast.error(`导出失败：${err.message}`)
    }
  }

  /** Run38-D：导入改两阶段——先 preview（dry-run 展示最终名/节点数/警告/重映射明细），
   *  用户点「确认导入」才调 flowApi.import 落库；预览失败沿用 toast.error 不弹确认框 */
  const onImportFile = async (file: File) => {
    setImporting(true)
    try {
      const preview = await flowApi.importPreview(file)
      setImportPreview(preview)
      setPendingImportFile(file)
    } catch (err: any) {
      toast.error(`导入失败：${err.message}`)
    } finally {
      setImporting(false)
      if (importRef.current) importRef.current.value = ''
    }
  }

  const closeImportPreview = () => {
    setImportPreview(null)
    setPendingImportFile(null)
  }

  const confirmImport = async () => {
    const file = pendingImportFile
    if (!file) return
    setImporting(true)
    try {
      const r = await flowApi.import(file)
      const warns = r.warnings?.length ? `（${r.warnings.length} 项需注意：${r.warnings[0].message}）` : ''
      toast.success(`导入成功：${r.flow.name}${warns}`)
      closeImportPreview()
      load()
    } catch (err: any) {
      toast.error(`导入失败：${err.message}`)
    } finally {
      setImporting(false)
    }
  }

  const remove = async (f: FlowItem) => {
    try {
      await flowApi.remove(f.id)
      toast.success(`流程「${f.name}」已移入回收站，可随时恢复`)
      load()
    } catch (err: any) {
      toast.error(`删除失败：${err.message}`)
    }
  }

  /** H6：回收站恢复（清空 deleted_at，节点/连线/配置原样可用） */
  const restore = async (f: FlowItem) => {
    try {
      await flowApi.restore(f.id)
      toast.success(`流程「${f.name}」已恢复`)
      load()
    } catch (err: any) {
      toast.error(`恢复失败：${err.message}`)
    }
  }

  /** H6：回收站彻底删除（级联清理，不可恢复） */
  const permanentRemove = async (f: FlowItem) => {
    try {
      await flowApi.permanentRemove(f.id)
      toast.success(`流程「${f.name}」已彻底删除`)
      load()
    } catch (err: any) {
      toast.error(`彻底删除失败：${err.message}`)
    }
  }

  const duplicate = async (f: FlowItem) => {
    try {
      const copy = await flowApi.duplicate(f.id)
      navigate(`/flows/${copy.id}`)
    } catch (err: any) {
      toast.error(`复制失败：${err.message}`)
    }
  }

  const archive = async (f: FlowItem, archived: boolean) => {
    try {
      await flowApi.patch(f.id, { archived })
      toast.success(
        archived
          ? `流程「${f.name}」已归档，定时任务/Webhook/API Key 触发将停止`
          : `流程「${f.name}」已取消归档（定时任务需手动重新启用）`,
      )
      load()
    } catch (err: any) {
      toast.error(`操作失败：${err.message}`)
    }
  }

  /* ---------- X2：版本历史（列表卡片菜单入口）——打开弹窗拉版本列表 ---------- */

  const openVersions = async (f: FlowItem) => {
    setVersionsFlow(f)
    setFlowVersions([])
    try {
      const vs = await flowApi.versions(f.id)
      setFlowVersions(Array.isArray(vs) ? vs : [])
    } catch (err: any) {
      toast.error(`版本历史加载失败：${err.message}`)
    }
  }

  /** X2：一键回滚并发布——调 POST /rollback/{version}，成功后 toast + 刷新版本列表与流程列表 */
  const doRollback = async () => {
    const t = rollbackTarget
    setRollbackTarget(null)
    if (!t) return
    try {
      const r = await flowApi.rollback(t.flow.id, t.version, rollbackNote.trim() || undefined)
      toast.success(`已回滚到 ${t.version} 并发布为新版本 ${r.version}`)
      // 刷新弹窗内版本列表（current_version 标记随新版本移动）+ 列表卡片徽标
      const vs = await flowApi.versions(t.flow.id)
      setFlowVersions(Array.isArray(vs) ? vs : [])
      setVersionsFlow((prev) => (prev && prev.id === t.flow.id ? { ...prev, current_version: r.current_version } : prev))
      load()
    } catch (err: any) {
      toast.error(`回滚失败：${err.message}`)
    }
  }

  /* ---------- F9：星标收藏（乐观更新 + 失败回滚） ---------- */

  const [starring, setStarring] = useState<Set<number>>(new Set())

  const toggleStar = async (f: FlowItem) => {
    if (starring.has(f.id)) return
    const next = !f.starred
    setStarring((s) => new Set(s).add(f.id))
    // 乐观更新：立即切换星标并触发置顶重排；失败回滚并 toast
    setFlows((prev) => prev.map((x) => (x.id === f.id ? { ...x, starred: next } : x)))
    try {
      await flowApi.star(f.id, next)
    } catch (err: any) {
      setFlows((prev) => prev.map((x) => (x.id === f.id ? { ...x, starred: !next } : x)))
      toast.error(`星标操作失败：${err.message}`)
    } finally {
      setStarring((s) => {
        const n = new Set(s)
        n.delete(f.id)
        return n
      })
    }
  }

  const doRename = async () => {
    if (!renaming || !renameText.trim()) return
    try {
      await flowApi.patch(renaming.id, { name: renameText.trim() })
      setRenaming(null)
      load()
    } catch (err: any) {
      toast.error(`重命名失败：${err.message}`)
    }
  }

  /** P0-2：复制开放端口调用地址（桌面端运行时 API base / Web 同源），带成功/失败反馈 */
  const copyEndpoint = async (f: FlowItem) => {
    const url = openApiUrl(f.id, f.current_version)
    const ok = await copyText(url)
    if (ok) {
      setCopiedId(f.id)
      setError('')
      setMsg(`已复制 ${f.current_version} 调用地址`)
      setTimeout(() => setMsg(''), 4000)
      setTimeout(() => setCopiedId((c) => (c === f.id ? null : c)), 2000)
    } else {
      // 剪贴板权限拒绝 / 降级也失败：把地址亮出来，用户可以手动复制
      setError(`复制失败：浏览器未授权剪贴板，请手动复制 ${url}`)
    }
  }

  /* Run27-C：卡片与列表视图共用的「更多」菜单项（单一数据源，防两处维护漂移） */
  const menuItemsFor = (f: FlowItem) => [
    { key: 'open', label: '打开', onClick: () => navigate(`/flows/${f.id}`) },
    { key: 'export', label: '导出 .flow.json', onClick: () => exportFlow(f) },
    // X2：版本历史入口——发布历史列表 + 对比 + 一键回滚（仅已发布流程有意义）
    ...(f.current_version ? [{ key: 'versions', label: '版本历史…', onClick: () => openVersions(f) }] : []),
    { key: 'share', label: '管理分享链接…', onClick: () => setSharing(f) },
    {
      key: 'rename',
      label: '重命名',
      onClick: () => {
        setRenameText(f.name)
        setRenaming(f)
      },
    },
    ...(f.archived
      ? [{ key: 'unarchive', label: '取消归档', onClick: () => archive(f, false) }]
      : [{ key: 'archive', label: '归档', onClick: () => archive(f, true) }]),
    { key: 'delete', label: '删除…', danger: true, onClick: () => setDeleting(f) },
  ]

  /** 搜索 + 已发布/草稿筛选的中间集——状态筛选/标签聚合/排序都在其后叠加（保证标签聚合与状态计数反映搜索收窄） */
  const searched = useMemo(() => {
    const q = debouncedQuery.trim().toLowerCase()
    return flows.filter((f) => {
      if (filter === 'published' && !f.current_version) return false
      if (filter === 'draft' && f.current_version) return false
      if (!q) return true
      return f.name.toLowerCase().includes(q) || (f.description || '').toLowerCase().includes(q)
    })
  }, [flows, debouncedQuery, filter])

  /** Run56-B：上次运行状态筛选——客户端基于 last_run_status 过滤（后端 list 已返回）；「从未运行」= 无任何运行记录；回收站忽略 */
  const statusFiltered = useMemo(() => {
    if (filter === 'trash' || runFilter === 'all') return searched
    return searched.filter((f) =>
      runFilter === 'never' ? f.last_run_status == null : f.last_run_status === runFilter,
    )
  }, [searched, runFilter, filter])

  const filtered = useMemo(() => {
    // H6：回收站保持服务端 deleted_at 倒序（星标/更新时间语义不适用）
    if (filter === 'trash') return statusFiltered
    // F9：星标置顶 + Run35-E 排序——星标组恒排前，组内按所选维度排序；未激活时保持默认
    // （星标内 updated_at 倒序、未星标原顺序）；Array.sort 稳定 → 等值保持原顺序
    return [...statusFiltered].sort((a, b) => {
      if (a.starred !== b.starred) return a.starred ? -1 : 1
      if (sort) {
        const { key, dir } = sort
        const sign = dir === 'asc' ? 1 : -1
        const va = flowSortValue(a, key)
        const vb = flowSortValue(b, key)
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
      }
      if (a.starred) return (b.updated_at || '').localeCompare(a.updated_at || '')
      return 0
    })
  }, [statusFiltered, filter, sort])

  /** Run56-B：状态计数——基于「搜索后」集合（未受状态筛选影响，多状态计数并存）；未知/异常状态归入「从未运行」之外不展示 */
  const runCounts = useMemo(() => {
    const counts: Record<RunFilter, number> = { all: searched.length, ok: 0, error: 0, rate_limited: 0, cancelled: 0, never: 0 }
    for (const f of searched) {
      const s = f.last_run_status
      if (s === 'ok' || s === 'error' || s === 'rate_limited' || s === 'cancelled') counts[s] += 1
      else counts.never += 1
    }
    return counts
  }, [searched])

  /* Run31-D：标签筛选条聚合——从「当前可见流程」（状态筛选 + 搜索后）聚合标签（含计数），
   * 搜索收窄可见集时标签选项同步收窄；已选但已无可见流程的标签仍保留在条上可点掉 */
  const tagChips = useMemo(() => {
    const counts = new Map<string, number>()
    for (const f of filtered) {
      for (const t of f.tags ?? []) counts.set(t, (counts.get(t) ?? 0) + 1)
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'zh-CN'))
  }, [filtered])
  const barTags = useMemo(() => {
    const names = new Set(tagChips.map(([t]) => t))
    for (const t of tagFilter) names.add(t) // 已选标签恒在条上（可取消）
    return [...names]
  }, [tagChips, tagFilter])

  /** Run31-D：标签过滤后的最终列表——多选 AND；回收站视图忽略标签筛选（筛选条不展示） */
  const visible = useMemo(() => {
    if (filter === 'trash' || tagFilter.size === 0) return filtered
    return filtered.filter((f) => {
      const tags = f.tags ?? []
      return [...tagFilter].every((t) => tags.includes(t))
    })
  }, [filtered, tagFilter, filter])

  /* S1 分页：搜索/筛选变化回第一页；页码越界自动收敛 */
  const totalPages = Math.max(1, Math.ceil(visible.length / pageSize))
  useEffect(() => {
    setPage(1)
  }, [query, filter, tagFilter, runFilter])
  useEffect(() => {
    if (page > totalPages) setPage(totalPages)
  }, [page, totalPages])
  const paged = visible.slice((page - 1) * pageSize, page * pageSize)

  /* K1：列表刷新后修剪选中集（已删除/已不在列表的 id 自动剔除） */
  useEffect(() => {
    setSelected((prev) => {
      const alive = new Set(flows.map((f) => f.id))
      const next = new Set([...prev].filter((id) => alive.has(id)))
      return next.size === prev.size ? prev : next
    })
  }, [flows])

  /* K1：全选本页（跨页保留其余选中）；表头 checkbox 支持半选（indeterminate） */
  const pagedIds = paged.map((f) => f.id)
  const selectedOnPage = pagedIds.filter((id) => selected.has(id)).length
  const allPagedSelected = pagedIds.length > 0 && selectedOnPage === pagedIds.length
  const selectAllRef = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (selectAllRef.current) selectAllRef.current.indeterminate = selectedOnPage > 0 && !allPagedSelected
  }, [selectedOnPage, allPagedSelected])
  /* Run27-C：列表视图表头全选 checkbox（与批量工具栏各自持有 ref，半选态同步） */
  const selectAllHeadRef = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (selectAllHeadRef.current) selectAllHeadRef.current.indeterminate = selectedOnPage > 0 && !allPagedSelected
  }, [selectedOnPage, allPagedSelected])
  const toggleSelectAllPage = () => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (allPagedSelected) pagedIds.forEach((id) => next.delete(id))
      else pagedIds.forEach((id) => next.add(id))
      return next
    })
  }

  /* K1：批量删除——后端逐条校验归属（越权/不存在跳过），{deleted, skipped} 精确反馈 */
  const batchRemove = async () => {
    const ids = [...selected]
    if (!ids.length) return
    setBatchBusy(true)
    try {
      const r = await flowApi.batchDelete(ids)
      const skippedNames = r.skipped.map((s) => flows.find((f) => f.id === s.id)?.name ?? `#${s.id}`)
      const suffix = skippedNames.length ? `，${skippedNames.length} 项跳过（${skippedNames.join('、')}）` : ''
      toast.success(`已删除 ${r.deleted} 个流程${suffix}`)
      clearSelection()
      load()
    } catch (err: any) {
      toast.error(`批量删除失败：${err.message}`)
    } finally {
      setBatchBusy(false)
      setBatchDeleting(false)
    }
  }

  /* Run34-D：批量打标签——chips 输入（回车/逗号提交、× 删除、去重/trim/空过滤），
   * 与编辑器 Run31-D 同款交互；点击既有标签快捷加入/移除 */
  const commitBatchTagInput = () => {
    const raw = batchTagInput
    setBatchTagInput('')
    const parts = raw
      .split(/[,，]/)
      .map((s) => s.trim())
      .filter(Boolean)
    if (!parts.length) return
    setBatchTagList((prev) => {
      const seen = new Set(prev)
      const next = [...prev]
      for (const p of parts) {
        if (!seen.has(p)) {
          seen.add(p)
          next.push(p)
        }
      }
      return next
    })
  }
  const toggleBatchTag = (t: string) =>
    setBatchTagList((prev) => (prev.includes(t) ? prev.filter((x) => x !== t) : [...prev, t]))
  const removeBatchTag = (t: string) => setBatchTagList((prev) => prev.filter((x) => x !== t))

  /* Run34-D：批量打标签/移除标签——后端逐条校验归属，{updated, skipped} 精确反馈；
   * 成功后清空选中与弹窗、刷新列表（标签筛选条计数同步） */
  const applyBatchTags = async () => {
    const ids = [...selected]
    if (!ids.length) return
    setBatchBusy(true)
    try {
      const r = await flowApi.batchTags(ids, batchTagList, batchTagMode)
      const skippedNames = r.skipped.map((s) => flows.find((f) => f.id === s.id)?.name ?? `#${s.id}`)
      const suffix = skippedNames.length ? `，${skippedNames.length} 项跳过（${skippedNames.join('、')}）` : ''
      const label = batchTagList.length ? batchTagList.join('、') : '全部标签'
      const verb =
        batchTagMode === 'add' ? '已添加' : batchTagMode === 'remove' ? '已移除' : '已覆盖为'
      toast.success(`${verb}标签「${label}」：${r.updated} 个流程${suffix}`)
      setBatchTagOpen(false)
      setBatchTagInput('')
      setBatchTagList([])
      clearSelection()
      load()
    } catch (err: any) {
      toast.error(`批量打标签失败：${err.message}`)
    } finally {
      setBatchBusy(false)
    }
  }

  /* ---------- Run44-E 标签管理：全量清单 / 重命名合并 / 全局删除 ---------- */

  /** 打开管理弹窗：拉全量标签聚合（服务端口径：管理员全量 / 普通用户自己的） */
  const openTagManage = async () => {
    setTagManageOpen(true)
    setTagManageBusy(true)
    try {
      setAllTags(await flowApi.tags())
    } catch (err: any) {
      toast.error(`加载标签清单失败：${err.message}`)
    } finally {
      setTagManageBusy(false)
    }
  }
  const refreshTagList = async () => {
    try {
      setAllTags(await flowApi.tags())
    } catch (err: any) {
      toast.error(`刷新标签清单失败：${err.message}`)
    }
  }
  /** 重命名提交：成功后刷新清单 + 列表；筛选条里已选的旧名跟随改名（保筛选不丢） */
  const submitTagRename = async (oldTag: string) => {
    const newTag = renameTagInput.trim()
    if (!newTag || newTag === oldTag) return
    setTagManageBusy(true)
    try {
      const r = await flowApi.renameTag(oldTag, newTag)
      toast.success(`已重命名「${oldTag}」→「${newTag}」：${r.updated} 个流程`)
      setRenamingTag(null)
      setRenameTagInput('')
      setTagFilter((prev) => {
        if (!prev.has(oldTag)) return prev
        const next = new Set(prev)
        next.delete(oldTag)
        next.add(newTag)
        return next
      })
      await Promise.all([refreshTagList(), load()])
    } catch (err: any) {
      toast.error(`重命名失败：${err.message}`)
    } finally {
      setTagManageBusy(false)
    }
  }
  /** 删除提交（二次确认后）：成功后刷新清单 + 列表；筛选条移除该标签 */
  const confirmDeleteTag = async (tag: string) => {
    setTagManageBusy(true)
    try {
      const r = await flowApi.deleteTag(tag)
      toast.success(`已删除标签「${tag}」：${r.removed} 个流程受影响`)
      setDeletingTag(null)
      setTagFilter((prev) => {
        if (!prev.has(tag)) return prev
        const next = new Set(prev)
        next.delete(tag)
        return next
      })
      await Promise.all([refreshTagList(), load()])
    } catch (err: any) {
      toast.error(`删除标签失败：${err.message}`)
    } finally {
      setTagManageBusy(false)
    }
  }

  /* K1：批量导出 DSL——逐条复用单流程导出逻辑，打包为单个 JSON 下载（每项仍可单独导入） */
  const exportSelected = async () => {
    const items = [...selected].map((id) => ({
      id,
      name: flows.find((f) => f.id === id)?.name ?? `#${id}`,
    }))
    if (!items.length) return
    setBatchBusy(true)
    try {
      await flowApi.batchExport(items)
      toast.success(`已导出 ${items.length} 个流程包（flows-batch JSON）`)
    } catch (err: any) {
      toast.error(`批量导出失败：${err.message}`)
    } finally {
      setBatchBusy(false)
    }
  }

  /* ---------- Run41-F 通知按流程订阅：弹窗（流程列表多选 + 保存） ---------- */
  /** 打开弹窗：拉取全部可见流程 + 当前订阅，勾选回显 */
  const openSubDialog = async () => {
    setSubOpen(true)
    setSubBusy(true)
    try {
      const [allFlows, subs] = await Promise.all([
        flowApi.list(false, false),
        meApi.getNotifySubscriptions(),
      ])
      setSubAllFlows(allFlows)
      setSubSelected(new Set(subs.flow_ids))
      setSubCount(subs.flow_ids.length)
    } catch (err: any) {
      toast.error(`加载通知订阅失败：${err.message}`)
      setSubOpen(false)
    } finally {
      setSubBusy(false)
    }
  }
  const toggleSubFlow = (id: number) =>
    setSubSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  /** 保存订阅：PUT flow_ids（空数组 = 全收，兼容语义） */
  const saveSubscriptions = async () => {
    setSubBusy(true)
    try {
      const ids = [...subSelected]
      const r = await meApi.setNotifySubscriptions(ids)
      setSubCount(r.flow_ids.length)
      toast.success(ids.length ? `已订阅 ${ids.length} 个流程的通知` : '已取消订阅：恢复接收全部流程通知')
      setSubOpen(false)
    } catch (err: any) {
      toast.error(`保存通知订阅失败：${err.message}`)
    } finally {
      setSubBusy(false)
    }
  }

  const publishedCount = flows.filter((f) => f.current_version).length
  const archivedCount = flows.filter((f) => f.archived).length
  /** T3 useCountUp：流程总数 0→N 滚动（prefers-reduced-motion 时直出终值） */
  const totalCount = useCountUp(flows.length, { duration: 600 })

  return (
    <div className="mx-auto max-w-6xl p-6 max-md:p-3">
      {/* M3 双形态页头：手机 = sticky 页头 +「新建」主钮 + 更多菜单（导入/分享管理/通知订阅/从模板新建）；
          桌面标题行与五按钮原样保留。隐藏 file input 两形态共用。 */}
      {isMobile ? (
        <>
          <MobilePageHeader
            title="流程"
            subtitle="节点编排数据流，发布为开放 API"
            actions={
              <>
                <button onClick={() => setCreating(!creating)} data-testid="flows-mobile-create" className="flex h-10 items-center gap-1 rounded-[10px] bg-[var(--accent)] px-3.5 text-[14px] font-medium text-white active:opacity-80">
                  <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden>
                    <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
                  </svg>
                  新建
                </button>
                <button
                  type="button"
                  data-testid="flows-mobile-more"
                  aria-label="更多操作"
                  className="flex h-10 w-10 items-center justify-center rounded-[10px] text-[var(--text-2)] active:bg-[var(--bg-hover)]"
                  onClick={() => setMoreOpen(true)}
                >
                  <svg width="16" height="16" viewBox="0 0 14 14" fill="currentColor" aria-hidden>
                    <circle cx="7" cy="2.8" r="1.3" />
                    <circle cx="7" cy="7" r="1.3" />
                    <circle cx="7" cy="11.2" r="1.3" />
                  </svg>
                </button>
              </>
            }
          />
          {/* 搜索横条：sticky 跟随页头（桌面搜索在筛选行内，此处独立渲染）；16px 防 iOS 聚焦缩放 */}
          <div className="sticky top-[52px] z-30 border-b border-[var(--border)] bg-[color-mix(in_srgb,var(--bg1)_88%,transparent)] px-3 py-2 backdrop-blur-xl">
            <input
              inputMode="search"
              aria-label="搜索流程"
              placeholder="搜索流程…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              style={{ fontSize: 16 }}
              className="input w-full"
            />
          </div>
        </>
      ) : (
      <div className="mb-5 flex items-center justify-between">
        <div>
          <h1 className="text-lg font-bold text-[var(--text)]">流程</h1>
          <p className="mt-0.5 text-xs text-[var(--text-3)]">用节点编排数据流：查询、转换、分支、输出，一键发布为开放 API</p>
        </div>
        <div className="flex items-center gap-2">
          {/* 导入流程包（.flow.json）：跨环境迁移 / 复用他人分享 */}
          <input
            ref={importRef}
            type="file"
            accept=".json,application/json"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0]
              if (f) onImportFile(f)
            }}
          />
          <button onClick={() => importRef.current?.click()} disabled={importing} className="btn" title="导入 .flow.json 流程包（跨环境迁移 / 复用分享）">
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none">
              <path d="M8 2v8M5 7l3 3 3-3M2 13h12" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            {importing ? '导入中…' : '导入'}
          </button>
          {/* H5：全部活跃分享一览（过期倒计时 + 一键撤销） */}
          <button onClick={() => setSharesOpen(true)} className="btn" title="查看全部活跃分享链接（含过期倒计时，可一键撤销）">
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none">
              <path
                d="M6.5 9.5 9.5 6.5M7 11.2 5.8 12.4a2.6 2.6 0 0 1-3.7-3.7L4.2 6.6a2.6 2.6 0 0 1 3.7 0M9 4.8 10.2 3.6a2.6 2.6 0 0 1 3.7 3.7L11.8 9.4a2.6 2.6 0 0 1-3.7 0"
                stroke="currentColor"
                strokeWidth="1.3"
                strokeLinecap="round"
              />
            </svg>
            分享管理
          </button>
          {/* Run41-F：通知按流程订阅——弹窗多选要收通知的流程（空 = 全收）；角标显示订阅数 */}
          <button
            onClick={openSubDialog}
            disabled={subBusy}
            data-testid="notify-sub-btn"
            className="btn"
            title="只接收选中流程的失败通知；不选任何流程 = 接收全部（默认）"
          >
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none">
              <path
                d="M8 2a5 5 0 0 0-5 5v3l-1.2 1.6c-.3.4 0 1 .5 1h11.4c.5 0 .8-.6.5-1L13 10V7a5 5 0 0 0-5-5ZM6.5 13.5a1.6 1.6 0 0 0 3 0"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinecap="round"
              />
            </svg>
            通知订阅
            {subCount > 0 && (
              <span className="tnum rounded-full bg-[var(--accent)]/15 px-1.5 text-[10px] font-semibold text-[var(--accent)]">
                {subCount}
              </span>
            )}
          </button>
          <button onClick={() => setPickerOpen(true)} className="btn" title="从场景模板库新建流程">
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none">
              <path d="M2 3h12v10H2z M2 6h12" stroke="currentColor" strokeWidth="1.4" />
            </svg>
            从模板新建
          </button>
          <button onClick={() => setCreating(!creating)} className="btn btn-primary">
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none">
              <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
            </svg>
            新建流程
          </button>
        </div>
      </div>
      )}

      {/* 统计 + 筛选 + 搜索。M3：手机隐藏视图切换（强制卡片形态）与搜索框（已上移页头横条） */}
      <div className="mb-4 flex flex-wrap items-center gap-3 max-md:mb-3">
        <div className="flex items-center gap-1.5">
          <span className="badge tnum">{totalCount} 个流程</span>
          <span className="badge badge-blue tnum">{publishedCount} 已发布</span>
          <span className="badge badge-amber tnum">{flows.length - publishedCount} 草稿</span>
          {archivedCount > 0 && <span className="badge tnum">{archivedCount} 已归档</span>}
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          {/* Run27-C：视图切换（卡片网格 / 表格列表），localStorage 持久化，刷新保持；手机隐藏（恒卡片形态） */}
          {!isMobile && (
          <Segmented<FlowsViewPref>
            value={view}
            onChange={changeView}
            options={[
              { value: 'card', label: '卡片' },
              { value: 'list', label: '列表' },
            ]}
            testIdPrefix="flows-view"
          />
          )}
          <Segmented<Filter>
            value={filter}
            onChange={setFilter}
            testIdPrefix="flows-filter"
            options={[
              { value: 'all', label: '全部' },
              { value: 'published', label: '已发布' },
              { value: 'draft', label: '草稿' },
              { value: 'archived', label: `归档${archivedCount ? ` ${archivedCount}` : ''}` },
              // H6：回收站（软删除可恢复）
              { value: 'trash', label: '回收站' },
            ]}
          />
          <div className="relative max-md:hidden">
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
              className={`input w-44 pl-7 ${query ? 'pr-7' : ''}`}
              placeholder="搜索流程…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery('')}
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
        </div>
      </div>

      {/* Run35-E：排序条——三态循环（升序→降序→取消）；回收站保持服务端删除时间序，不展示 */}
      {filter !== 'trash' && <FlowSortBar sort={sort} onToggle={onFlowSortToggle} />}

      {/* Run56-B：上次运行状态筛选条——状态选项 + 计数（基于搜索后集合）；「全部」一键清除；与搜索/标签/排序/星标 AND 叠加；
          回收站不展示（行内无运行状态）；计数为 0 的选项隐藏（已选中的保留可点掉） */}
      {filter !== 'trash' && (
        <div className="mb-4 flex flex-wrap items-center gap-1.5" data-testid="flow-run-filter-bar">
          <span className="mr-0.5 text-[11px] text-[var(--text-3)]">上次运行</span>
          <button
            type="button"
            onClick={() => setRunFilter('all')}
            data-testid="flow-run-filter-all"
            aria-pressed={runFilter === 'all'}
            title={runFilter === 'all' ? '未按上次运行状态筛选' : '清除「上次运行」筛选'}
            className={`rounded-full border px-2.5 py-0.5 text-[11px] transition-colors ${
              runFilter === 'all'
                ? 'border-[var(--accent)] bg-[var(--accent)] text-white'
                : 'border-[var(--border)] bg-[var(--bg2)] text-[var(--text-2)] hover:border-[var(--border-strong)] hover:text-[var(--text)]'
            }`}
          >
            全部
          </button>
          {RUN_FILTERS.filter((r) => r.value !== 'all').map(({ value, label }) => {
            const count = runCounts[value]
            const active = runFilter === value
            // 计数为 0 且未选中的选项隐藏（没有可筛的流程）；已选中的保留，可点其他选项或「全部」退出
            if (count === 0 && !active) return null
            return (
              <button
                key={value}
                type="button"
                onClick={() => setRunFilter(value)}
                data-testid={`flow-run-filter-${value}`}
                aria-pressed={active}
                title={active ? `取消「${label}」筛选` : `只看上次运行「${label}」的流程`}
                className={`flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] transition-colors ${
                  active
                    ? 'border-[var(--accent)] bg-[color-mix(in_srgb,var(--accent)_15%,transparent)] text-[var(--text-info)]'
                    : 'border-[var(--border)] bg-[var(--bg2)] text-[var(--text-2)] hover:border-[var(--border-strong)] hover:text-[var(--text)]'
                }`}
              >
                {label}
                <span className="tnum text-[10px] opacity-60">{count}</span>
              </button>
            )
          })}
        </div>
      )}

      {/* Run31-D：标签筛选条——从当前可见流程聚合（含计数），「全部」清空；与搜索/视图切换/星标并存 */}
      {filter !== 'trash' && barTags.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-1.5" data-testid="flow-tag-filter-bar">
          <span className="mr-0.5 text-[11px] text-[var(--text-3)]">标签</span>
          <button
            type="button"
            onClick={() => setTagFilter(new Set())}
            data-testid="flow-tag-filter-all"
            className={`rounded-full border px-2.5 py-0.5 text-[11px] transition-colors ${
              tagFilter.size === 0
                ? 'border-[var(--accent)] bg-[var(--accent)] text-white'
                : 'border-[var(--border)] bg-[var(--bg2)] text-[var(--text-2)] hover:border-[var(--border-strong)] hover:text-[var(--text)]'
            }`}
          >
            全部
          </button>
          {barTags.map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => toggleTag(t)}
              data-testid={`flow-tag-filter-${t}`}
              aria-pressed={tagFilter.has(t)}
              title={tagFilter.has(t) ? `取消标签「${t}」筛选` : `只看标签「${t}」的流程`}
              className={`flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] transition-colors ${
                tagFilter.has(t)
                  ? 'border-[var(--accent)] bg-[color-mix(in_srgb,var(--accent)_15%,transparent)] text-[var(--text-info)]'
                  : 'border-[var(--border)] bg-[var(--bg2)] text-[var(--text-2)] hover:border-[var(--border-strong)] hover:text-[var(--text)]'
              }`}
            >
              {t}
              <span className="tnum text-[10px] opacity-60">{tagChips.find(([n]) => n === t)?.[1] ?? ''}</span>
            </button>
          ))}
          {/* Run44-E：管理标签入口（齿轮）——全量清单 / 重命名合并 / 全局删除 */}
          <button
            type="button"
            onClick={openTagManage}
            data-testid="tag-manage-btn"
            title="管理标签（全量清单 / 重命名 / 删除）"
            aria-label="管理标签"
            className="ml-auto flex h-6 w-6 items-center justify-center rounded-full border border-[var(--border)] bg-[var(--bg2)] text-[var(--text-3)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--text)]"
          >
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <circle cx="12" cy="12" r="3.2" />
              <path d="M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-1.87-.34 1.7 1.7 0 0 0-1.03 1.56V21a2 2 0 1 1-4 0v-.09a1.7 1.7 0 0 0-1.11-1.56 1.7 1.7 0 0 0-1.87.34l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.7 1.7 0 0 0 .34-1.87 1.7 1.7 0 0 0-1.56-1.03H3a2 2 0 1 1 0-4h.09a1.7 1.7 0 0 0 1.56-1.11 1.7 1.7 0 0 0-.34-1.87l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.7 1.7 0 0 0 1.87.34h.08a1.7 1.7 0 0 0 1.03-1.56V3a2 2 0 1 1 4 0v.09a1.7 1.7 0 0 0 1.03 1.56 1.7 1.7 0 0 0 1.87-.34l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.7 1.7 0 0 0-.34 1.87v.08a1.7 1.7 0 0 0 1.56 1.03H21a2 2 0 1 1 0 4h-.09a1.7 1.7 0 0 0-1.56 1.03z" />
            </svg>
          </button>
        </div>
      )}

      {/* K1：批量操作。M3 手机 = 浮底 BatchActionBar（全选本页/打标签/导出/删除）；桌面工具栏原样保留 */}
      {isMobile && selected.size > 0 && (
        <BatchActionBar count={selected.size} onClose={clearSelection}>
          <button
            onClick={toggleSelectAllPage}
            disabled={batchBusy}
            className="btn min-h-[36px] shrink-0 px-2.5 text-[12px]"
          >
            {allPagedSelected ? '取消全选' : '全选本页'}
          </button>
          <button
            onClick={() => {
              setBatchTagInput('')
              setBatchTagList([])
              setBatchTagMode('add')
              setBatchTagOpen(true)
            }}
            disabled={batchBusy}
            data-testid="batch-tag-btn"
            className="btn min-h-[36px] shrink-0 px-2.5 text-[12px]"
          >
            打标签
          </button>
          <button onClick={exportSelected} disabled={batchBusy} className="btn min-h-[36px] shrink-0 px-2.5 text-[12px]">
            {batchBusy ? '处理中…' : '导出'}
          </button>
          <button
            onClick={() => setBatchDeleting(true)}
            disabled={batchBusy}
            className="btn btn-primary min-h-[36px] shrink-0 bg-[var(--danger)]! px-2.5 text-[12px] hover:bg-[color-mix(in_srgb,var(--danger)_85%,black)]!"
          >
            删除
          </button>
        </BatchActionBar>
      )}

      {/* K1：批量工具栏（桌面）——有选中时出现：全选本页 / 已选计数 / 清空 / 批量删除 / 批量导出 DSL */}
      {!isMobile && selected.size > 0 && (
        <div
          data-testid="batch-toolbar"
          className="mb-4 flex flex-wrap items-center gap-2 rounded-xl border border-[color-mix(in_srgb,var(--accent)_30%,transparent)] bg-[color-mix(in_srgb,var(--accent)_7%,transparent)] px-3 py-2"
        >
          <label className="flex cursor-pointer items-center gap-1.5 text-xs text-[var(--text-2)]">
            <input
              ref={selectAllRef}
              type="checkbox"
              checked={allPagedSelected}
              onChange={toggleSelectAllPage}
              aria-label="全选本页"
              className="h-3.5 w-3.5 cursor-pointer accent-[var(--accent)]"
            />
            全选本页
          </label>
          <span className="tnum text-xs font-semibold text-[var(--accent)]">已选 {selected.size} 项</span>
          <button onClick={clearSelection} disabled={batchBusy} className="btn px-2.5 py-1 text-[11px]">
            清空
          </button>
          <div className="ml-auto flex items-center gap-2">
            {/* Run34-D：批量打标签/移除标签——弹窗选模式（添加/移除/覆盖）+ chips 输入 */}
            <button
              onClick={() => {
                setBatchTagInput('')
                setBatchTagList([])
                setBatchTagMode('add')
                setBatchTagOpen(true)
              }}
              disabled={batchBusy}
              data-testid="batch-tag-btn"
              className="btn px-2.5 py-1 text-[11px]"
              title="给选中的流程批量添加/移除/覆盖标签"
            >
              打标签
            </button>
            <button
              onClick={exportSelected}
              disabled={batchBusy}
              className="btn px-2.5 py-1 text-[11px]"
              title="逐条复用单流程导出逻辑，打包为单个 JSON 下载"
            >
              {batchBusy ? '处理中…' : '批量导出 DSL'}
            </button>
            <button
              onClick={() => setBatchDeleting(true)}
              disabled={batchBusy}
              className="btn btn-primary bg-[var(--danger)]! px-2.5 py-1 text-[11px] hover:bg-[color-mix(in_srgb,var(--danger)_85%,black)]!"
            >
              批量删除
            </button>
          </div>
        </div>
      )}

      {/* 新建流程（T2 Modal：名称 + 模板 + 创建按钮） */}
      {creating && (
        <Modal title="新建流程" width={520} onClose={() => setCreating(false)}>
          <form onSubmit={createFlow} className="flex flex-col gap-3">
            <div>
              <label className="label" htmlFor="create-flow-name">
                流程名称
              </label>
              <input
                id="create-flow-name"
                className="input"
                placeholder="流程名称，如：库存查询"
                value={name}
                onChange={(e) => setName(e.target.value)}
                autoFocus
              />
            </div>
            <div>
              <span className="label">模板</span>
              <div className="flex flex-wrap items-center gap-1.5">
                <Segmented<CreateTemplate>
                  value={template}
                  onChange={setTemplate}
                  options={CREATE_TEMPLATES.map((t) => ({ value: t.key, label: t.label }))}
                />
              </div>
            </div>
            <div className="text-[11px] text-[var(--text-3)]">
              {CREATE_TEMPLATES.find((t) => t.key === template)?.hint} — 创建后可继续拖入节点调整
            </div>
            <div className="flex justify-end gap-2 border-t border-[var(--border)] pt-3">
              <button type="button" onClick={() => setCreating(false)} className="btn">
                取消
              </button>
              <button type="submit" disabled={busy || !name.trim()} className="btn btn-primary">
                {busy ? '创建中…' : '创建并打开'}
              </button>
            </div>
          </form>
        </Modal>
      )}

      {error && (
        <div className="mb-4 rounded-md border border-[color-mix(in_srgb,var(--danger)_30%,transparent)] bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--text-danger)]">
          {error}
        </div>
      )}
      {msg && (
        <div className="mb-4 rounded-md border border-[color-mix(in_srgb,var(--ok)_30%,transparent)] bg-[var(--ok-soft)] px-3 py-2 text-xs text-[var(--text-ok)]">
          {msg}
        </div>
      )}

      {loading && flows.length === 0 ? (
        view === 'list' ? <FlowsListSkeleton count={8} /> : <FlowsGridSkeleton count={6} />
      ) : loadError && flows.length === 0 ? (
        <LoadError message={`流程列表加载失败：${loadError}`} onRetry={load} />
      ) : flows.length === 0 ? (
        filter === 'trash' ? (
          <EmptyState title="回收站是空的" description="删除的流程会先移入回收站，可随时恢复；彻底删除后不可找回" />
        ) : filter === 'archived' ? (
          <EmptyState
            title="没有归档的流程"
            description="把不再使用的流程归档到这里，可随时取消归档"
            action={
              <button onClick={() => setFilter('all')} className="btn">
                返回全部流程
              </button>
            }
            secondaryAction={
              <button
                onClick={() => {
                  setFilter('all')
                  setCreating(true)
                }}
                className="btn btn-primary"
              >
                去创建流程
              </button>
            }
          />
        ) : (
          <EmptyState
            dataTestId="flows-empty"
            title="还没有流程"
            description="从模板一键生成骨架，或从空白开始拖入节点编排；发布后即可开放为 API 端口。"
            action={
              <button onClick={() => setTemplateOpen(true)} className="btn btn-primary" data-testid="btn-create-from-template">
                从模板新建
              </button>
            }
            secondaryAction={
              <button onClick={() => setCreating(true)} className="btn" data-testid="btn-create-flow">
                新建流程
              </button>
            }
          />
        )
      ) : visible.length === 0 ? (
        <EmptyState
          title="没有匹配的流程"
          description={
            tagFilter.size > 0
              ? '当前标签筛选下没有流程：换一批标签，或清除标签筛选试试'
              : runFilter !== 'all'
                ? '当前「上次运行」筛选下没有流程：换个状态，或清除筛选试试'
                : '换个关键词，或切换筛选条件试试'
          }
          action={
            <button
              onClick={() => {
                setQuery('')
                setTagFilter(new Set())
                setRunFilter('all')
              }}
              className="btn"
            >
              清除搜索与筛选
            </button>
          }
        />
      ) : isMobile ? (
        /* M3 手机形态：流程卡网格（恒卡片，无视图切换）——名称/节点数摘要/最近运行/更新时间 + 运行入口（点卡）；
           勾选进批量模式；回收站卡带恢复/彻底删除双钮；更多动作（导出/版本/分享/重命名/归档/删除）走 ActionSheet，
           菜单项复用 menuItemsFor 单一数据源（轨道 §四「同一数据源、双形态渲染」）。 */
        <CardGrid cols={1}>
          {paged.map((f) =>
            filter === 'trash' ? (
              /* H6：回收站卡——不可打开，恢复 / 彻底删除 */
              <div key={f.id} className="card flex flex-col rounded-[14px]! p-3.5 opacity-80" title="已删除的流程：可恢复或彻底删除">
                <div className="flex items-center gap-2">
                  <FlowCardIcon dimmed />
                  <span className="min-w-0 flex-1 truncate text-[15px] font-semibold text-[var(--text)]">{f.name}</span>
                  <span className="badge shrink-0">已删除</span>
                </div>
                <div className="mt-2 text-[11px] text-[var(--text-3)]">删除于 {formatTime(f.deleted_at)}</div>
                <div className="mt-2.5 flex gap-2 border-t border-[var(--border)] pt-2.5">
                  <button type="button" onClick={() => restore(f)} className="btn min-h-[40px] flex-1 text-[12px]" title="恢复到流程列表">
                    恢复
                  </button>
                  <button
                    type="button"
                    onClick={() => setPermanentDeleting(f)}
                    className="btn btn-danger min-h-[40px] flex-1 text-[12px]"
                    title="彻底删除该流程及其全部关联数据，不可恢复"
                  >
                    彻底删除
                  </button>
                </div>
              </div>
            ) : (
              <div
                key={f.id}
                onClick={() => (selected.size > 0 ? toggleSelect(f.id) : navigate(`/flows/${f.id}`))}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    if (selected.size > 0) toggleSelect(f.id)
                    else navigate(`/flows/${f.id}`)
                  }
                }}
                role="link"
                tabIndex={0}
                data-testid={`flow-card-${f.id}`}
                className={`group card card-hover flex cursor-pointer flex-col rounded-[14px]! p-3.5 ${
                  f.archived ? 'opacity-70' : ''
                } ${selected.has(f.id) ? 'border-[var(--accent)]! shadow-[0_0_0_1px_var(--accent)]' : ''}`}
                title="打开流程"
              >
                <div className="flex items-start gap-2">
                  {/* K1：多选勾选（与卡片导航互不干扰） */}
                  <input
                    type="checkbox"
                    checked={selected.has(f.id)}
                    onChange={() => toggleSelect(f.id)}
                    onClick={(e) => e.stopPropagation()}
                    aria-label={`选择 ${f.name}`}
                    data-testid={`flow-check-${f.id}`}
                    className="mt-1 h-5 w-5 shrink-0 cursor-pointer accent-[var(--accent)]"
                  />
                  <FlowCardIcon dimmed={f.archived} />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <Link
                        to={`/flows/${f.id}`}
                        onClick={(e) => e.stopPropagation()}
                        className="truncate text-[15px] font-semibold text-[var(--text)]"
                      >
                        {f.name}
                      </Link>
                      {/* F9：星标收藏（乐观切换 + 置顶） */}
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          toggleStar(f)
                        }}
                        disabled={starring.has(f.id)}
                        title={f.starred ? '取消星标' : '星标收藏（列表置顶）'}
                        aria-label={f.starred ? `取消星标 ${f.name}` : `星标 ${f.name}`}
                        aria-pressed={f.starred}
                        className={`shrink-0 p-1.5 text-base leading-none transition-all duration-150 motion-reduce:transition-none disabled:opacity-40 ${
                          f.starred ? 'text-[var(--warn)]' : 'text-[var(--text-3)] opacity-60'
                        }`}
                      >
                        {f.starred ? '★' : '☆'}
                      </button>
                    </div>
                    {/* 状态徽标 + 版本（与桌面卡片同语义） */}
                    <div className="mt-1 flex items-center gap-1.5">
                      <span className={`badge ${f.current_version ? 'badge-green' : ''}`}>
                        {f.archived ? '已归档' : f.current_version ? f.current_version : '草稿'}
                      </span>
                      {(f.tags ?? []).length > 0 && (
                        <span className="truncate text-[10px] text-[var(--text-3)]" data-testid={`flow-tags-${f.id}`}>
                          {f.tags!.slice(0, 2).join(' · ')}
                          {(f.tags ?? []).length > 2 ? ` +${f.tags!.length - 2}` : ''}
                        </span>
                      )}
                    </div>
                    <p className="mt-1 line-clamp-1 text-xs leading-snug text-[var(--text-3)]">{flowSummary(f.description, f.node_count)}</p>
                  </div>
                </div>
                {/* 底部信息行：最近运行（可点跳监控）+ 更新时间 + ⋯ 更多 */}
                <div className="mt-2.5 flex items-center gap-2 border-t border-[var(--border)] pt-2 text-[11px] text-[var(--text-3)]">
                  {f.last_run_at ? (
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation()
                        navigate(`/monitor?flow_id=${f.id}`)
                      }}
                      title={`${runStatusLabel(f.last_run_status)} · ${formatTime(f.last_run_at)} — 点击查看运行历史`}
                      data-testid={`flow-run-entry-${f.id}`}
                      className="flex min-w-0 items-center gap-1.5 rounded px-0.5 py-0.5 text-[var(--text-2)] active:text-[var(--accent)]"
                    >
                      <span aria-hidden="true" className={`h-1.5 w-1.5 shrink-0 rounded-full ${runDotClass(f.last_run_status)}`} />
                      <span className="truncate">{formatTime(f.last_run_at)}</span>
                    </button>
                  ) : (
                    <span className="shrink-0">未运行</span>
                  )}
                  <span className="ml-auto shrink-0 tnum">更新 {formatTime(f.updated_at)}</span>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation()
                      setSheetFlow(f)
                    }}
                    aria-label={`更多操作 ${f.name}`}
                    data-testid={`flow-more-${f.id}`}
                    className="-mr-1 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-[var(--text-3)] active:bg-[var(--bg-hover)]"
                  >
                    <svg width="15" height="15" viewBox="0 0 14 14" fill="currentColor" aria-hidden>
                      <circle cx="7" cy="2.8" r="1.3" />
                      <circle cx="7" cy="7" r="1.3" />
                      <circle cx="7" cy="11.2" r="1.3" />
                    </svg>
                  </button>
                </div>
              </div>
            ),
          )}
        </CardGrid>
      ) : view === 'list' ? (
        /* Run27-C：表格列表视图——勾选 | 名称（星标/归档/草稿-已发布徽标）| 版本 | 上次运行（N3）| 更新时间 | 操作。
           行点击语义与卡片一致（K1）：有选中时切换勾选防误导航，无选中时打开流程；
           行内交互（勾选/星标/上次运行/操作）均 stopPropagation 互不干扰。 */
        <div className="card overflow-x-clip rounded-[14px]! p-0" data-testid="flows-list">
          <table className="tbl">
            <thead>
              <tr>
                <th className="w-10">
                  {/* 回收站行无勾选（与卡片一致），表头全选同步隐藏 */}
                  {filter !== 'trash' && (
                    <input
                      ref={selectAllHeadRef}
                      type="checkbox"
                      checked={allPagedSelected}
                      onChange={toggleSelectAllPage}
                      aria-label="全选本页"
                      className="h-3.5 w-3.5 cursor-pointer accent-[var(--accent)]"
                    />
                  )}
                </th>
                <th>名称</th>
                <th className="w-20">版本</th>
                <th className="w-52">上次运行</th>
                <th className="w-36">更新时间</th>
                <th className="w-44 text-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {paged.map((f) =>
                filter === 'trash' ? (
                  /* H6：回收站行——不可打开，提供恢复 / 彻底删除 */
                  <tr key={f.id} className="opacity-80" title="已删除的流程：可恢复或彻底删除">
                    <td />
                    <td>
                      <div className="flex min-w-0 items-center gap-2">
                        <span className="truncate font-medium text-[var(--text)]">{f.name}</span>
                        <span className="badge shrink-0">已删除</span>
                      </div>
                    </td>
                    <td>
                      <span className="text-[var(--text-3)]">—</span>
                    </td>
                    <td>
                      <span className="text-[var(--text-3)]">—</span>
                    </td>
                    <td>
                      <span className="tnum whitespace-nowrap text-[12px]">删除于 {formatTime(f.deleted_at)}</span>
                    </td>
                    <td>
                      <div className="flex items-center justify-end gap-1.5">
                        <button
                          type="button"
                          onClick={() => restore(f)}
                          className="btn px-2 py-1 text-[11px]"
                          title="恢复到流程列表，节点/连线/配置原样保留"
                        >
                          恢复
                        </button>
                        <button
                          type="button"
                          onClick={() => setPermanentDeleting(f)}
                          className="btn btn-danger px-2 py-1 text-[11px]"
                          title="彻底删除该流程及其全部关联数据，不可恢复"
                        >
                          彻底删除
                        </button>
                      </div>
                    </td>
                  </tr>
                ) : (
                  <tr
                    key={f.id}
                    onClick={() => (selected.size > 0 ? toggleSelect(f.id) : navigate(`/flows/${f.id}`))}
                    className={`cursor-pointer ${
                      selected.has(f.id) ? 'bg-[color-mix(in_srgb,var(--accent)_7%,transparent)]' : ''
                    }`}
                    title="打开流程"
                  >
                    <td>
                      {/* K1：多选——勾选与行导航互不干扰（checkbox 点击不冒泡） */}
                      <input
                        type="checkbox"
                        checked={selected.has(f.id)}
                        onChange={() => toggleSelect(f.id)}
                        onClick={(e) => e.stopPropagation()}
                        aria-label={`选择 ${f.name}`}
                        data-testid={`flow-check-${f.id}`}
                        className="h-4 w-4 cursor-pointer accent-[var(--accent)]"
                      />
                    </td>
                    <td>
                      <div className="flex min-w-0 flex-col gap-1">
                        <div className="flex min-w-0 items-center gap-2">
                          {/* F9：星标收藏——常显，点击乐观切换 + 置顶重排 */}
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              toggleStar(f)
                            }}
                            disabled={starring.has(f.id)}
                            title={f.starred ? '取消星标' : '星标收藏（列表置顶）'}
                            aria-label={f.starred ? `取消星标 ${f.name}` : `星标 ${f.name}`}
                            aria-pressed={f.starred}
                            className={`shrink-0 text-sm leading-none transition-all duration-150 motion-reduce:transition-none disabled:opacity-40 ${
                              f.starred
                                ? 'text-[var(--warn)] hover:scale-110 hover:text-[var(--warn-dim)]'
                                : 'text-[var(--text-3)] opacity-50 hover:scale-110 hover:text-[var(--warn)] hover:opacity-100'
                            }`}
                          >
                            {f.starred ? '★' : '☆'}
                          </button>
                          <Link
                            to={`/flows/${f.id}`}
                            onClick={(e) => e.stopPropagation()}
                            className="truncate font-medium text-[var(--text)] transition-colors hover:text-[var(--accent-hover)]"
                          >
                            {f.name}
                          </Link>
                          {/* 归档 / 草稿-已发布徽标（版本号在独立列，不重复） */}
                          {f.archived ? (
                            <span className="badge shrink-0">已归档</span>
                          ) : f.current_version ? (
                            <span className="badge badge-green shrink-0">已发布</span>
                          ) : (
                            <span className="badge shrink-0">草稿</span>
                          )}
                        </div>
                        {/* Run31-D：标签 chips（最多展示 3 个） */}
                        {(f.tags ?? []).length > 0 && (
                          <div className="flex flex-wrap items-center gap-1 pl-5" data-testid={`flow-tags-${f.id}`}>
                            {f.tags!.slice(0, 3).map((t) => (
                              <span
                                key={t}
                                data-tag={t}
                                className="max-w-24 truncate rounded-full border border-[var(--border)] bg-[var(--bg2)] px-1.5 py-px text-[10px] leading-4 text-[var(--text-2)]"
                                title={t}
                              >
                                {t}
                              </span>
                            ))}
                            {(f.tags ?? []).length > 3 && (
                              <span className="text-[10px] text-[var(--text-3)]">+{(f.tags ?? []).length - 3}</span>
                            )}
                          </div>
                        )}
                      </div>
                    </td>
                    <td>
                      {f.current_version ? (
                        <span className="font-mono text-[12px] text-[var(--text-2)]">{f.current_version}</span>
                      ) : (
                        <span className="text-[var(--text-3)]">—</span>
                      )}
                    </td>
                    <td>
                      <div className="flex items-center gap-1.5">
                        {/* N3：最近运行——状态徽标 + 时间，点击跳转运行监控并按流程过滤 */}
                        {f.last_run_at ? (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              navigate(`/monitor?flow_id=${f.id}`)
                            }}
                            title={`${runStatusLabel(f.last_run_status)} · ${formatTime(f.last_run_at)} — 点击查看运行历史`}
                            className="flex items-center gap-1.5 rounded px-1 py-0.5 text-[12px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--accent)]"
                          >
                            <span aria-hidden="true" className={`h-1.5 w-1.5 shrink-0 rounded-full ${runDotClass(f.last_run_status)}`} />
                            <span className="whitespace-nowrap">
                              {runStatusLabel(f.last_run_status)} · {formatTime(f.last_run_at)}
                            </span>
                          </button>
                        ) : (
                          <span className="text-[var(--text-3)]">—</span>
                        )}
                        {/* Run44-D：流程统计抽屉入口（仅打开时拉取，列表页无逐行请求） */}
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation()
                            setStatsFlow(f)
                          }}
                          title="查看该流程的运行统计（次数/成功率/平均耗时/最近状态）"
                          data-testid={`flow-stats-btn-${f.id}`}
                          className="rounded px-1.5 py-0.5 text-[11px] text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--accent)]"
                        >
                          统计
                        </button>
                      </div>
                    </td>
                    <td>
                      <span className="tnum whitespace-nowrap text-[12px]">{formatTime(f.updated_at)}</span>
                    </td>
                    <td>
                      <div className="flex items-center justify-end gap-1.5">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation()
                            navigate(`/flows/${f.id}`)
                          }}
                          className="btn px-2 py-1 text-[11px]"
                          title="打开流程编辑器"
                          data-testid={`flow-open-${f.id}`}
                        >
                          编辑
                        </button>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation()
                            setSharing(f)
                          }}
                          className="btn px-2 py-1 text-[11px]"
                          title="管理分享链接"
                        >
                          分享
                        </button>
                        <Menu items={menuItemsFor(f)} />
                      </div>
                    </td>
                  </tr>
                ),
              )}
            </tbody>
          </table>
        </div>
      ) : (
        /* T3 Stagger：卡片级联入场（每项 30ms 延迟）；key 随列表 id 集合变化，使列表重载时重放入场，
           搜索/筛选过程中已挂载卡片保持不动、新匹配卡片自然滑入。
           [&>div:has(.ds-pop)]:z-20：T3 ds-slide-up 包装层因 fill-mode 保留 transform
           形成层叠上下文，会把 Menu 弹层（z-50）困在卡片内、被下一张卡片盖住；
           弹层打开时抬高所在包装层，保证归档/删除等底部项可点。 */
        <Stagger
          key={flows.map((f) => f.id).join(',')}
          delay={30}
          variant="slide-up"
          className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 [&>div:has(.ds-pop)]:z-20"
        >
          {paged.map((f) =>
            filter === 'trash' ? (
              /* H6：回收站卡片——不可打开，提供恢复 / 彻底删除 */
              <div
                key={f.id}
                className="group card flex h-full flex-col rounded-[14px]! p-4 opacity-80"
                title="已删除的流程：可恢复或彻底删除"
              >
                <div className="flex items-start gap-3">
                  <FlowCardIcon dimmed />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-start justify-between gap-2">
                      <span className="truncate text-[15px] font-semibold text-[var(--text)]">{f.name}</span>
                      <span className="badge shrink-0">已删除</span>
                    </div>
                    <p className="mt-1.5 line-clamp-2 min-h-[2em] text-xs leading-snug text-[var(--text-3)]">
                      {f.description || '暂无描述'}
                    </p>
                    <div className="mt-3 border-t border-[var(--border)] pt-2.5 text-[11px] text-[var(--text-3)]">
                      <span className="truncate">
                        #{f.id} · 删除于 {formatTime(f.deleted_at)}
                      </span>
                    </div>
                    <div className="mt-2.5 flex gap-2">
                      <button
                        type="button"
                        onClick={() => restore(f)}
                        className="btn flex-1 px-2 py-1 text-[11px]"
                        title="恢复到流程列表，节点/连线/配置原样保留"
                      >
                        恢复
                      </button>
                      <button
                        type="button"
                        onClick={() => setPermanentDeleting(f)}
                        className="btn btn-danger flex-1 px-2 py-1 text-[11px]"
                        title="彻底删除该流程及其全部关联数据，不可恢复"
                      >
                        彻底删除
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            ) : (
            <div
              key={f.id}
              onClick={() => (selected.size > 0 ? toggleSelect(f.id) : navigate(`/flows/${f.id}`))}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  if (selected.size > 0) toggleSelect(f.id)
                  else navigate(`/flows/${f.id}`)
                }
              }}
              role="link"
              tabIndex={0}
              data-testid={`flow-card-${f.id}`}
              className={`group card card-hover flex h-full cursor-pointer flex-col rounded-[14px]! p-4 ${
                f.archived ? 'opacity-70' : ''
              } ${selected.has(f.id) ? 'border-[var(--accent)]! shadow-[0_0_0_1px_var(--accent)]' : ''}`}
              title="打开流程"
            >
              <div className="flex items-start gap-3">
                {/* K1：多选——勾选与卡片导航互不干扰（checkbox 点击不冒泡） */}
                <input
                  type="checkbox"
                  checked={selected.has(f.id)}
                  onChange={() => toggleSelect(f.id)}
                  onClick={(e) => e.stopPropagation()}
                  aria-label={`选择 ${f.name}`}
                  data-testid={`flow-check-${f.id}`}
                  className="mt-0.5 h-4 w-4 shrink-0 cursor-pointer accent-[var(--accent)]"
                />
                <FlowCardIcon dimmed={f.archived} />
                <div className="min-w-0 flex-1">
                  <div className="flex items-start justify-between gap-2">
                    <Link
                      to={`/flows/${f.id}`}
                      onClick={(e) => e.stopPropagation()}
                      className="truncate text-[15px] font-semibold text-[var(--text)] transition-colors hover:text-[var(--accent-hover)]"
                    >
                      {f.name}
                    </Link>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {/* F9：星标收藏——常显，点击乐观切换 + 置顶重排 */}
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          toggleStar(f)
                        }}
                        disabled={starring.has(f.id)}
                        title={f.starred ? '取消星标' : '星标收藏（列表置顶）'}
                        aria-label={f.starred ? `取消星标 ${f.name}` : `星标 ${f.name}`}
                        aria-pressed={f.starred}
                        className={`shrink-0 rounded p-0.5 text-sm leading-none transition-all duration-150 motion-reduce:transition-none disabled:opacity-40 ${
                          f.starred
                            ? 'text-[var(--warn)] hover:scale-110 hover:text-[var(--warn-dim)]'
                            : 'text-[var(--text-3)] opacity-50 hover:scale-110 hover:text-[var(--warn)] hover:opacity-100'
                        }`}
                      >
                        {f.starred ? '★' : '☆'}
                      </button>
                      <span className="flex items-center gap-1.5">
                        <span
                          aria-hidden="true"
                          className={`h-1.5 w-1.5 rounded-full ${
                            f.archived ? 'bg-[var(--text-3)]' : f.current_version ? 'bg-[var(--ok)]' : 'bg-[var(--warn)]'
                          }`}
                        />
                        <span className={`badge ${f.current_version ? 'badge-green' : ''}`}>
                          {f.archived ? '已归档' : f.current_version ? f.current_version : '草稿'}
                        </span>
                      </span>
                      {/* 行内操作：hover / 键盘聚焦时才淡入 */}
                      <div className="flex items-center gap-1 opacity-0 transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100 motion-reduce:transition-none">
                        {/* H3（A3-2）：⋮ 单入口拆出独立「复制」钮——一键复制为副本免进菜单 */}
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation()
                            duplicate(f)
                          }}
                          title="复制为副本"
                          aria-label={`复制为副本 ${f.name}`}
                          data-copy-flow
                          className="shrink-0 rounded p-0.5 text-sm leading-none text-[var(--text-3)] transition-all duration-150 hover:scale-110 hover:text-[var(--text)] hover:opacity-100 motion-reduce:transition-none"
                        >
                          <svg width="13" height="13" viewBox="0 0 16 16" fill="none">
                            <path d="M5 5h9v9H5z M2 11V2h9" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                          </svg>
                        </button>
                        <Menu items={menuItemsFor(f)} />
                      </div>
                    </div>
                  </div>
                  {/* AFFiNE-M1：摘要行——description 非空直接显示；为空按节点数自动摘要（如「N 个节点」） */}
                  <p className="mt-1.5 line-clamp-2 min-h-[2em] text-xs leading-snug text-[var(--text-3)]">
                    {flowSummary(f.description, f.node_count)}
                  </p>
                  {/* Run31-D：标签 chips（最多展示 4 个，超出折叠计数） */}
                  {(f.tags ?? []).length > 0 && (
                    <div className="mt-1.5 flex flex-wrap items-center gap-1" data-testid={`flow-tags-${f.id}`}>
                      {f.tags!.slice(0, 4).map((t) => (
                        <span
                          key={t}
                          data-tag={t}
                          className="max-w-28 truncate rounded-full border border-[var(--border)] bg-[var(--bg2)] px-1.5 py-px text-[10px] leading-4 text-[var(--text-2)]"
                          title={t}
                        >
                          {t}
                        </span>
                      ))}
                      {(f.tags ?? []).length > 4 && (
                        <span className="text-[10px] text-[var(--text-3)]">+{(f.tags ?? []).length - 4}</span>
                      )}
                    </div>
                  )}
                  {/* N3：最近运行——整行可点击（状态徽标 ok 绿 / error 红 / cancelled 灰 + 相对时间），点击跳转运行监控并按流程过滤 */}
                  <div className="mt-2 flex items-center gap-1.5 text-[11px]">
                    {f.last_run_at ? (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          navigate(`/monitor?flow_id=${f.id}`)
                        }}
                        title={`${runStatusLabel(f.last_run_status)} · ${formatTime(f.last_run_at)} — 点击查看运行历史`}
                        className="flex min-w-0 items-center gap-1.5 rounded px-1 py-0.5 text-[var(--text-2)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--accent)]"
                      >
                        <span className="text-[var(--text-3)]">最近运行</span>
                        <span aria-hidden="true" className={`h-1.5 w-1.5 shrink-0 rounded-full ${runDotClass(f.last_run_status)}`} />
                        <span className="truncate">
                          {runStatusLabel(f.last_run_status)} · {formatTime(f.last_run_at)}
                        </span>
                      </button>
                    ) : (
                      <>
                        <span className="text-[var(--text-3)]">最近运行</span>
                        <span className="text-[var(--text-3)]">—</span>
                      </>
                    )}
                    {/* Run44-D：流程统计抽屉入口（仅打开时拉取，列表页无逐行请求） */}
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation()
                        setStatsFlow(f)
                      }}
                      title="查看该流程的运行统计（次数/成功率/平均耗时/最近状态）"
                      data-testid={`flow-stats-btn-${f.id}`}
                      className="ml-auto shrink-0 rounded px-1.5 py-0.5 text-[11px] text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--accent)]"
                    >
                      统计
                    </button>
                  </div>
                  <div className="mt-3 flex items-center justify-between gap-2 border-t border-[var(--border)] pt-2.5 text-[11px] text-[var(--text-3)]">
                    <span className="truncate" title={`创建 ${f.created_at ?? '—'} · 更新 ${f.updated_at ?? '—'}`}>
                      创建 {formatTime(f.created_at)} · 更新 {formatTime(f.updated_at)}

                    </span>
                    {f.current_version && !f.archived && (
                      <button
                        onClick={(e) => {
                          e.stopPropagation()
                          copyEndpoint(f)
                        }}
                        className={`shrink-0 rounded-md border px-1.5 py-0.5 text-[10px] transition-all duration-150 motion-reduce:transition-none ${
                          copiedId === f.id
                            ? 'border-[color-mix(in_srgb,var(--ok)_40%,transparent)] bg-[var(--ok-soft)] text-[var(--text-ok)] opacity-100'
                            : 'border-[var(--border)] bg-[var(--bg2)] text-[var(--text-3)] opacity-0 hover:text-[var(--text)] group-hover:opacity-100 focus-visible:opacity-100'
                        }`}
                        title="复制开放端口调用地址"
                      >
                        {copiedId === f.id ? '已复制 ✓' : '复制调用地址'}
                      </button>
                    )}
                  </div>
                </div>
              </div>
            </div>
            )
          )}
        </Stagger>
      )}

      {/* M3 手机页头「更多」菜单：导入 / 分享管理 / 通知订阅 / 从模板新建（桌面仍为顶栏平铺按钮） */}
      {isMobile && (
        <ActionSheet
          open={moreOpen}
          title="流程操作"
          onClose={() => setMoreOpen(false)}
          actions={[
            { label: importing ? '导入中…' : '导入流程包', disabled: importing, onSelect: () => importRef.current?.click() },
            { label: '分享管理', onSelect: () => setSharesOpen(true) },
            { label: '通知订阅', disabled: subBusy, onSelect: openSubDialog },
            { label: '从模板新建', onSelect: () => setPickerOpen(true) },
          ]}
        />
      )}

      {/* M3 手机流程卡「更多」ActionSheet：菜单项复用 menuItemsFor 单一数据源（与桌面 ⋮ 菜单零漂移） */}
      <ActionSheet
        open={!!sheetFlow}
        title={sheetFlow?.name}
        onClose={() => setSheetFlow(null)}
        actions={
          sheetFlow
            ? menuItemsFor(sheetFlow).map((it) => ({ label: it.label, danger: it.danger, onSelect: it.onClick }))
            : []
        }
      />

      {/* 从模板新建（C3：场景模板库） */}
      <TemplatePickerModal
        open={pickerOpen}
        mode="create"
        busy={busy}
        onClose={() => setPickerOpen(false)}
        onPick={createFromTemplate}
      />

      {/* S1 分页：仅当超过每页条数时显示（条数来自设置页偏好） */}
      {visible.length > pageSize && (
        <div className="mt-4 flex items-center justify-between text-xs text-[var(--text-3)]">
          <span>
            共 {visible.length} 条 · 第 {page} / {totalPages} 页（每页 {pageSize} 条，可在「设置 → 偏好」调整）
          </span>
          <div className="flex items-center gap-2">
            <button className="btn px-2.5 py-1 text-[11px]" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
              上一页
            </button>
            <button
              className="btn px-2.5 py-1 text-[11px]"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => p + 1)}
            >
              下一页
            </button>
          </div>
        </div>
      )}

      {/* 重命名 */}
      {renaming && (
        <Modal
          title="重命名流程"
          width={400}
          onClose={() => setRenaming(null)}
          footer={
            <>
              <button onClick={() => setRenaming(null)} className="btn">
                取消
              </button>
              <button onClick={doRename} disabled={!renameText.trim()} className="btn btn-primary">
                保存
              </button>
            </>
          }
        >
          <input
            className="input"
            value={renameText}
            autoFocus
            onChange={(e) => setRenameText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') doRename()
            }}
            placeholder="新的流程名称"
          />
        </Modal>
      )}

      {/* Run38-D：导入预览确认（dry-run 展示最终名/节点数/警告/重映射 → 确认才落库） */}
      {importPreview && (
        <Modal
          title="确认导入流程"
          width={560}
          onClose={closeImportPreview}
          footer={
            <>
              <button className="btn" onClick={closeImportPreview} disabled={importing} data-testid="import-preview-cancel">
                取消
              </button>
              <button className="btn btn-primary" onClick={confirmImport} disabled={importing} data-testid="import-preview-confirm">
                {importing ? '导入中…' : '确认导入'}
              </button>
            </>
          }
        >
          <div className="space-y-3" data-testid="import-preview-modal">
            {/* 概要：名称 / 节点数 / 描述 / 标签 */}
            <div className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] p-3">
              <div className="flex items-baseline justify-between gap-3">
                <div className="min-w-0">
                  <div className="text-[11px] text-[var(--text-3)]">名称（重名自动加后缀）</div>
                  <div className="truncate text-[14px] font-semibold text-[var(--text)]" data-testid="import-preview-name">
                    {importPreview.name}
                  </div>
                </div>
                <div className="shrink-0 text-right">
                  <div className="text-[11px] text-[var(--text-3)]">节点数</div>
                  <div className="tnum text-[14px] font-semibold text-[var(--text)]" data-testid="import-preview-node-count">
                    {importPreview.node_count}
                  </div>
                </div>
              </div>
              <div className="mt-2 text-[12px] leading-5 text-[var(--text-2)]">
                <span className="text-[var(--text-3)]">描述：</span>
                <span data-testid="import-preview-desc">{importPreview.description || '—'}</span>
              </div>
              {importPreview.tags.length > 0 && (
                <div className="mt-2 flex flex-wrap items-center gap-1" data-testid="import-preview-tags">
                  {importPreview.tags.map((t) => (
                    <span
                      key={t}
                      className="max-w-28 truncate rounded-full border border-[var(--border)] bg-[var(--bg-panel)] px-1.5 py-px text-[10px] leading-4 text-[var(--text-2)]"
                      title={t}
                    >
                      {t}
                    </span>
                  ))}
                </div>
              )}
            </div>

            {/* 数据源引用重映射明细 */}
            {importPreview.datasource_remaps.length > 0 && (
              <div>
                <div className="mb-1 text-[12px] font-medium text-[var(--text-2)]">数据源引用</div>
                <ul className="max-h-28 space-y-1 overflow-y-auto rounded-lg border border-[var(--border)] bg-[var(--bg2)] p-2 text-[12px]" data-testid="import-preview-remaps">
                  {importPreview.datasource_remaps.map((r, i) => (
                    <li key={i} className="flex items-baseline justify-between gap-3">
                      <span className="truncate text-[var(--text-2)]">{r.from}</span>
                      <span
                        className={`shrink-0 ${r.to === '（已跳过）' ? 'font-medium text-[var(--text-danger)]' : 'text-[var(--text-ok)]'}`}
                        data-testid="import-preview-remap-to"
                      >
                        → {r.to}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {/* 警告完整列表（脱敏擦除/数据源重置/名称冲突等逐条） */}
            <div>
              <div className="mb-1 text-[12px] font-medium text-[var(--text-2)]">
                导入前提示{importPreview.warnings.length > 0 ? `（${importPreview.warnings.length}）` : ''}
              </div>
              {importPreview.warnings.length === 0 ? (
                <div className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] p-2 text-[12px] text-[var(--text-3)]" data-testid="import-preview-no-warnings">
                  无警告：数据源引用将原样保留，导入后可直接运行。
                </div>
              ) : (
                <ul className="max-h-40 space-y-1 overflow-y-auto rounded-lg border border-[var(--border)] bg-[var(--bg2)] p-2 text-[12px]" data-testid="import-preview-warnings">
                  {importPreview.warnings.map((w, i) => (
                    <li key={i} className="flex items-start gap-2 text-[var(--text-2)]">
                      <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--warn)]" />
                      <span>{w.message}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </Modal>
      )}

      {/* 删除确认（H6：软删除 → 移入回收站，可恢复） */}
      {deleting && (
        <ConfirmDialog
          title="删除流程"
          message={`将流程「${deleting.name}」移入回收站？其所有版本、绑定 API Key 与运行历史都会保留，可随时恢复；彻底删除前不会丢失数据。`}
          confirmText="移入回收站"
          danger
          onConfirm={() => remove(deleting)}
          onClose={() => setDeleting(null)}
        />
      )}

      {/* H6：回收站彻底删除确认（不可恢复） */}
      {permanentDeleting && (
        <ConfirmDialog
          title="彻底删除流程"
          message={`彻底删除流程「${permanentDeleting.name}」？其所有版本、运行历史与绑定的 API Key 将一并删除，此操作不可恢复。`}
          confirmText="彻底删除"
          danger
          onConfirm={() => permanentRemove(permanentDeleting)}
          onClose={() => setPermanentDeleting(null)}
        />
      )}

      {/* K1：批量删除确认——列出全部选中名称（可滚动），删除计数以后端返回为准 */}
      {batchDeleting && (
        <ConfirmDialog
          title={`批量删除 ${selected.size} 个流程`}
          message={
            <div>
              <p>将删除以下流程（所有版本与绑定的 API Key 将一并删除，且不可恢复）：</p>
              <ul className="mt-2 max-h-44 space-y-1 overflow-y-auto rounded-md border border-[var(--border)] bg-[var(--bg2)] p-2 text-xs">
                {[...selected]
                  .map((id) => flows.find((f) => f.id === id))
                  .filter((f): f is FlowItem => Boolean(f))
                  .map((f) => (
                    <li key={f.id} className="truncate text-[var(--text-2)]">
                      {f.name}
                    </li>
                  ))}
              </ul>
            </div>
          }
          confirmText={`删除 ${selected.size} 个流程`}
          danger
          onConfirm={batchRemove}
          onClose={() => setBatchDeleting(false)}
        />
      )}

      {/* Run34-D：批量打标签/移除标签——chips 输入（回车/逗号提交、× 删除、去重）+ 模式选择（添加/移除/覆盖） */}
      {batchTagOpen && (
        <Modal
          title={`批量打标签 · ${selected.size} 个流程`}
          width={480}
          onClose={() => !batchBusy && setBatchTagOpen(false)}
          footer={
            <>
              <button onClick={() => setBatchTagOpen(false)} disabled={batchBusy} className="btn">
                取消
              </button>
              <button
                onClick={applyBatchTags}
                disabled={batchBusy || (batchTagMode !== 'set' && batchTagList.length === 0)}
                data-testid="batch-tag-confirm"
                className="btn btn-primary"
              >
                {batchBusy
                  ? '处理中…'
                  : batchTagMode === 'add'
                    ? `添加标签（${batchTagList.length}）`
                    : batchTagMode === 'remove'
                      ? `移除标签（${batchTagList.length}）`
                      : batchTagList.length
                        ? `覆盖为（${batchTagList.length}）`
                        : '清空全部标签'}
              </button>
            </>
          }
        >
          <div className="flex flex-col gap-3" data-testid="batch-tag-modal">
            <div>
              <span className="label">模式</span>
              <Segmented<'add' | 'remove' | 'set'>
                value={batchTagMode}
                onChange={setBatchTagMode}
                testIdPrefix="batch-tag-mode"
                options={[
                  { value: 'add', label: '添加' },
                  { value: 'remove', label: '移除' },
                  { value: 'set', label: '覆盖' },
                ]}
              />
              <p className="mt-1 text-[11px] text-[var(--text-3)]">
                {batchTagMode === 'add' && '给选中流程合并追加这些标签（已有则跳过）。'}
                {batchTagMode === 'remove' && '从选中流程移除这些标签（没有则跳过）。'}
                {batchTagMode === 'set' && '把选中流程的标签整体替换为下列标签（留空 = 清空全部标签）。'}
              </p>
            </div>
            <div>
              <span className="label">标签（回车/逗号添加，可多选）</span>
              <div className="flex min-h-8 flex-wrap items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--bg2)] p-1.5">
                {batchTagList.map((t) => (
                  <span
                    key={t}
                    data-testid={`batch-tag-chip-${t}`}
                    className="flex shrink-0 items-center gap-0.5 rounded-full border border-[var(--border)] bg-[var(--bg3)] py-px pl-2 pr-0.5 text-[11px] text-[var(--text-2)]"
                  >
                    {t}
                    <button
                      type="button"
                      onClick={() => removeBatchTag(t)}
                      aria-label={`删除标签 ${t}`}
                      title="删除标签"
                      className="rounded-full p-0.5 leading-none text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--danger)]"
                    >
                      <svg width="8" height="8" viewBox="0 0 9 9" fill="none">
                        <path d="M2 2L7 7M7 2L2 7" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                      </svg>
                    </button>
                  </span>
                ))}
                <input
                  value={batchTagInput}
                  onChange={(e) => setBatchTagInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ',') {
                      e.preventDefault()
                      commitBatchTagInput()
                    } else if (e.key === 'Backspace' && !batchTagInput && batchTagList.length) {
                      removeBatchTag(batchTagList[batchTagList.length - 1])
                    }
                  }}
                  onBlur={commitBatchTagInput}
                  placeholder={batchTagList.length ? '' : '输入标签后回车或逗号添加'}
                  title="输入标签后回车或逗号添加；× 删除；重复/空白自动忽略"
                  data-testid="batch-tag-input"
                  className="min-w-28 flex-1 rounded-full border border-dashed border-[var(--border)] bg-transparent px-2 py-0.5 text-[11px] text-[var(--text)] placeholder:text-[var(--text-3)] focus:border-[var(--accent)] focus:outline-none"
                />
              </div>
              {/* 快捷选择：从当前可见流程的既有标签中点选（点已选中的取消） */}
              {barTags.length > 0 && (
                <div className="mt-1.5 flex flex-wrap items-center gap-1">
                  <span className="text-[10px] text-[var(--text-3)]">既有标签</span>
                  {barTags.map((t) => (
                    <button
                      key={t}
                      type="button"
                      onClick={() => toggleBatchTag(t)}
                      aria-pressed={batchTagList.includes(t)}
                      data-testid={`batch-tag-suggest-${t}`}
                      className={`rounded-full border px-2 py-px text-[10px] transition-colors ${
                        batchTagList.includes(t)
                          ? 'border-[var(--accent)] bg-[color-mix(in_srgb,var(--accent)_15%,transparent)] text-[var(--text-info)]'
                          : 'border-[var(--border)] bg-[var(--bg2)] text-[var(--text-2)] hover:border-[var(--border-strong)] hover:text-[var(--text)]'
                      }`}
                    >
                      {t}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </Modal>
      )}

      {/* Run44-E：标签管理弹窗——全量标签清单（标签名 + 流程数 + 行内重命名 + 删除二次确认） */}
      {tagManageOpen && (
        <Modal
          title={`管理标签（${allTags.length}）`}
          width={540}
          onClose={() => !tagManageBusy && setTagManageOpen(false)}
          footer={
            <>
              <button onClick={() => setTagManageOpen(false)} disabled={tagManageBusy} className="btn">
                关闭
              </button>
              <button
                onClick={() => {
                  setRenamingTag(null)
                  setRenameTagInput('')
                  refreshTagList()
                }}
                disabled={tagManageBusy}
                className="btn"
              >
                刷新
              </button>
            </>
          }
        >
          <div className="flex max-h-[46vh] flex-col gap-1.5 overflow-y-auto" data-testid="tag-manage-modal">
            {allTags.length === 0 && (
              <p className="py-8 text-center text-[12px] text-[var(--text-3)]">
                暂无标签——流程上打的标签会在这里汇总，可统一重命名或删除。
              </p>
            )}
            {allTags.map(({ tag, count }) => (
              <div
                key={tag}
                data-testid={`tag-manage-row-${tag}`}
                className="flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-2.5 py-1.5"
              >
                {renamingTag === tag ? (
                  <>
                    <input
                      autoFocus
                      value={renameTagInput}
                      onChange={(e) => setRenameTagInput(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') submitTagRename(tag)
                        else if (e.key === 'Escape') {
                          setRenamingTag(null)
                          setRenameTagInput('')
                        }
                      }}
                      data-testid="tag-manage-rename-input"
                      placeholder="新标签名"
                      className="input min-w-0 flex-1 py-1 text-[12px]"
                    />
                    <span className="tnum shrink-0 text-[11px] text-[var(--text-3)]">{count} 个流程</span>
                    <button
                      onClick={() => submitTagRename(tag)}
                      disabled={tagManageBusy || !renameTagInput.trim() || renameTagInput.trim() === tag}
                      data-testid="tag-manage-rename-confirm"
                      className="btn btn-primary px-2.5 py-1 text-[11px]"
                    >
                      {tagManageBusy ? '处理中…' : '保存'}
                    </button>
                    <button
                      onClick={() => {
                        setRenamingTag(null)
                        setRenameTagInput('')
                      }}
                      disabled={tagManageBusy}
                      className="btn px-2.5 py-1 text-[11px]"
                    >
                      取消
                    </button>
                  </>
                ) : (
                  <>
                    <span className="min-w-0 flex-1 truncate text-[12px] text-[var(--text)]" title={tag}>
                      {tag}
                    </span>
                    <span className="tnum shrink-0 text-[11px] text-[var(--text-3)]">{count} 个流程</span>
                    <button
                      onClick={() => {
                        setRenamingTag(tag)
                        setRenameTagInput(tag)
                      }}
                      disabled={tagManageBusy}
                      data-testid={`tag-manage-rename-${tag}`}
                      className="btn px-2 py-0.5 text-[11px]"
                      title={`把「${tag}」重命名为其他标签（已有同名标签则合并计数）`}
                    >
                      重命名
                    </button>
                    <button
                      onClick={() => setDeletingTag({ tag, count })}
                      disabled={tagManageBusy}
                      data-testid={`tag-manage-delete-${tag}`}
                      className="btn px-2 py-0.5 text-[11px] text-[var(--danger)] hover:bg-[color-mix(in_srgb,var(--danger)_10%,transparent)]"
                      title={`从所有流程移除「${tag}」`}
                    >
                      删除
                    </button>
                  </>
                )}
              </div>
            ))}
          </div>
        </Modal>
      )}
      {/* Run44-E：删除标签二次确认（danger 按钮，仿批量删除/导入确认先例） */}
      {deletingTag && (
        <ConfirmDialog
          title="删除标签"
          message={
            <>
              确定从<strong className="mx-1 text-[var(--text)]">全部 {deletingTag.count} 个流程</strong>
              移除标签「{deletingTag.tag}」？流程本身不受影响，但该操作不可撤销。
            </>
          }
          confirmText="删除"
          danger
          onConfirm={() => confirmDeleteTag(deletingTag.tag)}
          onClose={() => setDeletingTag(null)}
        />
      )}

      {/* Run41-F：通知按流程订阅——流程列表多选 + 保存（空 = 全收） */}
      {subOpen && (
        <Modal
          title="通知订阅"
          width={520}
          onClose={() => !subBusy && setSubOpen(false)}
          footer={
            <>
              <button onClick={() => setSubOpen(false)} disabled={subBusy} className="btn">
                取消
              </button>
              <button
                onClick={saveSubscriptions}
                disabled={subBusy}
                data-testid="notify-sub-save"
                className="btn btn-primary"
              >
                {subBusy ? '保存中…' : '保存'}
              </button>
            </>
          }
        >
          <div className="flex flex-col gap-3" data-testid="notify-sub-modal">
            <p className="text-xs text-[var(--text-3)]">
              只接收勾选流程的失败通知（含开放端口运行失败 / 定时任务失败）。
              不勾选任何流程 = 接收全部（默认，存量行为不变）。
            </p>
            <div className="max-h-80 overflow-y-auto rounded-lg border border-[var(--border)] bg-[var(--bg2)]">
              {subAllFlows.length === 0 ? (
                <div className="p-4 text-center text-xs text-[var(--text-3)]">暂无流程</div>
              ) : (
                subAllFlows.map((f) => (
                  <label
                    key={f.id}
                    className="flex cursor-pointer items-center gap-2 border-b border-[var(--border)] px-3 py-2 text-[13px] text-[var(--text)] last:border-b-0 hover:bg-[var(--bg-hover)]"
                  >
                    <input
                      type="checkbox"
                      checked={subSelected.has(f.id)}
                      onChange={() => toggleSubFlow(f.id)}
                      data-testid={`notify-sub-flow-${f.id}`}
                      className="h-3.5 w-3.5 cursor-pointer accent-[var(--accent)]"
                    />
                    <span className="truncate">{f.name}</span>
                    <span className="tnum ml-auto shrink-0 text-[11px] text-[var(--text-3)]">#{f.id}</span>
                  </label>
                ))
              )}
            </div>
            <div className="flex items-center justify-between text-[11px] text-[var(--text-3)]">
              <span>
                已选 <span className="tnum font-semibold text-[var(--accent)]">{subSelected.size}</span> 个流程
              </span>
              <button
                type="button"
                onClick={() => setSubSelected(new Set())}
                disabled={subBusy}
                className="text-[var(--text-2)] underline-offset-2 hover:text-[var(--text)] hover:underline"
              >
                清空（恢复全收）
              </button>
            </div>
          </div>
        </Modal>
      )}

      {/* 模板库（Run 12） */}
      {templateOpen && (
        <Modal
          title="从模板新建流程"
          width={640}
          onClose={() => setTemplateOpen(false)}
          footer={
            <button onClick={() => setTemplateOpen(false)} className="btn">
              取消
            </button>
          }
        >
          <div className="grid gap-3 sm:grid-cols-2">
            {getAllTemplates().map((tpl) => (
              <button
                key={tpl.key}
                onClick={() => createFromLegacyTemplate(tpl.key)}
                disabled={tplBusy}
                className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] p-3 text-left transition-colors hover:border-[color-mix(in_srgb,var(--accent)_50%,transparent)] hover:bg-[var(--bg3)] disabled:opacity-50"
              >
                <div className="text-[13px] font-semibold text-[var(--text)]">{tpl.name}</div>
                <div className="mt-0.5 text-[11px] leading-snug text-[var(--text-3)]">{tpl.description}</div>
              </button>
            ))}
          </div>
        </Modal>
      )}

      {/* X2：版本历史弹窗——版本列表 + 当前版本标记 + diff 对比 + 每行回滚（复用编辑器同款弹窗） */}
      {versionsFlow && (
        <VersionHistoryModal
          flowId={versionsFlow.id}
          versions={flowVersions}
          currentVersion={versionsFlow.current_version}
          onClose={() => setVersionsFlow(null)}
          onRollback={(v) => setRollbackTarget({ flow: versionsFlow, version: v })}
        />
      )}

      {/* X2：回滚二次确认（仿删除确认样式）——回滚 = 覆盖当前 DSL 并发布 vN+1，历史版本保留；
          Run42-C：版本说明可选，缺省服务端自动「回滚至 vX」 */}
      {rollbackTarget && (
        <ConfirmDialog
          title="回滚到此版本？"
          message={
            <div className="space-y-2">
              <p>
                将流程「{rollbackTarget.flow.name}」回滚到 {rollbackTarget.version}？回滚会用该版本的流程定义覆盖当前内容，并立即发布为新版本（历史版本原样保留，可随时再回滚）。
              </p>
              <input
                data-testid="run42c-rollback-note"
                className="input w-full"
                placeholder="版本说明（可选），不填默认「回滚至 vX」"
                maxLength={500}
                value={rollbackNote}
                onChange={(e) => setRollbackNote(e.target.value)}
              />
            </div>
          }
          confirmText="回滚并发布"
          onConfirm={() => {
            setRollbackTarget(null)
            doRollback()
          }}
          onClose={() => {
            setRollbackTarget(null)
            setRollbackNote('')
          }}
        />
      )}

      {/* 生成分享链接（C2：只读、有效期可配置 1～365 天或长期有效、可撤销） */}
      {sharing && (
        <ShareDialog
          flowId={sharing.id}
          flowName={sharing.name}
          onClose={() => setSharing(null)}
          onChanged={(m) => toast.success(m)}
        />
      )}

      {/* H5：分享管理一览（全部活跃分享 + 过期倒计时 + 一键撤销） */}
      {sharesOpen && <SharesDialog onClose={() => setSharesOpen(false)} onChanged={(m) => toast.success(m)} />}

      {/* Run44-D：流程统计抽屉（打开时拉取该流程 /stats，列表页无逐行请求） */}
      {statsFlow && <FlowStatsDrawer flow={statsFlow} onClose={() => setStatsFlow(null)} />}
    </div>
  )
}
