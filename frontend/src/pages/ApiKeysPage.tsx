import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { apiKeyApi, flowApi } from '../api/client'
import EmptyState from '../components/EmptyState'
import { LoadError, TableSkeleton } from '../components/Skeleton'
import { ConfirmDialog, Select } from '../components/ui'
import { toast } from '../lib/toast'
import type { ApiKeyItem } from '../types'

const EMPTY_FORM = { name: '', flow_id: '', rate_limit_per_minute: 60, expires_at: '' }

/** ISO 时间 → datetime-local 输入框值（本地时区） */
const toLocalInput = (iso: string) => {
  const d = new Date(iso)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

const DAY_MS = 86_400_000
/** 到期预警阈值：距过期 ≤ 7 天视为「即将到期」 */
const WARN_DAYS = 7
/** 顶部预警条关闭标记（sessionStorage，仅本次会话记住） */
const BANNER_KEY = 'apikeys_expiry_banner_dismissed'

type ExpiryState = 'ok' | 'soon' | 'expired'

/** 到期状态：null=永久；<=0 天=已过期；<=7 天=即将到期；其余正常 */
const expiryOf = (iso: string | null): { state: ExpiryState; days: number | null } => {
  if (!iso) return { state: 'ok', days: null }
  const days = Math.ceil((new Date(iso).getTime() - Date.now()) / DAY_MS)
  if (days <= 0) return { state: 'expired', days }
  return { state: days <= WARN_DAYS ? 'soon' : 'ok', days }
}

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
  /** S3：顶部预警条是否已被本次会话关闭 */
  const [bannerDismissed, setBannerDismissed] = useState(() => sessionStorage.getItem(BANNER_KEY) === '1')

  /** S3：按 expires_at 升序（即将到期/已过期排前），无过期时间排最后（后端列表接口不支持排序，前端排） */
  const sortedKeys = [...keys].sort((a, b) => {
    if (!a.expires_at) return 1
    if (!b.expires_at) return -1
    return new Date(a.expires_at).getTime() - new Date(b.expires_at).getTime()
  })
  const soonCount = keys.filter((k) => expiryOf(k.expires_at).state === 'soon').length
  const expiredCount = keys.filter((k) => expiryOf(k.expires_at).state === 'expired').length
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

  return (
    <div className="mx-auto max-w-6xl p-6">
      <h1 className="text-lg font-bold text-[#e4e4e7]">API Key</h1>
      <p className="mb-5 mt-0.5 text-xs text-[#6f6f78]">
        调用开放端口 <code className="font-mono text-[#a1a1aa]">POST /api/open/&#123;flow_id&#125;/&#123;version&#125;</code>，请求头
        <code className="font-mono text-[#a1a1aa]"> Authorization: Bearer &lt;API Key&gt;</code>。Key 与登录态完全隔离，调用方无需账号。
      </p>

      {/* S3：到期预警条（可关闭，sessionStorage 记住本次会话） */}
      {showExpiryBanner && (
        <div
          className="card mb-4 flex items-center justify-between gap-3 p-3"
          style={{ background: 'rgba(245, 158, 11, 0.1)', borderColor: 'rgba(245, 158, 11, 0.5)' }}
        >
          <div className="flex items-center gap-2 text-[13px] text-[#fbbf24]">
            <span aria-hidden className="text-[15px] leading-none">⚠</span>
            <span>
              {expiryBannerText}，请及时续期或清理，避免调用方突然 401。
            </span>
          </div>
          <button
            type="button"
            className="btn btn-ghost shrink-0 px-1.5 py-0.5 text-[#fbbf24]/80"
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
        <div className="card mb-4 border-[#22c55e]/40 p-4">
          <div className="mb-1.5 text-xs font-semibold text-[#86efac]">Key 创建成功（仅显示一次，请立即保存）</div>
          <code className="block break-all rounded-md bg-[#151517] p-2.5 font-mono text-[13px] text-[#e4e4e7]">{newKey}</code>
        </div>
      )}

      {editing && (
        <div className="card mb-4 border-[#38bdf8]/40 p-3 text-xs text-[#7dd3fc]">
          正在编辑 Key「{editing.name}」（Key 值保持不变，仅更新 名称/作用域/限流/过期）
        </div>
      )}

      <form onSubmit={submit} className="card mb-5 grid gap-3 p-4 sm:grid-cols-5">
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

      {loading && keys.length === 0 ? (
        <TableSkeleton rows={6} cols={6} />
      ) : loadError && keys.length === 0 ? (
        <LoadError message={`API Key 列表加载失败：${loadError}`} onRetry={load} />
      ) : (
        <div className="card overflow-x-auto">
          <table className="tbl">
          <thead>
            <tr>
              <th>名称</th>
              <th>Key</th>
              <th>作用域</th>
              <th>限流</th>
              <th>过期时间</th>
              <th>状态</th>
              <th className="text-right">操作</th>
            </tr>
          </thead>
          <tbody>
            {sortedKeys.map((k) => {
              const { state, days } = expiryOf(k.expires_at)
              return (
                <tr key={k.id} className={state === 'soon' ? 'row-warn' : state === 'expired' ? 'row-expired' : undefined}>
                  <td className="font-medium text-[#e4e4e7]">{k.name}</td>
                  <td className="font-mono text-[11px] text-[#a1a1aa]">{k.key_prefix}…</td>
                  <td>{k.flow_id ? `流程 #${k.flow_id}` : '全部'}</td>
                  <td>{k.rate_limit_per_minute}/min</td>
                  <td>
                    {k.expires_at ? (
                      <span className="inline-flex items-center gap-1.5">
                        {new Date(k.expires_at).toLocaleString()}
                        {state === 'soon' && days != null && (
                          <span className="badge badge-orange">{days} 天后过期</span>
                        )}
                        {state === 'expired' && <span className="badge badge-red">已过期</span>}
                      </span>
                    ) : (
                      '永久'
                    )}
                  </td>
                  <td>
                    <button onClick={() => toggle(k)} className={`badge cursor-pointer ${k.enabled ? 'badge-green' : ''}`}>
                      {k.enabled ? '启用' : '禁用'}
                    </button>
                  </td>
                  <td className="text-right">
                    <button onClick={() => startEdit(k)} className="btn px-2 py-1 text-[11px]">
                      编辑
                    </button>
                    <button onClick={() => setDeleting(k)} className="btn btn-danger px-2 py-1 text-[11px]">
                      删除
                    </button>
                  </td>
                </tr>
              )
            })}
            {keys.length === 0 && (
              <tr>
                <td colSpan={7}>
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
    </div>
  )
}
