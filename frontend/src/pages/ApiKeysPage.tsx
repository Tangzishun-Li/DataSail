import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { apiKeyApi, flowApi } from '../api/client'
import EmptyState from '../components/EmptyState'
import { LoadError, TableSkeleton } from '../components/Skeleton'
import { ConfirmDialog, Select } from '../components/ui'
import { copyText } from '../lib/clipboard'
import { fmtTime, parseServerTime } from '../lib/time'
import { toast } from '../lib/toast'
import DebugDrawer from '../components/DebugDrawer'
import type { ApiKeyItem } from '../types'

const EMPTY_FORM = { name: '', flow_id: '', rate_limit_per_minute: 60, expires_at: '' }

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
export default function ApiKeysPage() {
  const [keys, setKeys] = useState<ApiKeyItem[]>([])
  const [flows, setFlows] = useState<any[]>([])
  const [form, setForm] = useState(EMPTY_FORM)
  const [newKey, setNewKey] = useState('')
  const [editing, setEditing] = useState<ApiKeyItem | null>(null)
  const [deleting, setDeleting] = useState<ApiKeyItem | null>(null)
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
  }
  useEffect(() => {
    load()
  }, [])

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    const body: any = {
      name: form.name,
      flow_id: form.flow_id ? Number(form.flow_id) : null,
      rate_limit_per_minute: Number(form.rate_limit_per_minute),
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
        setCopiedNew(false)
        toast.success(`已创建 Key「${body.name}」`)
      }
      setForm(EMPTY_FORM)
      load()
    } catch (err: any) {
      toast.error(`操作失败：${err.message}`)
    }
  }

  const startEdit = (k: ApiKeyItem) => {
    setNewKey('')
    setEditing(k)
    setForm({
      name: k.name,
      flow_id: k.flow_id ? String(k.flow_id) : '',
      rate_limit_per_minute: k.rate_limit_per_minute,
      expires_at: k.expires_at ? toLocalInput(k.expires_at) : '',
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

  const remove = async (k: ApiKeyItem) => {
    try {
      await apiKeyApi.remove(k.id)
      setDeleting(null)
      toast.success(`已删除 Key「${k.name}」`)
      load()
    } catch (err: any) {
      toast.error(`删除失败：${err.message}`)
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
    <div className="mx-auto max-w-6xl p-6">
      {/* 页面标题区：标题 + 说明 + 次要操作 */}
      <div className="page-head">
        <div>
          <h1 className="text-[20px] font-bold tracking-tight text-[var(--text)]">API Key</h1>
          <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-[var(--text-3)]">
            调用开放端口 <code className="font-mono text-[var(--text-2)]">POST /api/open/&#123;flow_id&#125;/&#123;version&#125;</code>，请求头
            <code className="font-mono text-[var(--text-2)]"> Authorization: Bearer *** Key&gt;</code>。Key 与登录态完全隔离，调用方无需账号。
            每行「调试」打开在线调试台（openapi.json 驱动参数表单，真实调用开放端口）。
          </p>
        </div>
        <button onClick={() => setDebug({ open: true, flowId: null })} className="btn px-4">
          打开调试台
        </button>
      </div>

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
            Key 创建成功（仅显示一次，请立即保存）
          </div>
          <div className="flex items-start gap-2">
            <code className="block flex-1 break-all rounded-md bg-[var(--bg-inset)] p-2.5 font-mono text-[13px] text-[var(--text)]">{newKey}</code>
            <button onClick={copyNewKey} title="复制 Key" aria-label="复制 Key" className="btn shrink-0 text-[11px]">
              {copiedNew ? <IconCheck className="ds-check text-[var(--text-ok)]" /> : <IconCopy />}
              {copiedNew ? '已复制' : '复制'}
            </button>
          </div>
        </div>
      )}

      {editing && (
        <div className="card mb-4 rounded-[14px] border-[rgba(56,189,248,0.4)] p-3 text-xs text-[var(--text-info)]">
          正在编辑 Key「{editing.name}」（Key 值保持不变，仅更新 名称/作用域/限流/过期）
        </div>
      )}

      <form onSubmit={submit} className="card mb-5 grid gap-3 rounded-[14px] p-4 sm:grid-cols-5">
        <input className="input" placeholder="Key 名称（必填）" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
        <Select
          value={form.flow_id}
          options={['', ...flows.map((f) => String(f.id))]}
          onChange={(v) => setForm({ ...form, flow_id: v })}
          placeholder="不限流程"
          optionLabels={{ ...Object.fromEntries(flows.map((f) => [String(f.id), `#${f.id} ${f.name}`])) }}
        />
        <input className="input" type="number" min={1} placeholder="每分钟限流" value={form.rate_limit_per_minute} onChange={(e) => setForm({ ...form, rate_limit_per_minute: Number(e.target.value) })} />
        <input className="input" type="datetime-local" value={form.expires_at} onChange={(e) => setForm({ ...form, expires_at: e.target.value })} />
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
      ) : (
        <div className="card ds-fade-in overflow-x-auto rounded-[14px]">
          <table className="tbl">
          <thead>
            <tr>
              <th>名称</th>
              <th>Key</th>
              <th>作用域</th>
              <th>限流</th>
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
              <th>状态</th>
              <th className="text-right">操作</th>
            </tr>
          </thead>
          <tbody>
            {filteredKeys.map((k) => {
              const exp = expiryState(k)
              return (
                <tr
                  key={k.id}
                  className={`group odd:bg-white/[0.02]${exp.kind === 'soon' ? ' row-warn' : exp.kind === 'expired' ? ' row-expired' : ''}`}
                >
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
                  <td>{k.flow_id ? <span className="code-chip">流程 #{k.flow_id}</span> : '全部'}</td>
                  <td>
                    <span className="code-chip tnum" title={`每分钟最多 ${k.rate_limit_per_minute} 次请求`}>
                      {k.rate_limit_per_minute}/min
                    </span>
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
                    <button onClick={() => toggle(k)} className={`badge cursor-pointer ${k.enabled ? 'badge-green' : ''}`}>
                      {k.enabled ? '启用' : '禁用'}
                    </button>
                  </td>
                  <td className="text-right">
                    <div className="flex justify-end gap-1 opacity-0 transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100">
                      <button onClick={() => startEdit(k)} className="btn px-2 py-1 text-[11px]">
                        编辑
                      </button>
                      <button onClick={() => setDebug({ open: true, flowId: k.flow_id })} className="btn btn-ghost px-2 py-1 text-[11px]">
                        调试
                      </button>
                      <button onClick={() => setDeleting(k)} className="btn btn-danger px-2 py-1 text-[11px]">
                        删除
                      </button>
                    </div>
                  </td>
                </tr>
              )
            })}
            {keys.length === 0 && (
              <tr>
                <td colSpan={8}>
                  <EmptyState
                    bare
                    compact
                    title="还没有 API Key"
                    description="先发布一个流程，再创建 Key 绑定开放端口；调用方凭 Key 即可访问，无需登录。"
                    action={
                      <button onClick={() => navigate('/flows')} className="btn btn-primary">
                        去发布流程
                      </button>
                    }
                  />
                </td>
              </tr>
            )}
            {filteredKeys.length === 0 && keys.length > 0 && (
              <tr>
                <td colSpan={8}>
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

      {/* 删除确认 */}
      {deleting && (
        <ConfirmDialog
          title="删除 API Key"
          message={`删除 Key「${deleting.name}」？使用它的调用方将立即无法访问开放端口。`}
          confirmText="删除"
          danger
          onConfirm={() => remove(deleting)}
          onClose={() => setDeleting(null)}
        />
      )}

      {/* 在线调试台 */}
      {debug.open && <DebugDrawer flowId={debug.flowId} onClose={() => setDebug({ open: false, flowId: null })} />}
    </div>
  )
}
