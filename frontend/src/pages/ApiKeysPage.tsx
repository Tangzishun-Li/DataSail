import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { apiKeyApi, flowApi } from '../api/client'
import EmptyState from '../components/EmptyState'
import { LoadError, TableSkeleton } from '../components/Skeleton'
import { ConfirmDialog, Select } from '../components/ui'
import { toast } from '../lib/toast'
import DebugDrawer from '../components/DebugDrawer'
import type { ApiKeyItem } from '../types'

const EMPTY_FORM = { name: '', flow_id: '', rate_limit_per_minute: 60, expires_at: '' }

/** ISO 时间 → datetime-local 输入框值（本地时区） */
const toLocalInput = (iso: string) => {
  const d = new Date(iso)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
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
  const [debug, setDebug] = useState<{ open: boolean; flowId: number | null }>({ open: false, flowId: null })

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
      <div className="flex items-start justify-between">
        <div>
          <h1 className="text-lg font-bold text-[#e4e4e7]">API Key</h1>
          <p className="mb-5 mt-0.5 text-xs text-[#6f6f78]">
            调用开放端口 <code className="font-mono text-[#a1a1aa]">POST /api/open/&#123;flow_id&#125;/&#123;version&#125;</code>，请求头
            <code className="font-mono text-[#a1a1aa]"> Authorization: Bearer &lt;API Key&gt;</code>。Key 与登录态完全隔离，调用方无需账号。
            每行「调试」打开在线调试台（openapi.json 驱动参数表单，真实调用开放端口）。
          </p>
        </div>
        <button onClick={() => setDebug({ open: true, flowId: null })} className="btn btn-ghost px-4">
          打开调试台
        </button>
      </div>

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
            {keys.map((k) => (
              <tr key={k.id}>
                <td className="font-medium text-[#e4e4e7]">{k.name}</td>
                <td className="font-mono text-[11px] text-[#a1a1aa]">{k.key_prefix}…</td>
                <td>{k.flow_id ? `流程 #${k.flow_id}` : '全部'}</td>
                <td>{k.rate_limit_per_minute}/min</td>
                <td>{k.expires_at ? new Date(k.expires_at).toLocaleString() : '永久'}</td>
                <td>
                  <button onClick={() => toggle(k)} className={`badge cursor-pointer ${k.enabled ? 'badge-green' : ''}`}>
                    {k.enabled ? '启用' : '禁用'}
                  </button>
                </td>
                <td className="text-right">
                  <button onClick={() => startEdit(k)} className="btn px-2 py-1 text-[11px]">
                    编辑
                  </button>
                  <button onClick={() => setDebug({ open: true, flowId: k.flow_id })} className="btn btn-ghost mr-1.5 px-2 py-1 text-[11px]">
                    调试
                  </button>
                  <button onClick={() => setDeleting(k)} className="btn btn-danger px-2 py-1 text-[11px]">
                    删除
                  </button>
                </td>
              </tr>
            ))}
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

      {/* 在线调试台 */}
      {debug.open && <DebugDrawer flowId={debug.flowId} onClose={() => setDebug({ open: false, flowId: null })} />}
    </div>
  )
}
