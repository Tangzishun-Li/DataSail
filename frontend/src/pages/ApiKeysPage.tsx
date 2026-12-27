import { Fragment, useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { apiKeyApi, flowApi, openApiUrl } from '../api/client'
import { ActionSheet } from '../components/ActionSheet'
import { BatchActionBar } from '../components/BatchActionBar'
import { CardGrid } from '../components/CardGrid'
import EmptyState from '../components/EmptyState'
import { MobilePageHeader } from '../components/MobilePageHeader'
import { LoadError, TableSkeleton } from '../components/Skeleton'
import { ConfirmDialog, Modal, MultiSelect, Select } from '../components/ui'
import { copyText } from '../lib/clipboard'
import { useMediaQuery } from '../lib/mobile'
import { fmtTime, parseServerTime } from '../lib/time'
import { toast } from '../lib/toast'
import DebugDrawer from '../components/DebugDrawer'
import type { ApiKeyItem, ApiKeyRunItem, ApiKeyUsageItem } from '../types'

const EMPTY_FORM = {
  name: '',
  flow_id: '',
  flow_ids: [] as number[],
  // Run35-D：作用域模式——single = 旧单流程（flow_id），multi = 多流程白名单（flow_ids）
  scope_mode: 'single' as 'single' | 'multi',
  rate_limit_per_minute: 60,
  expires_at: '',
  allow_ips: '',
}

/** 服务端时间串 → datetime-local 输入框值（本地时区） */
const toLocalInput = (iso: string) => {
  const d = parseServerTime(iso)
  if (!d) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

const DAY_MS = 24 * 3600 * 1000
const EXPIRY_WINDOW_MS = 7 * DAY_MS
/** Run20-C：状态筛选选项（valid = 未过期含永久，与 expiryState kind 对应） */
const STATUS_FILTERS: { value: 'all' | 'valid' | 'soon' | 'expired'; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'valid', label: '有效' },
  { value: 'soon', label: '即将过期' },
  { value: 'expired', label: '已过期' },
]
/** 顶部预警条关闭标记（sessionStorage，仅本次会话记住） */
const BANNER_KEY = 'apikeys_expiry_banner_dismissed'

/** H2：服务端时间串 → 相对时间（刚刚 / N 分钟前 / N 小时前 / 昨天 / M月D日） */
function relativeTime(iso: string): string {
  const d = parseServerTime(iso)
  if (!d) return '—'
  const diff = Date.now() - d.getTime()
  if (diff < 60 * 1000) return '刚刚'
  if (diff < 3600 * 1000) return `${Math.floor(diff / 60000)} 分钟前`
  if (diff < DAY_MS) return `${Math.floor(diff / 3600000)} 小时前`
  if (diff < 2 * DAY_MS) return '昨天'
  return `${d.getMonth() + 1}月${d.getDate()}日`
}

/** 过期预警：7 天内 → soon（黄徽章），已过期 → expired（红徽章），永久 → none */
function expiryState(k: ApiKeyItem): { kind: 'none' | 'ok' | 'soon' | 'expired'; days?: number } {
  if (!k.expires_at) return { kind: 'none' }
  const ms = (parseServerTime(k.expires_at)?.getTime() ?? 0) - Date.now()
  if (ms < 0) return { kind: 'expired' }
  if (ms <= EXPIRY_WINDOW_MS) return { kind: 'soon', days: Math.max(1, Math.ceil(ms / DAY_MS)) }
  return { kind: 'ok' }
}

/** Run35-D：Key 可调用的首个流程 id（测试调用/调试台定位用）：白名单优先，其次旧 flow_id */
const scopeFlowId = (k: ApiKeyItem | null | undefined): number | null => {
  if (!k) return null
  const ids = k.flow_ids || []
  if (ids.length > 0) return ids[0]
  return k.flow_id
}

/** Run35-D：作用域展示——白名单（flow_ids）解析为流程名（最多 2 个 +N，title 全量），否则旧单流程 / 全部 */
function scopeChip(k: ApiKeyItem, flows: any[]) {
  const ids = k.flow_ids || []
  if (ids.length > 0) {
    const names = ids.map((id) => flows.find((f) => f.id === id)?.name || `#${id}`)
    const shown = names.slice(0, 2)
    return (
      <span className="code-chip" data-testid="run35d-scope-whitelist" title={names.join('，')}>
        白名单 {shown.join('、')}
        {names.length > shown.length ? ` +${names.length - shown.length}` : ''}
      </span>
    )
  }
  return k.flow_id ? <span className="code-chip">流程 #{k.flow_id}</span> : '全部'
}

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

/* Run24-C 调用量统计：成功率徽章（≤80% 黄、≤50% 红，其余绿；无调用不显示） */
function rateBadge(u?: ApiKeyUsageItem): { cls: string; text: string } | null {
  if (!u || u.total === 0) return null
  const rate = Math.round((u.success / u.total) * 100)
  const cls = rate <= 50 ? 'badge-red' : rate <= 80 ? 'badge-amber' : 'badge-green'
  return { cls, text: `成功率 ${rate}%` }
}

/* Run24-C：近 7 天迷你柱状图（SVG 自绘，复用 MonitorPage 趋势图思路；零调用日画占位轨道） */
function UsageSpark({ u, id }: { u: ApiKeyUsageItem; id: number }) {
  const W = 168
  const H = 54
  const padTop = 4
  const padBottom = 16
  const plotH = H - padTop - padBottom
  const max = Math.max(1, ...u.daily.map((d) => d.total))
  const slot = W / u.daily.length
  const barW = Math.min(18, slot * 0.6)
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      className="h-[54px] w-[168px] shrink-0"
      role="img"
      aria-label="近 7 天调用趋势"
      data-testid={`apikey-trend-${id}`}
    >
      {u.daily.map((d, i) => {
        const x = i * slot + (slot - barW) / 2
        const h = d.total === 0 ? 0 : Math.max(3, (d.total / max) * plotH)
        return (
          <g key={d.date}>
            <title>{`${d.date}\n调用 ${d.total} 次`}</title>
            {d.total === 0 && <rect x={x} y={padTop} width={barW} height={plotH} rx={1.5} fill="var(--bg2)" opacity={0.55} />}
            {h > 0 && <rect x={x} y={padTop + plotH - h} width={barW} height={h} rx={1.5} fill="var(--accent)" />}
            {(d.total > 0 || i === 0 || i === u.daily.length - 1) && (
              <text x={x + barW / 2} y={H - 4} textAnchor="middle" fontSize={7} className="fill-[var(--text-3)]">
                {d.date.slice(5)}
              </text>
            )}
          </g>
        )
      })}
    </svg>
  )
}

/* Run23-E 多选：行首复选框（同 SchedulesPage K3——全站「无原生 checkbox」约定，设计令牌自绘） */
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
export default function ApiKeysPage() {
  const [keys, setKeys] = useState<ApiKeyItem[]>([])
  const [flows, setFlows] = useState<any[]>([])
  const [form, setForm] = useState(EMPTY_FORM)
  const [newKey, setNewKey] = useState('')
  /** T10 一次性展示卡标题：创建 / 轮换 两种语境（O7 轮换复用同一展示区） */
  const [newKeyTitle, setNewKeyTitle] = useState('Key 创建成功（仅显示一次，请立即保存）')
  const [editing, setEditing] = useState<ApiKeyItem | null>(null)
  const [deleting, setDeleting] = useState<ApiKeyItem | null>(null)
  /** Run49-B：删除前引用查询（单删：当前 Key 的绑定流程；查询失败降级为现状文案） */
  const [refs, setRefs] = useState<{ total: number; flows: { id: number; name: string }[] } | null>(null)
  const [refsLoading, setRefsLoading] = useState(false)
  /** Run49-B：批量删除引用汇总（key_id → 绑定流程，弹窗打开时并行查询） */
  const [batchRefs, setBatchRefs] = useState<Record<number, { id: number; name: string }[]> | null>(null)
  const [batchRefsLoading, setBatchRefsLoading] = useState(false)
  /** O7：轮换确认弹窗（行内「轮换」→ 确认 → 展示新明文一次） */
  const [rotating, setRotating] = useState<ApiKeyItem | null>(null)
  const navigate = useNavigate()
  /** D2：列表加载态 / 加载失败态 */
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [debug, setDebug] = useState<{ open: boolean; flowId: number | null }>({ open: false, flowId: null })
  /** T10：复制反馈（勾选动画 1.2s）——newKey 整 Key / 行内前缀 */
  const [copiedNew, setCopiedNew] = useState(false)
  const [copiedId, setCopiedId] = useState<number | null>(null)
  /** S3：顶部预警条是否已被本次会话关闭 */
  const [bannerDismissed, setBannerDismissed] = useState(() => sessionStorage.getItem(BANNER_KEY) === '1')
  /** H2：「最近使用」排序开关（默认按到期时间排，打开后按最近使用倒序、未使用垫底） */
  const [sortByRecent, setSortByRecent] = useState(false)
  /** Run20-C：名称搜索（≥1 字符即时过滤，Esc/清空按钮复原） */
  const [query, setQuery] = useState('')
  /** Run20-C：状态筛选（all / valid 有效含永久 / soon 7 天内 / expired 已过期） */
  const [filterStatus, setFilterStatus] = useState<'all' | 'valid' | 'soon' | 'expired'>('all')
  /** Run23-E：多选批量（Set<number>，K3 同款交互；批量操作只作用于当前筛选下可见的选中项） */
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [batchBusy, setBatchBusy] = useState(false)
  const [batchDeleteOpen, setBatchDeleteOpen] = useState(false)
  /** Run24-C：调用量统计（api_key_id → 聚合），加载失败不阻塞页面（统计为辅助信息） */
  const [usageMap, setUsageMap] = useState<Record<number, ApiKeyUsageItem>>({})
  /** Run24-C：当前展开近 7 天趋势图的 Key id（null = 全部收起） */
  const [expandedId, setExpandedId] = useState<number | null>(null)
  /** Run28-B：调用明细分页抽屉（当前查看的 Key，null = 关闭） */
  const [runsKey, setRunsKey] = useState<ApiKeyItem | null>(null)

  /* ============ R3 测试调用（独立按钮区，勿与 M1/O7 并行卡改动纠缠） ============ */
  /** 测试弹窗：{item, plaintext}。plaintext 仅新建成功那一刻持有（Key 明文只展示一次），行内入口为空需粘贴 */
  const [testing, setTesting] = useState<{ item: ApiKeyItem; plaintext: string } | null>(null)
  /** 刚创建 Key 的完整对象（banner「测试调用」按钮用；明文见 newKey） */
  const [createdItem, setCreatedItem] = useState<ApiKeyItem | null>(null)

  /* M3 移动形态：渲染层分叉开关（<768px 卡列表 + ActionSheet；桌面表格零回归）。
     sheetKey=点中的 Key（ActionSheet 承载桌面行内操作列的 6 个动作）；moreOpen=页头调试台菜单 */
  const isMobile = useMediaQuery('(max-width: 767px)')
  const [sheetKey, setSheetKey] = useState<ApiKeyItem | null>(null)
  const [moreOpen, setMoreOpen] = useState(false)

  /** S3：按 expires_at 升序（即将到期/已过期排前），无过期时间排最后（后端列表接口不支持排序，前端排） */
  const sortedKeys = [...keys].sort((a, b) => {
    if (sortByRecent) {
      const ta = a.last_used_at ? (parseServerTime(a.last_used_at)?.getTime() ?? -1) : -1
      const tb = b.last_used_at ? (parseServerTime(b.last_used_at)?.getTime() ?? -1) : -1
      return tb - ta // 最近使用在前，从未使用（-1）垫底
    }
    if (!a.expires_at) return 1
    if (!b.expires_at) return -1
    const ta = parseServerTime(a.expires_at)?.getTime() ?? 0
    const tb = parseServerTime(b.expires_at)?.getTime() ?? 0
    return ta - tb
  })
  const soonCount = keys.filter((k) => expiryState(k).kind === 'soon').length
  const expiredCount = keys.filter((k) => expiryState(k).kind === 'expired').length
  /** Run20-C：搜索 + 状态筛选叠加（AND）；统计/预警条始终基于全量 keys（全局事实，仅列表过滤） */
  const filteredKeys = useMemo(() => {
    const q = query.trim().toLowerCase()
    return sortedKeys.filter((k) => {
      if (q && !k.name.toLowerCase().includes(q)) return false
      if (filterStatus === 'all') return true
      const kind = expiryState(k).kind
      if (filterStatus === 'valid') return kind === 'ok' || kind === 'none'
      return kind === filterStatus
    })
  }, [sortedKeys, query, filterStatus])
  /** Run23-E：全选本页（以当前筛选结果为准）；visibleSelected = 当前可见且被勾选（搜索/筛选变化后隐藏的选中项不参与批量操作） */
  const allSelected = filteredKeys.length > 0 && filteredKeys.every((k) => selected.has(k.id))
  const visibleSelected = useMemo(() => filteredKeys.filter((k) => selected.has(k.id)), [filteredKeys, selected])
  const showExpiryBanner = !bannerDismissed && (soonCount > 0 || expiredCount > 0)
  const expiryBannerText =
    soonCount > 0 && expiredCount > 0
      ? `有 ${soonCount} 个 Key 即将到期、${expiredCount} 个已过期`
      : soonCount > 0
        ? `有 ${soonCount} 个 Key 即将到期`
        : `有 ${expiredCount} 个 Key 已过期`

  const load = async () => {
    setLoading(true)
    setLoadError('')
    try {
      setKeys(await apiKeyApi.list())
      setFlows(await flowApi.list())
    } catch (err: any) {
      setLoadError(err.message)
    } finally {
      setLoading(false)
    }
    // Run24-C：调用量统计独立拉取（失败只降级为不显示统计，不阻塞 Key 列表）
    try {
      const usage = await apiKeyApi.usage()
      setUsageMap(Object.fromEntries(usage.map((u) => [u.api_key_id, u])))
    } catch {
      setUsageMap({})
    }
  }
  useEffect(() => {
    load()
  }, [])

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    // Run29-E：来源 IP 白名单——逗号拆分去空白；编辑时恒提交（空数组 = 清除限制）
    const allowIps = form.allow_ips.split(',').map((s) => s.trim()).filter(Boolean)
    // Run35-D：作用域二态——single 提交 flow_id（flow_ids 恒 [] 清除白名单）；
    // multi 提交 flow_ids（flow_id 恒 null 解除单流程绑定），后端互斥校验兜底
    const isMulti = form.scope_mode === 'multi'
    const body: any = {
      name: form.name,
      flow_id: isMulti ? null : form.flow_id ? Number(form.flow_id) : null,
      flow_ids: isMulti ? form.flow_ids : [],
      rate_limit_per_minute: Number(form.rate_limit_per_minute),
      allow_ips: allowIps,
    }
    try {
      if (editing) {
        // 编辑：expires_at 留空 → 显式置空（清除过期，永久有效）
        body.expires_at = form.expires_at ? new Date(form.expires_at).toISOString() : null
        await apiKeyApi.update(editing.id, body)
        setEditing(null)
        toast.success(`已更新 Key「${body.name}」`)
      } else {
        if (form.expires_at) body.expires_at = new Date(form.expires_at).toISOString()
        const r = await apiKeyApi.create(body)
        setNewKey(r.key)
        setNewKeyTitle('Key 创建成功（仅显示一次，请立即保存）')
        setCopiedNew(false)
        toast.success(`已创建 Key「${body.name}」`)
        // R3：banner「测试调用」需要完整对象 + 明文（明文只展示一次，此刻持有）
        setCreatedItem(r as ApiKeyItem)
      }
      setForm(EMPTY_FORM)
      load()
    } catch (err: any) {
      toast.error(`操作失败：${err.message}`)
    }
  }

  const startEdit = (k: ApiKeyItem) => {
    setNewKey('')
    setCreatedItem(null)
    setEditing(k)
    // Run35-D：有白名单（flow_ids 非空）→ multi 态回填；否则 single 态回填旧字段
    const whitelist = (k.flow_ids || []).length > 0
    setForm({
      name: k.name,
      flow_id: whitelist ? '' : k.flow_id ? String(k.flow_id) : '',
      flow_ids: whitelist ? k.flow_ids : [],
      scope_mode: whitelist ? 'multi' : 'single',
      rate_limit_per_minute: k.rate_limit_per_minute,
      expires_at: k.expires_at ? toLocalInput(k.expires_at) : '',
      allow_ips: (k.allow_ips || []).join(', '),
    })
  }

  const cancelEdit = () => {
    setEditing(null)
    setForm(EMPTY_FORM)
  }

  const toggle = async (k: ApiKeyItem) => {
    try {
      await apiKeyApi.toggle(k.id, !k.enabled)
      toast.success(k.enabled ? `已禁用 Key「${k.name}」` : `已启用 Key「${k.name}」`)
      load()
    } catch (err: any) {
      toast.error(`操作失败：${err.message}`)
    }
  }

  /** Run49-B：点删除先查绑定流程（后端扫描 flow_id/flow_ids），弹窗列出影响面 */
  const confirmDelete = async (k: ApiKeyItem) => {
    setDeleting(k)
    setRefs(null)
    setRefsLoading(true)
    try {
      setRefs(await apiKeyApi.refs(k.id))
    } catch {
      setRefs(null) // 查询失败退化为现状文案，不阻断删除
    } finally {
      setRefsLoading(false)
    }
  }

  const remove = async (k: ApiKeyItem) => {
    try {
      await apiKeyApi.remove(k.id)
      setDeleting(null)
      setRefs(null)
      toast.success(`已删除 Key「${k.name}」`)
      load()
    } catch (err: any) {
      toast.error(`删除失败：${err.message}`)
    }
  }

  /** Run23-E：全选/单选切换（全选作用于当前筛选结果 filteredKeys） */
  const toggleAll = () => setSelected(allSelected ? new Set() : new Set(filteredKeys.map((k) => k.id)))
  const toggleOne = (id: number) =>
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })

  /** Run23-E：批量启停（一次请求走后端 batch-toggle；结束后清空选中并刷新） */
  const batchToggle = async (enable: boolean) => {
    if (batchBusy || visibleSelected.length === 0) return
    setBatchBusy(true)
    try {
      const r = await apiKeyApi.batchToggle(visibleSelected.map((k) => k.id), enable)
      const skip = r.skipped > 0 ? `（跳过 ${r.skipped} 个无权/不存在）` : ''
      toast.success(`${enable ? '已启用' : '已禁用'} ${r.updated} 个 Key${skip}`)
      setSelected(new Set())
      load()
    } catch (err: any) {
      toast.error(`批量操作失败：${err.message}`)
    } finally {
      setBatchBusy(false)
    }
  }

  /** Run49-B：批量删除弹窗打开时并行查每个选中 Key 的绑定流程（单项失败按无绑定处理） */
  const confirmBatchDelete = async () => {
    if (visibleSelected.length === 0) return
    setBatchDeleteOpen(true)
    setBatchRefs(null)
    setBatchRefsLoading(true)
    try {
      const entries = await Promise.all(
        visibleSelected.map(async (k) => {
          try {
            return [k.id, (await apiKeyApi.refs(k.id)).flows] as const
          } catch {
            return [k.id, []] as const
          }
        }),
      )
      setBatchRefs(Object.fromEntries(entries.filter(([, flows]) => flows.length > 0)))
    } finally {
      setBatchRefsLoading(false)
    }
  }

  /** Run23-E：批量删除（确认弹窗后一次请求走后端 batch-delete；include_flows 汇总被删 Key 的失效面） */
  const batchRemove = async () => {
    if (batchBusy || visibleSelected.length === 0) return
    setBatchBusy(true)
    try {
      const r = await apiKeyApi.batchDelete(visibleSelected.map((k) => k.id), true)
      setBatchDeleteOpen(false)
      setBatchRefs(null)
      const skip = r.skipped > 0 ? `（跳过 ${r.skipped} 个无权/不存在）` : ''
      const flows = r.flows ? Object.values(r.flows).reduce((n, f) => n + f.length, 0) : 0
      const impact = flows > 0 ? `，${flows} 个流程的开放端口调用已失效` : ''
      toast.success(`已删除 ${r.deleted} 个 Key${skip}${impact}`)
      setSelected(new Set())
      load()
    } catch (err: any) {
      toast.error(`批量删除失败：${err.message}`)
    } finally {
      setBatchBusy(false)
    }
  }

  /** O7：轮换 Key——同元数据换新密钥体，旧 Key 立即失效；新明文走 T10 一次性展示 */
  const rotate = async (k: ApiKeyItem) => {
    try {
      const r = await apiKeyApi.rotate(k.id)
      setRotating(null)
      setNewKey(r.key)
      setNewKeyTitle('Key 轮换成功（旧 Key 已失效，新 Key 仅显示一次，请立即保存）')
      setCopiedNew(false)
      toast.success(`已轮换 Key「${k.name}」`)
      load()
    } catch (err: any) {
      toast.error(`轮换失败：${err.message}`)
    }
  }

  /** T10：一键复制（Clipboard API + execCommand 降级），成功勾选反馈 + toast */
  const copyNewKey = async () => {
    if (await copyText(newKey)) {
      setCopiedNew(true)
      toast.success('Key 已复制')
      setTimeout(() => setCopiedNew(false), 1200)
    } else {
      toast.error('复制失败，请手动选择复制')
    }
  }

  const copyPrefix = async (k: ApiKeyItem) => {
    if (await copyText(k.key_prefix)) {
      setCopiedId(k.id)
      toast.success(`已复制前缀 ${k.key_prefix}…`)
      setTimeout(() => setCopiedId((prev) => (prev === k.id ? null : prev)), 1200)
    } else {
      toast.error('复制失败，请手动选择复制')
    }
  }

  return (
    <div className="mx-auto max-w-6xl p-6 max-md:p-3">
      {/* M3 双形态页头：手机 = sticky 页头（调试台入口收进「更多」菜单）；桌面 page-head 原样保留 */}
      {isMobile ? (
        <MobilePageHeader
          title="API Key"
          subtitle="开放端口调用凭据，与登录态完全隔离"
          actions={
            <button
              type="button"
              data-testid="apikey-mobile-more"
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
          }
        />
      ) : (
      /* 页面标题区：标题 + 说明 + 次要操作 */
      <div className="page-head">
        <div>
          <h1 className="text-[20px] font-bold tracking-tight text-[var(--text)]">API Key</h1>
          <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-[var(--text-3)]">
            调用开放端口 <code className="font-mono text-[var(--text-2)]">POST /api/open/&#123;flow_id&#125;/&#123;version&#125;</code>，请求头
            <code className="font-mono text-[var(--text-2)]">X-API-Key: &lt;你的 Key&gt;</code>。Key 与登录态完全隔离，调用方无需账号。
            每行「调试」打开在线调试台（openapi.json 驱动参数表单，真实调用开放端口）。
          </p>
        </div>
        <button onClick={() => setDebug({ open: true, flowId: null })} className="btn px-4">
          打开调试台
        </button>
      </div>
      )}

      {/* 新 Key 仅显示一次：绿色高亮 + 复制 + 勾选反馈 */}
      {/* S3：到期预警条（可关闭，sessionStorage 记住本次会话） */}
      {showExpiryBanner && (
        <div
          className="card mb-4 flex items-center justify-between gap-3 p-3"
          style={{ background: 'rgba(245, 158, 11, 0.1)', borderColor: 'rgba(245, 158, 11, 0.5)' }}
        >
          <div className="flex items-center gap-2 text-[13px] text-[var(--text-warn)]">
            <span aria-hidden className="text-[15px] leading-none">⚠</span>
            <span>
              {expiryBannerText}，请及时续期或清理，避免调用方突然 401。
            </span>
          </div>
          <button
            type="button"
            className="btn btn-ghost shrink-0 px-1.5 py-0.5 text-[var(--text-warn)]/80"
            title="关闭（本次会话不再提示）"
            onClick={() => {
              setBannerDismissed(true)
              sessionStorage.setItem(BANNER_KEY, '1')
            }}
          >
            ✕
          </button>
        </div>
      )}
      {newKey && (
        <div className="card ds-pop motion-reduce:animate-none mb-4 rounded-[14px] border-[rgba(34,197,94,0.4)] p-4">
          <div className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-[var(--text-ok)]">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
              <polyline points="20 6 9 17 4 12" />
            </svg>
            {newKeyTitle}
          </div>
          <div className="flex items-start gap-2">
            <code className="block flex-1 break-all rounded-md bg-[var(--bg-inset)] p-2.5 font-mono text-[13px] text-[var(--text)]">{newKey}</code>
            <button onClick={copyNewKey} title="复制 Key" aria-label="复制 Key" className="btn shrink-0 text-[11px]">
              {copiedNew ? <IconCheck className="ds-check text-[var(--text-ok)]" /> : <IconCopy />}
              {copiedNew ? '已复制' : '复制'}
            </button>
            {/* R3 测试调用（独立按钮区）：新建即验证——用明文 Key 真实调一次绑定流程的开放端口 */}
            <button
              onClick={() => createdItem && setTesting({ item: createdItem, plaintext: newKey })}
              disabled={!scopeFlowId(createdItem)}
              title={scopeFlowId(createdItem) ? '用该 Key 真实调用绑定流程的开放端口（计入限流与使用记录）' : '先绑定流程'}
              className="btn shrink-0 text-[11px]"
            >
              测试调用
            </button>
          </div>
        </div>
      )}

      {editing && (
        <div className="card mb-4 rounded-[14px] border-[rgba(56,189,248,0.4)] p-3 text-xs text-[var(--text-info)]">
          正在编辑 Key「{editing.name}」（Key 值保持不变，仅更新 名称/作用域/限流/过期/来源白名单）
        </div>
      )}

      {/* M3 手机形态：新建/编辑 Key 表单卡（单列、输入 16px 防缩放；桌面保持 sm:grid-cols-5 紧凑行） */}
      {isMobile ? (
        <form onSubmit={submit} className="card mb-4 flex flex-col gap-3 rounded-[14px] p-4">
          <input style={{ fontSize: 16 }} className="input" placeholder="Key 名称（必填）" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
          <div className="flex items-center gap-1.5" data-testid="run35d-scope-mode">
            {(['single', 'multi'] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setForm({ ...form, scope_mode: m })}
                title={m === 'single' ? '绑定单个流程' : '绑定多个流程（白名单，只可调这些流程）'}
                className={`min-h-[36px] rounded-md px-2.5 py-1 text-[12px] transition-colors ${
                  form.scope_mode === m
                    ? 'bg-[color-mix(in_srgb,var(--accent)_20%,transparent)] font-medium text-[var(--accent)]'
                    : 'text-[var(--text-3)] active:bg-[var(--bg-hover)]'
                }`}
              >
                {m === 'single' ? '单个流程' : '多个流程'}
              </button>
            ))}
          </div>
          {form.scope_mode === 'single' ? (
            <Select
              value={form.flow_id}
              options={['', ...flows.map((f) => String(f.id))]}
              onChange={(v) => setForm({ ...form, flow_id: v })}
              placeholder="不限流程（全部）"
              optionLabels={{ '': '不限流程（全部）', ...Object.fromEntries(flows.map((f) => [String(f.id), `#${f.id} ${f.name}`])) }}
            />
          ) : (
            <MultiSelect
              value={form.flow_ids.map(String)}
              options={flows.map((f) => String(f.id))}
              onChange={(v) => setForm({ ...form, flow_ids: v.map(Number) })}
              placeholder="不限流程（全部）"
              optionLabels={{ ...Object.fromEntries(flows.map((f) => [String(f.id), `#${f.id} ${f.name}`])) }}
            />
          )}
          <input style={{ fontSize: 16 }} className="input" type="number" min={1} inputMode="numeric" placeholder="每分钟限流" value={form.rate_limit_per_minute} onChange={(e) => setForm({ ...form, rate_limit_per_minute: Number(e.target.value) })} />
          <input style={{ fontSize: 16 }} className="input" type="datetime-local" value={form.expires_at} onChange={(e) => setForm({ ...form, expires_at: e.target.value })} />
          <input
            data-testid="run29e-allow-ips-input"
            style={{ fontSize: 16 }}
            className="input"
            placeholder="来源 IP 白名单（逗号分隔，留空 = 不限）"
            value={form.allow_ips}
            onChange={(e) => setForm({ ...form, allow_ips: e.target.value })}
          />
          <div className="flex gap-2">
            <button type="submit" className="btn btn-primary min-h-[40px] flex-1">
              {editing ? '保存修改' : '创建 Key'}
            </button>
            {editing && (
              <button type="button" onClick={cancelEdit} className="btn min-h-[40px] px-3">
                取消
              </button>
            )}
          </div>
        </form>
      ) : (
      <form onSubmit={submit} className="card mb-5 grid gap-3 rounded-[14px] p-4 sm:grid-cols-5">
        <input className="input" placeholder="Key 名称（必填）" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
        {/* Run35-D：作用域两态——单选（旧 flow_id）/ 多选（flow_ids 白名单） */}
        <div className="flex flex-col gap-1.5" data-testid="run35d-scope-cell">
          <div className="flex gap-1" data-testid="run35d-scope-mode">
            {(['single', 'multi'] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setForm({ ...form, scope_mode: m })}
                title={m === 'single' ? '绑定单个流程' : '绑定多个流程（白名单，只可调这些流程）'}
                className={`rounded-md px-2 py-1 text-[11px] transition-colors ${
                  form.scope_mode === m
                    ? 'bg-[color-mix(in_srgb,var(--accent)_20%,transparent)] font-medium text-[var(--accent)]'
                    : 'text-[var(--text-3)] hover:bg-[var(--bg-hover)]'
                }`}
              >
                {m === 'single' ? '单个流程' : '多个流程'}
              </button>
            ))}
          </div>
          {form.scope_mode === 'single' ? (
            <Select
              value={form.flow_id}
              options={['', ...flows.map((f) => String(f.id))]}
              onChange={(v) => setForm({ ...form, flow_id: v })}
              placeholder="不限流程（全部）"
              optionLabels={{ '': '不限流程（全部）', ...Object.fromEntries(flows.map((f) => [String(f.id), `#${f.id} ${f.name}`])) }}
            />
          ) : (
            <MultiSelect
              value={form.flow_ids.map(String)}
              options={flows.map((f) => String(f.id))}
              onChange={(v) => setForm({ ...form, flow_ids: v.map(Number) })}
              placeholder="不限流程（全部）"
              optionLabels={{ ...Object.fromEntries(flows.map((f) => [String(f.id), `#${f.id} ${f.name}`])) }}
            />
          )}
        </div>
        <input className="input" type="number" min={1} placeholder="每分钟限流" value={form.rate_limit_per_minute} onChange={(e) => setForm({ ...form, rate_limit_per_minute: Number(e.target.value) })} />
        <input className="input" type="datetime-local" value={form.expires_at} onChange={(e) => setForm({ ...form, expires_at: e.target.value })} />
        {/* Run29-E：来源 IP 白名单（逗号分隔 IPv4/CIDR；留空 = 不限来源） */}
        <input
          data-testid="run29e-allow-ips-input"
          className="input sm:col-span-5"
          placeholder="来源 IP 白名单（逗号分隔，支持 IPv4/CIDR，如 10.0.0.0/8, 192.168.1.5；留空 = 不限来源）"
          value={form.allow_ips}
          onChange={(e) => setForm({ ...form, allow_ips: e.target.value })}
        />
        <div className="flex gap-2">
          <button type="submit" className="btn btn-primary flex-1">
            {editing ? '保存修改' : '创建 Key'}
          </button>
          {editing && (
            <button type="button" onClick={cancelEdit} className="btn px-2.5">
              取消
            </button>
          )}
        </div>
      </form>
      )}

      {/* Run20-C：结果计数 + 名称搜索 + 状态筛选（仅在有 Key 时展示；预警条统计仍按全量计算） */}
      {keys.length > 0 && (
        <div className="mb-4">
          <div className="mb-2 flex flex-wrap items-center gap-3">
            <span data-testid="apikey-count" className="badge tnum">
              {filteredKeys.length} / {keys.length} 个 Key
            </span>
            <div className="ml-auto">
              <div className="relative">
                <svg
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
                  data-testid="apikey-search"
                  className={`input w-64 pl-7 ${query ? 'pr-7' : ''}`}
                  placeholder="搜索 Key 名称"
                  aria-label="搜索 Key 名称"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Escape') setQuery('')
                  }}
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
          <div data-testid="apikey-status-filter" className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 text-[11px] text-[var(--text-3)]">按状态筛选</span>
            {STATUS_FILTERS.map((opt) => (
              <button
                key={opt.value}
                type="button"
                data-testid={`apikey-status-${opt.value}`}
                onClick={() => setFilterStatus(filterStatus === opt.value ? 'all' : opt.value)}
                aria-pressed={filterStatus === opt.value}
                className={`rounded-full border px-2.5 py-1 text-[11px] transition-colors ${
                  filterStatus === opt.value
                    ? 'border-[var(--accent)] bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] text-[var(--accent)]'
                    : 'border-[var(--border)] bg-[var(--bg-card)] text-[var(--text-2)] hover:border-[var(--text-3)]'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>
      )}

      {loading && keys.length === 0 ? (
        <TableSkeleton rows={6} cols={8} />
      ) : loadError && keys.length === 0 ? (
        <LoadError message={`API Key 列表加载失败：${loadError}`} onRetry={load} />
      ) : isMobile ? (
        /* M3 手机形态：Key 卡列表（脱敏 key/作用域/过期）——点卡弹 ActionSheet；勾选进批量模式（浮底操作条）。
           复制按钮触控化 40×40（轨道 §四 触控红线）。 */
        <>
        {visibleSelected.length > 0 && (
          <BatchActionBar count={visibleSelected.length} onClose={() => setSelected(new Set())}>
            <button onClick={() => batchToggle(true)} disabled={batchBusy} data-testid="btn-batch-enable" className="btn btn-ok min-h-[36px] flex-1 px-2 text-[12px]">启用</button>
            <button onClick={() => batchToggle(false)} disabled={batchBusy} data-testid="btn-batch-disable" className="btn min-h-[36px] flex-1 px-2 text-[12px]">禁用</button>
            <button onClick={confirmBatchDelete} disabled={batchBusy} data-testid="btn-batch-delete-open" className="btn min-h-[36px] flex-1 border-[color-mix(in_srgb,var(--danger)_45%,transparent)]! bg-[color-mix(in_srgb,var(--danger)_14%,transparent)]! px-2 text-[12px] text-[var(--text-danger)]!">删除</button>
          </BatchActionBar>
        )}
        {keys.length === 0 ? (
          <EmptyState
            bare
            compact
            dataTestId="apikey-empty"
            title="还没有 API Key"
            description="先发布一个流程，再创建 Key 绑定开放端口；调用方凭 Key 即可访问，无需登录。"
            action={
              <button onClick={() => navigate('/flows')} className="btn btn-primary" data-testid="btn-go-flows">
                去发布流程
              </button>
            }
          />
        ) : filteredKeys.length === 0 ? (
          <EmptyState
            bare
            compact
            title="没有匹配的 Key"
            description="换个关键词或筛选条件试试"
            action={
              <button
                onClick={() => {
                  setQuery('')
                  setFilterStatus('all')
                }}
                className="btn"
              >
                清空筛选
              </button>
            }
          />
        ) : (
        <CardGrid cols={1}>
          {filteredKeys.map((k) => {
            const exp = expiryState(k)
            return (
              <div
                key={k.id}
                role="button"
                tabIndex={0}
                data-testid={`apikey-card-${k.id}`}
                onClick={() => setSheetKey(k)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') setSheetKey(k)
                }}
                className={`card card-hover flex cursor-pointer flex-col p-3.5 ${
                  exp.kind === 'soon' ? 'border-[color-mix(in_srgb,var(--warn)_40%,transparent)]' : exp.kind === 'expired' ? 'border-[color-mix(in_srgb,var(--danger)_35%,transparent)] opacity-80' : ''
                } ${selected.has(k.id) ? 'ring-1 ring-[var(--accent)]' : ''}`}
              >
                <div className="flex items-center gap-2">
                  <RowCheck
                    checked={selected.has(k.id)}
                    onChange={() => toggleOne(k.id)}
                    title={selected.has(k.id) ? `取消选择「${k.name}」` : `选择「${k.name}」`}
                    testId={`apikey-check-${k.id}`}
                  />
                  <span className="min-w-0 flex-1 truncate text-[15px] font-semibold text-[var(--text)]">{k.name}</span>
                  <button onClick={(e) => { e.stopPropagation(); toggle(k) }} className={`badge shrink-0 cursor-pointer ${k.enabled ? 'badge-green' : ''}`}>
                    {k.enabled ? '启用' : '禁用'}
                  </button>
                </div>
                <div className="mt-1.5 flex items-center gap-2">
                  <span className="min-w-0 flex-1 truncate font-mono text-[12px] text-[var(--text-2)]">{k.key_prefix}…</span>
                  <button
                    onClick={(e) => {
                      e.stopPropagation()
                      copyPrefix(k)
                    }}
                    title="复制前缀"
                    aria-label={`复制 Key 前缀 ${k.name}`}
                    data-testid={`apikey-copy-${k.id}`}
                    className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[10px] border border-[var(--border)] bg-[var(--bg-card)] text-[var(--text-2)] active:bg-[var(--bg-hover)]"
                  >
                    {copiedId === k.id ? <IconCheck className="ds-check text-[var(--text-ok)]" /> : <IconCopy />}
                  </button>
                </div>
                <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-[var(--border)] pt-2 text-[11px] text-[var(--text-2)]">
                  <span className="max-w-full truncate" data-testid={`apikey-scope-${k.id}`}>{scopeChip(k, flows)}</span>
                  {exp.kind === 'soon' && <span className="badge badge-amber ds-fade-in">{exp.days} 天后过期</span>}
                  {exp.kind === 'expired' && <span className="badge badge-red ds-fade-in">已过期</span>}
                  <span className={`ml-auto whitespace-nowrap ${exp.kind === 'expired' ? 'text-[var(--text-danger)]' : 'text-[var(--text-3)]'}`}>
                    {k.expires_at ? fmtTime(k.expires_at) : '永久'}
                  </span>
                </div>
              </div>
            )
          })}
        </CardGrid>
        )}
        {/* 点卡 ActionSheet：与桌面行内操作列一一对应 */}
        <ActionSheet
          open={!!sheetKey}
          title={sheetKey?.name}
          onClose={() => setSheetKey(null)}
          actions={
            sheetKey
              ? [
                  {
                    label: '测试调用',
                    disabled: !scopeFlowId(sheetKey),
                    onSelect: () => setTesting({ item: sheetKey, plaintext: '' }),
                  },
                  { label: '编辑', onSelect: () => startEdit(sheetKey) },
                  { label: '调试', onSelect: () => setDebug({ open: true, flowId: scopeFlowId(sheetKey) }) },
                  { label: '调用明细', onSelect: () => setRunsKey(sheetKey) },
                  {
                    label: '轮换',
                    disabled: !sheetKey.enabled,
                    onSelect: () => setRotating(sheetKey),
                  },
                  { label: '删除', danger: true, onSelect: () => confirmDelete(sheetKey) },
                ]
              : []
          }
        />
        </>
      ) : (
        <div className="card ds-fade-in overflow-x-auto rounded-[14px]">
          {/* Run23-E 批量工具栏：勾选后出现（K3 同款；空选择不渲染即天然禁用） */}
          {visibleSelected.length > 0 && (
            <div
              data-testid="apikey-batch-toolbar"
              className="flex flex-wrap items-center gap-2 border-b border-[var(--border)] px-4 py-2.5"
            >
              <span className="text-[12px] text-[var(--text-2)]">
                已选 <span className="tnum font-medium text-[var(--text)]">{visibleSelected.length}</span> 项
              </span>
              <button onClick={() => batchToggle(true)} disabled={batchBusy} className="btn btn-ok px-2 py-1 text-[11px]" data-testid="btn-batch-enable">
                批量启用
              </button>
              <button onClick={() => batchToggle(false)} disabled={batchBusy} className="btn px-2 py-1 text-[11px]" data-testid="btn-batch-disable">
                批量禁用
              </button>
              <button onClick={confirmBatchDelete} disabled={batchBusy} className="btn btn-danger px-2 py-1 text-[11px]" data-testid="btn-batch-delete-open">
                批量删除
              </button>
              <button onClick={() => setSelected(new Set())} disabled={batchBusy} className="btn btn-ghost ml-auto px-2 py-1 text-[11px]">
                取消选择
              </button>
            </div>
          )}
          <table className="tbl">
          <thead>
            <tr>
              <th className="w-10">
                <RowCheck checked={allSelected} onChange={toggleAll} title={allSelected ? '取消全选' : '全选本页'} testId="apikey-check-all" />
              </th>
              <th>名称</th>
              <th>Key</th>
              <th>作用域</th>
              <th>限流</th>
              <th>
                <div className="flex items-center gap-1" title="来源 IP 白名单：配置后仅白名单内来源 IP 可调用（IPv4/CIDR）">
                  来源限制
                </div>
              </th>
              <th>过期时间</th>
              <th>
                <div className="flex items-center gap-1">
                  最近使用
                  <button
                    type="button"
                    onClick={() => setSortByRecent((v) => !v)}
                    title={sortByRecent ? '当前按最近使用排序，点击恢复按到期时间排序' : '按最近使用排序（未使用垫底）'}
                    aria-pressed={sortByRecent}
                    className={`rounded px-1 text-[10px] leading-4 transition-colors ${
                      sortByRecent ? 'bg-[var(--accent)]/15 text-[var(--accent)]' : 'text-[var(--text-3)] hover:text-[var(--text-2)]'
                    }`}
                  >
                    {sortByRecent ? '↓' : '⇅'}
                  </button>
                </div>
              </th>
              <th>
                <div className="flex items-center gap-1" title="近 30 天调用次数与成功率（点击行内数字展开近 7 天趋势）">
                  调用量
                </div>
              </th>
              <th>状态</th>
              <th className="text-right">操作</th>
            </tr>
          </thead>
          <tbody>
            {filteredKeys.map((k) => {
              const exp = expiryState(k)
              const u = usageMap[k.id]
              const rb = rateBadge(u)
              const expanded = expandedId === k.id
              return (
                <Fragment key={k.id}>
                <tr
                  className={`group odd:bg-white/[0.02]${exp.kind === 'soon' ? ' row-warn' : exp.kind === 'expired' ? ' row-expired' : ''}`}
                >
                  <td>
                    <RowCheck
                      checked={selected.has(k.id)}
                      onChange={() => toggleOne(k.id)}
                      title={selected.has(k.id) ? `取消选择「${k.name}」` : `选择「${k.name}」`}
                      testId={`apikey-check-${k.id}`}
                    />
                  </td>
                  <td className="font-medium text-[var(--text)]">{k.name}</td>
                  <td>
                    <div className="flex items-center gap-1">
                      <span className="font-mono text-[11px] text-[var(--text-2)]">{k.key_prefix}…</span>
                      <button
                        onClick={() => copyPrefix(k)}
                        title="复制前缀"
                        aria-label="复制前缀"
                        className="rounded p-0.5 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-2)]"
                      >
                        {copiedId === k.id ? <IconCheck className="ds-check text-[var(--text-ok)]" /> : <IconCopy />}
                      </button>
                    </div>
                  </td>
                  <td data-testid={`apikey-scope-${k.id}`}>{scopeChip(k, flows)}</td>
                  <td>
                    <span className="code-chip tnum" title={`每分钟最多 ${k.rate_limit_per_minute} 次请求`}>
                      {k.rate_limit_per_minute}/min
                    </span>
                  </td>
                  <td>
                    {/* Run29-E：来源 IP 白名单展示（限 N 个网段，title 悬停明细） */}
                    {k.allow_ips && k.allow_ips.length > 0 ? (
                      <span
                        className="code-chip"
                        data-testid={`run29e-allow-ips-${k.id}`}
                        title={`白名单：${k.allow_ips.join('，')}（来源 IP 不在白名单的调用将返回 403）`}
                      >
                        限 {k.allow_ips.length} 个网段
                      </span>
                    ) : (
                      <span className="whitespace-nowrap text-[var(--text-3)]" title="未限制来源 IP">
                        不限
                      </span>
                    )}
                  </td>
                  <td>
                    {k.expires_at ? (
                      <div className="flex items-center gap-1.5 whitespace-nowrap">
                        <span className={exp.kind === 'expired' ? 'text-[var(--text-danger)]' : 'text-[var(--text-2)]'}>
                          {fmtTime(k.expires_at)}

                        </span>
                        {exp.kind === 'soon' && <span className="badge badge-amber ds-fade-in">{exp.days} 天后过期</span>}
                        {exp.kind === 'expired' && <span className="badge badge-red ds-fade-in">已过期</span>}
                      </div>
                    ) : (
                      '永久'
                    )}
                  </td>
                  <td>
                    {k.last_used_at ? (
                      <span className="whitespace-nowrap text-[var(--text-2)]" title={fmtTime(k.last_used_at, '')}>
                        {relativeTime(k.last_used_at)}
                      </span>
                    ) : (
                      <span className="whitespace-nowrap text-[var(--text-3)]" title="从未调用过开放端口">
                        从未使用
                      </span>
                    )}
                  </td>
                  <td>
                    {/* Run24-C：调用量 = 近 30 天总次数 + 成功率徽章；点击展开近 7 天趋势 */}
                    {u && u.total > 0 ? (
                      <button
                        type="button"
                        data-testid={`apikey-usage-${k.id}`}
                        aria-expanded={expanded}
                        title={expanded ? '收起近 7 天调用趋势' : `近 30 天调用 ${u.total} 次（成功 ${u.success}）· 点击展开近 7 天趋势`}
                        onClick={() => setExpandedId(expanded ? null : k.id)}
                        className="flex items-center gap-1.5 whitespace-nowrap rounded px-1 py-0.5 transition-colors hover:bg-[var(--bg-hover)]"
                      >
                        <span className="tnum text-[var(--text-2)]">{u.total} 次</span>
                        {rb && (
                          <span className={`badge ${rb.cls}`} data-testid={`apikey-rate-${k.id}`} title={`成功 ${u.success} · 失败 ${u.failed} · 限流 ${u.rate_limited}`}>
                            {rb.text}
                          </span>
                        )}
                        <svg
                          width="8"
                          height="8"
                          viewBox="0 0 8 8"
                          className={`text-[var(--text-3)] transition-transform duration-150 ${expanded ? 'rotate-180' : ''}`}
                        >
                          <path d="M1 2.5L4 5.5L7 2.5" stroke="currentColor" strokeWidth="1.4" fill="none" strokeLinecap="round" />
                        </svg>
                      </button>
                    ) : (
                      <span className="whitespace-nowrap text-[var(--text-3)]" title="近 30 天无调用记录">
                        0 次
                      </span>
                    )}
                  </td>
                  <td>
                    <button onClick={() => toggle(k)} className={`badge cursor-pointer ${k.enabled ? 'badge-green' : ''}`}>
                      {k.enabled ? '启用' : '禁用'}
                    </button>
                  </td>
                  <td className="text-right">
                    <div className="flex justify-end gap-1 opacity-0 transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100">
                      {/* R3 测试调用（独立按钮区）：绑定流程才可测；未绑定禁用 + tooltip */}
                      <button
                        onClick={() => setTesting({ item: k, plaintext: '' })}
                        disabled={!scopeFlowId(k)}
                        title={scopeFlowId(k) ? '用该 Key 真实调用绑定流程的开放端口（计入限流与使用记录）' : '先绑定流程'}
                        className="btn px-2 py-1 text-[11px]"
                      >
                        测试调用
                      </button>
                      <button onClick={() => startEdit(k)} className="btn px-2 py-1 text-[11px]">
                        编辑
                      </button>
                      <button onClick={() => setDebug({ open: true, flowId: scopeFlowId(k) })} className="btn btn-ghost px-2 py-1 text-[11px]">
                        调试
                      </button>
                      {/* Run28-B：单次调用记录分页下钻（数据源 = flow_runs 按 Key 归属，与调用量聚合同口径） */}
                      <button
                        onClick={() => setRunsKey(k)}
                        data-testid={`run28b-runs-btn-${k.id}`}
                        className="btn px-2 py-1 text-[11px]"
                        title="查看该 Key 的每次开放端口调用记录（时间/流程/版本/状态/耗时/错误），点击行可跳监控页"
                      >
                        调用明细
                      </button>
                      <button
                        onClick={() => setRotating(k)}
                        className="btn px-2 py-1 text-[11px]"
                        title="同元数据换新密钥体，旧 Key 立即失效；配置与审计保留"
                      >
                        轮换
                      </button>
                      <button onClick={() => confirmDelete(k)} className="btn btn-danger px-2 py-1 text-[11px]">
                        删除
                      </button>
                    </div>
                  </td>
                </tr>
                {/* Run24-C：展开的近 7 天调用趋势（SVG 迷你柱状图 + 分状态计数 + 首次调用） */}
                {expanded && u && (
                  <tr className="odd:bg-white/[0.02]" data-testid={`apikey-usage-row-${k.id}`}>
                    <td colSpan={11} className="px-6 pb-3 pt-1">
                      <div className="flex flex-wrap items-center gap-5 rounded-[10px] border border-[var(--border)] bg-[var(--bg-inset)]/50 px-4 py-3">
                        <UsageSpark u={u} id={k.id} />
                        <div className="flex min-w-0 flex-col gap-1.5 text-[11px]">
                          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[var(--text-2)]">
                            <span>
                              成功 <b className="tnum text-[var(--text-ok)]">{u.success}</b>
                            </span>
                            <span>
                              失败 <b className="tnum text-[var(--text-danger)]">{u.failed}</b>
                            </span>
                            <span>
                              限流 <b className="tnum text-[var(--text-warn)]">{u.rate_limited}</b>
                            </span>
                            <span>
                              近 30 天共 <b className="tnum">{u.total}</b> 次
                            </span>
                          </div>
                          <div className="text-[var(--text-3)]">
                            {u.first_used_at ? `首次调用 ${fmtTime(u.first_used_at, '')}` : '尚未调用过开放端口'}
                          </div>
                        </div>
                      </div>
                    </td>
                  </tr>
                )}
                </Fragment>
              )
            })}
            {keys.length === 0 && (
              <tr>
                <td colSpan={11}>
                  <EmptyState
                    bare
                    compact
                    dataTestId="apikey-empty"
                    title="还没有 API Key"
                    description="先发布一个流程，再创建 Key 绑定开放端口；调用方凭 Key 即可访问，无需登录。"
                    action={
                      <button onClick={() => navigate('/flows')} className="btn btn-primary" data-testid="btn-go-flows">
                        去发布流程
                      </button>
                    }
                  />
                </td>
              </tr>
            )}
            {filteredKeys.length === 0 && keys.length > 0 && (
              <tr>
                <td colSpan={11}>
                  <EmptyState
                    bare
                    compact
                    title="没有匹配的 Key"
                    description="换个关键词或筛选条件试试"
                    action={
                      <button
                        onClick={() => {
                          setQuery('')
                          setFilterStatus('all')
                        }}
                        className="btn"
                      >
                        清空筛选
                      </button>
                    }
                  />
                </td>
              </tr>
            )}
          </tbody>
        </table>
        </div>
      )}

      {/* R3 测试调用弹窗（真实调用：计入限流 + 最近使用） */}
      {testing && (
        <TestCallDialog
          item={testing.item}
          plaintext={testing.plaintext}
          flows={flows}
          onClose={() => setTesting(null)}
          onDone={load}
        />
      )}

      {/* Run49-B 删除确认：先查绑定流程，有绑定则红色警示影响面（仿 DataSourcesPage B3 同款交互） */}
      {deleting && (
        <ConfirmDialog
          title="删除 API Key"
          message={
            refsLoading ? (
              <div className="py-2">
                <div className="mb-2 text-xs text-[var(--text-3)]">正在查询该 Key 绑定的流程…</div>
                <TableSkeleton rows={2} cols={3} />
              </div>
            ) : refs && refs.total > 0 ? (
              <div>
                <div>删除 Key「{deleting.name}」？</div>
                <div
                  data-testid="key-delete-refs-warning"
                  className="mt-2 rounded-md border border-[rgba(239,68,68,0.4)] bg-[rgba(239,68,68,0.08)] px-3 py-2 text-[12px] leading-relaxed text-[var(--text-danger)]"
                >
                  <div className="font-medium">删除后以下流程的开放端口调用将失效：</div>
                  <ul className="mt-1.5 space-y-1">
                    {refs.flows.map((f) => (
                      <li
                        key={f.id}
                        className="code-chip block truncate rounded-md border border-[var(--border)] px-2 py-1 font-mono text-[11px]"
                      >
                        #{f.id} {f.name}
                      </li>
                    ))}
                  </ul>
                </div>
                <div className="mt-2 text-[11px] text-[var(--text-3)]">此操作不可撤销。</div>
              </div>
            ) : (
              `删除 Key「${deleting.name}」？使用它的调用方将立即无法访问开放端口。`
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

      {/* Run23-E 批量删除确认（Run49-B：弹窗打开时并行查每个选中 Key 的绑定流程并汇总警示） */}
      {batchDeleteOpen && (
        <ConfirmDialog
          title={`批量删除 ${visibleSelected.length} 个 Key`}
          message={
            batchRefsLoading ? (
              <div className="py-2">
                <div className="mb-2 text-xs text-[var(--text-3)]">正在查询选中 Key 绑定的流程…</div>
                <TableSkeleton rows={2} cols={3} />
              </div>
            ) : batchRefs && Object.keys(batchRefs).length > 0 ? (
              <div>
                <div>确定删除选中的 {visibleSelected.length} 个 Key？</div>
                <div
                  data-testid="key-batch-refs-warning"
                  className="mt-2 rounded-md border border-[rgba(239,68,68,0.4)] bg-[rgba(239,68,68,0.08)] px-3 py-2 text-[12px] leading-relaxed text-[var(--text-danger)]"
                >
                  <div className="font-medium">删除后以下流程的开放端口调用将失效：</div>
                  <ul className="mt-1.5 space-y-1.5">
                    {visibleSelected
                      .filter((k) => (batchRefs[k.id] || []).length > 0)
                      .map((k) => (
                        <li key={k.id}>
                          <div className="text-[11px] font-medium text-[var(--text)]">Key「{k.name}」</div>
                          <div className="mt-0.5 flex flex-wrap gap-1">
                            {(batchRefs[k.id] || []).map((f) => (
                              <span key={f.id} className="code-chip rounded-md border border-[var(--border)] px-2 py-0.5 font-mono text-[11px]">
                                #{f.id} {f.name}
                              </span>
                            ))}
                          </div>
                        </li>
                      ))}
                  </ul>
                </div>
                <div className="mt-2 text-[11px] text-[var(--text-3)]">此操作不可撤销。</div>
              </div>
            ) : (
              `确定删除选中的 ${visibleSelected.length} 个 Key？使用它们的调用方将立即无法访问开放端口，此操作不可撤销。`
            )
          }
          confirmText="批量删除"
          danger
          onConfirm={batchRemove}
          onClose={() => {
            setBatchDeleteOpen(false)
            setBatchRefs(null)
          }}
        />
      )}

      {/* O7：轮换确认——同元数据换新密钥体，旧 Key 立即失效 */}
      {rotating && (
        <ConfirmDialog
          title="轮换 API Key"
          message={`轮换 Key「${rotating.name}」？将生成新 Key 明文（仅显示一次），旧 Key 立即失效；名称/作用域/限流/过期配置与使用审计全部保留。`}
          confirmText="轮换"
          onConfirm={() => rotate(rotating)}
          onClose={() => setRotating(null)}
        />
      )}

      {/* M3 手机页头「更多」菜单：调试台（桌面仍为页头平铺按钮） */}
      {isMobile && (
        <ActionSheet
          open={moreOpen}
          title="API Key 操作"
          onClose={() => setMoreOpen(false)}
          actions={[{ label: '打开调试台', onSelect: () => setDebug({ open: true, flowId: null }) }]}
        />
      )}

      {/* 在线调试台 */}
      {debug.open && <DebugDrawer flowId={debug.flowId} onClose={() => setDebug({ open: false, flowId: null })} />}

      {/* Run28-B：调用明细分页抽屉（单次调用记录下钻） */}
      {runsKey && <KeyRunsDrawer item={runsKey} onClose={() => setRunsKey(null)} />}
    </div>
  )
}

/* ============ R3 测试调用（独立组件区：TestCallDialog + 错误分类，勿与 M1/O7 并行卡纠缠） ============ */

/** 开放端口错误分类 → 用户可读提示（401/403/422 等按后端语义归类） */
function classifyOpenError(status: number, detail: string): string {
  if (status === 401) return `Key 无效：${detail || '未找到该 Key 或登录凭证'}`
  if (status === 403) return detail || 'Key 无权访问该流程（禁用/过期/作用域不符）'
  if (status === 404) return '流程或版本不存在（可能已删除或未发布）'
  if (status === 422) return `参数缺失或校验失败：${detail || 'DSL 校验未通过'}`
  if (status === 429) return '触发限流：该 Key 每分钟请求数已达上限'
  if (status === 400) return `流程执行失败：${detail || '请检查流程参数'}`
  return detail || `请求失败（HTTP ${status}）`
}

function TestCallDialog({
  item,
  plaintext,
  flows,
  onClose,
  onDone,
}: {
  item: ApiKeyItem
  /** 新建成功那一刻持有的 Key 明文；行内入口为空（服务端只存哈希） */
  plaintext: string
  flows: any[]
  onClose: () => void
  /** 调用成功后回调（父组件刷新列表，更新「最近使用」） */
  onDone: () => void
}) {
  const [keyText, setKeyText] = useState(plaintext)
  const [calling, setCalling] = useState(false)
  const [result, setResult] = useState<{ ok: boolean; status: number; durationMs?: number; rows?: number; text: string } | null>(null)
  // Run35-D：白名单 Key 无 flow_id——取白名单首个流程定位测试目标
  const flow = flows.find((f) => f.id === scopeFlowId(item))
  const published = Boolean(flow?.current_version)

  const run = async () => {
    if (!flow || !published || !keyText.trim()) return
    setCalling(true)
    setResult(null)
    const t0 = performance.now()
    try {
      const res = await fetch(openApiUrl(flow.id, flow.current_version), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${keyText.trim()}` },
        body: '{}',
      })
      const rawText = await res.text()
      let data: any = null
      try {
        data = rawText ? JSON.parse(rawText) : null
      } catch {
        data = rawText
      }
      const ms = Math.max(1, Math.round(performance.now() - t0))
      if (res.ok) {
        const meta = data?.meta ?? {}
        const r = data?.result
        const rows = r?.count ?? r?.records?.length ?? (Array.isArray(r) ? r.length : undefined)
        const dur = Math.max(1, meta.duration_ms ?? ms)
        setResult({ ok: true, status: res.status, durationMs: dur, rows, text: rawText.slice(0, 400) })
        toast.success(`调用成功（用时 ${dur} ms${rows !== undefined ? `，${rows} 行` : ''}）`)
        onDone()
      } else {
        const detail = typeof data?.detail === 'string' ? data.detail : ''
        setResult({ ok: false, status: res.status, text: classifyOpenError(res.status, detail) })
        toast.error(`测试调用失败（HTTP ${res.status}）`)
      }
    } catch (e: any) {
      setResult({ ok: false, status: 0, text: `请求失败：${e?.message || e}` })
      toast.error('测试调用失败：网络错误或超时')
    } finally {
      setCalling(false)
    }
  }

  return (
    <Modal title={`测试调用「${item.name}」`} width={560} onClose={onClose}>
      <div className="space-y-3">
        <p className="text-xs text-[#6f6f78]">
          用该 Key 真实调用绑定流程的开放端口（空参数 POST{' '}
          <code className="font-mono text-[#a1a1aa]">/api/open/&#123;flow_id&#125;/&#123;version&#125;</code>
          ），验证 Key 是否可用、链路是否打通。
        </p>

        <div className="flex flex-wrap items-center gap-2 text-[12px]">
          <span className="text-[var(--text-2)]">绑定流程：</span>
          {flow ? (
            <span className="code-chip">
              #{flow.id} {flow.name}
            </span>
          ) : (
            <span className="badge badge-red">流程不存在或已归档</span>
          )}
          {flow && (published ? <span className="badge badge-green">{flow.current_version} 已发布</span> : <span className="badge badge-amber">未发布</span>)}
          <span className="code-chip tnum">{item.rate_limit_per_minute}/min</span>
        </div>

        {flow && !published && (
          <div className="rounded-md border border-[#f59e0b]/40 bg-[#f59e0b]/10 px-3 py-2 text-xs text-[#fbbf24]">
            流程未发布，发布后可用——请先到「流程」页发布该流程，再回来测试。
          </div>
        )}

        {!flow && (
          <div className="rounded-md border border-[#ef4444]/40 bg-[#ef4444]/10 px-3 py-2 text-xs text-[#fca5a5]">
            绑定流程不存在或已归档，无法测试调用。
          </div>
        )}

        {flow && published && (
          <>
            <div>
              <div className="label !mb-1">API Key 明文</div>
              <input
                className="input font-mono text-[12px]"
                placeholder="Key 明文仅在创建时展示一次，请粘贴…"
                value={keyText}
                onChange={(e) => setKeyText(e.target.value)}
                spellCheck={false}
              />
              {!plaintext && (
                <div className="mt-1 text-[11px] text-[var(--text-3)]">行内入口没有 Key 明文（服务端只存哈希），请粘贴创建时保存的 Key。</div>
              )}
            </div>
            <div className="hint">
              这是一次真实调用：计入该 Key 的每分钟限流（{item.rate_limit_per_minute}/min）与「最近使用」记录，并写入运行历史。
            </div>
            <div className="flex items-center gap-2">
              <button onClick={run} disabled={calling || !keyText.trim()} className="btn btn-primary text-[12px]">
                {calling ? '调用中…' : '开始测试（真实调用）'}
              </button>
              {result && (result.ok ? <span className="badge badge-green ds-fade-in">✓ 调用成功</span> : <span className="badge badge-red ds-fade-in">✗ 调用失败</span>)}
            </div>
            {result && (
              <div
                className={`ds-fade-in rounded-md border px-3 py-2 text-xs leading-relaxed ${
                  result.ok
                    ? 'border-[#22c55e]/30 bg-[#22c55e]/10 text-[#86efac]'
                    : 'border-[#ef4444]/40 bg-[#ef4444]/10 text-[#fca5a5]'
                }`}
              >
                {result.ok
                  ? `调用成功（用时 ${result.durationMs ?? '—'} ms${result.rows !== undefined ? `，${result.rows} 行` : ''}）· HTTP ${result.status}`
                  : result.text}
              </div>
            )}
          </>
        )}
      </div>
    </Modal>
  )
}

/* ============ Run28-B 调用明细抽屉（分页列表，点击行跳 MonitorPage） ============ */

const RUNS_PAGE_SIZE = 20

/** 状态徽标（与 MonitorPage / RunDetailDrawer 同款语义配色） */
const RUN_STATUS_LABEL: Record<string, { label: string; cls: string }> = {
  ok: { label: '成功', cls: 'badge-green' },
  error: { label: '失败', cls: 'badge-red' },
  rate_limited: { label: '限流', cls: 'badge-amber' },
  running: { label: '运行中', cls: 'badge-blue' },
  cancelled: { label: '已取消', cls: 'badge-violet' },
}

const RUNS_PAGE_BTN =
  'rounded-md border border-[var(--border)] bg-[var(--bg2)] px-2.5 py-1 text-[11px] text-[var(--text-2)] transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--bg3)] hover:text-[var(--text)] disabled:cursor-not-allowed disabled:opacity-40'

function KeyRunsDrawer({ item, onClose }: { item: ApiKeyItem; onClose: () => void }) {
  const [items, setItems] = useState<ApiKeyRunItem[] | null>(null)
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const navigate = useNavigate()
  const totalPages = Math.max(1, Math.ceil(total / RUNS_PAGE_SIZE))

  /** 拉取指定页（1 起）：limit/offset 同 list_runs 风格，新 → 旧 */
  const load = useCallback(
    async (p: number) => {
      setLoading(true)
      setError('')
      try {
        const r = await apiKeyApi.runs(item.id, { limit: RUNS_PAGE_SIZE, offset: (p - 1) * RUNS_PAGE_SIZE })
        setItems(r.items)
        setTotal(r.total)
        setPage(p)
      } catch (err: any) {
        setError(err.message)
      } finally {
        setLoading(false)
      }
    },
    [item.id],
  )

  useEffect(() => {
    load(1)
  }, [load])

  /** 点击行 → 监控页对应 run 列表（?flow_id=&source=open 直达；孤儿行无流程可定位） */
  const jump = (r: ApiKeyRunItem) => {
    if (!r.flow_id) return
    navigate(`/monitor?flow_id=${r.flow_id}&source=open`)
  }

  const fmtMs = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${ms} ms`)

  return (
    <Modal title={`调用明细「${item.name}」`} width={860} onClose={onClose}>
      <div data-testid="run28b-runs-drawer" className="space-y-3">
        <div className="flex items-center justify-between text-[12px] text-[var(--text-2)]">
          <span>
            Key <span className="code-chip">#{item.id}</span> 的开放端口调用记录（新 → 旧）
          </span>
          {items && (
            <span data-testid="run28b-runs-total" className="tnum">
              共 {total} 次调用
            </span>
          )}
        </div>

        {error && <LoadError message={`调用明细加载失败：${error}`} onRetry={() => load(page)} />}
        {loading && items === null ? (
          <div data-testid="run28b-runs-loading" className="py-2">
            <TableSkeleton rows={6} cols={7} />
          </div>
        ) : items && items.length === 0 ? (
          <EmptyState
            bare
            compact
            dataTestId="run28b-runs-empty"
            title="暂无调用记录"
            description={`Key「${item.name}」还没有任何开放端口调用。绑定流程后由调用方以该 Key 鉴权触发的运行（来源 open）会逐条出现在这里。`}
          />
        ) : items ? (
          <>
            <div className="overflow-x-auto rounded-lg border border-[var(--border)]">
              <table data-testid="run28b-runs-table" className="tbl">
                <thead>
                  <tr>
                    <th>时间</th>
                    <th>流程</th>
                    <th>版本</th>
                    <th>状态</th>
                    <th className="text-right">耗时</th>
                    <th className="text-right">行数</th>
                    <th>错误摘要</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((r) => {
                    const st = RUN_STATUS_LABEL[r.status]
                    return (
                      <tr
                        key={r.run_id}
                        data-testid={`run28b-run-row-${r.run_id}`}
                        onClick={() => jump(r)}
                        title={r.flow_id ? `运行 #${r.run_id} · 点击查看监控页` : `运行 #${r.run_id}`}
                        className={r.flow_id ? 'cursor-pointer' : ''}
                      >
                        <td className="whitespace-nowrap text-[var(--text-2)]">{fmtTime(r.created_at)}</td>
                        <td className="max-w-[170px] truncate" title={r.flow_name || (r.flow_id ? `#${r.flow_id}` : '')}>
                          {r.flow_name || (r.flow_id ? <span className="font-mono text-[11px]">#{r.flow_id}</span> : '—')}
                        </td>
                        <td className="font-mono text-[11px] text-[var(--text-2)]">{r.version || '—'}</td>
                        <td>
                          <span className={`badge ${st ? st.cls : ''}`}>{st ? st.label : r.status}</span>
                        </td>
                        <td className="tnum whitespace-nowrap text-right text-[var(--text-2)]">{fmtMs(r.duration_ms)}</td>
                        <td className="tnum text-right text-[var(--text-2)]">{r.row_count}</td>
                        <td
                          className="max-w-[240px] truncate text-[11px] text-[var(--text-3)]"
                          title={r.error || undefined}
                        >
                          {r.error || '—'}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
            <div className="flex items-center justify-between">
              <span className="tnum text-[11px] text-[var(--text-3)]">
                第 {page} / {totalPages} 页{loading ? ' · 加载中…' : ''}
              </span>
              <div className="flex gap-1">
                <button
                  data-testid="run28b-runs-prev"
                  className={RUNS_PAGE_BTN}
                  disabled={loading || page <= 1}
                  onClick={() => load(page - 1)}
                >
                  ‹ 上一页
                </button>
                <button
                  data-testid="run28b-runs-next"
                  className={RUNS_PAGE_BTN}
                  disabled={loading || page >= totalPages}
                  onClick={() => load(page + 1)}
                >
                  下一页 ›
                </button>
              </div>
            </div>
          </>
        ) : null}
      </div>
    </Modal>
  )
}
