import { useEffect, useState } from 'react'
import { apiKeyApi, flowApi } from '../api/client'
import { ConfirmDialog, Select } from '../components/ui'
import { toast } from '../lib/toast'
import type { ApiKeyItem } from '../types'

export default function ApiKeysPage() {
  const [keys, setKeys] = useState<ApiKeyItem[]>([])
  const [flows, setFlows] = useState<any[]>([])
  const [form, setForm] = useState({ name: '', flow_id: '', rate_limit_per_minute: 60, expires_at: '' })
  const [newKey, setNewKey] = useState('')
  const [deleting, setDeleting] = useState<ApiKeyItem | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  /** A4：创建/删除/启停中的 busy 态（防重复提交 + 明确 loading） */
  const [busy, setBusy] = useState(false)
  const [toggling, setToggling] = useState<number | null>(null)

  const load = async () => {
    try {
      setKeys(await apiKeyApi.list())
      setFlows(await flowApi.list())
      setError('')
    } catch (err: any) {
      setError(err.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }
  useEffect(() => {
    load().catch((e: any) => setError(e.message))
  }, [])

  const create = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    const body: any = {
      name: form.name,
      flow_id: form.flow_id ? Number(form.flow_id) : null,
      rate_limit_per_minute: Number(form.rate_limit_per_minute),
    }
    if (form.expires_at) body.expires_at = new Date(form.expires_at).toISOString()
    setBusy(true)
    try {
      const r = await apiKeyApi.create(body)
      setNewKey(r.key)
      setForm({ name: '', flow_id: '', rate_limit_per_minute: 60, expires_at: '' })
      load()
    } catch (err: any) {
      toast('err', `创建失败：${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  const toggle = async (k: ApiKeyItem) => {
    setToggling(k.id)
    try {
      await apiKeyApi.toggle(k.id, !k.enabled)
      toast('ok', `已${k.enabled ? '禁用' : '启用'} Key「${k.name}」`)
      load()
    } catch (err: any) {
      toast('err', `操作失败：${err.message}`)
    } finally {
      setToggling(null)
    }
  }

  const remove = async (k: ApiKeyItem) => {
    setDeleting(null)
    try {
      await apiKeyApi.remove(k.id)
      toast('ok', `已删除 Key「${k.name}」`)
      load()
    } catch (err: any) {
      toast('err', `删除失败：${err.message}`)
    }
  }

  return (
    <div className="mx-auto max-w-6xl p-6">
      <div className="page-head">
        <div>
          <h1 className="text-lg font-bold text-[#e4e4e7]">API Key</h1>
          <p className="mt-0.5 text-xs text-[#6f6f78]">
            调用开放端口 <code className="code-chip">POST /api/open/&#123;flow_id&#125;/&#123;version&#125;</code>，请求头
            <code className="code-chip"> Authorization: Bearer &lt;API Key&gt;</code>。Key 与登录态完全隔离，调用方无需账号。
          </p>
        </div>
      </div>

      {error && <div className="alert alert-error mb-4">{error}</div>}

      {newKey && (
        <div className="alert alert-success mb-4 flex-col items-stretch">
          <div className="text-xs font-semibold text-[#86efac]">Key 创建成功（仅显示一次，请立即保存）</div>
          <code className="block break-all rounded-md bg-[#151517] p-2.5 font-mono text-[13px] text-[#e4e4e7]">{newKey}</code>
        </div>
      )}

      {loading ? (
        <div className="loading">加载中…</div>
      ) : (
        <>
          <form onSubmit={create} className="card mb-5 grid gap-3 p-4 sm:grid-cols-5">
        <input className="input" placeholder="Key 名称（必填）" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required autoFocus />
        <Select
          value={form.flow_id}
          options={['', ...flows.map((f) => String(f.id))]}
          onChange={(v) => setForm({ ...form, flow_id: v })}
          placeholder="不限流程"
          optionLabels={{ ...Object.fromEntries(flows.map((f) => [String(f.id), `#${f.id} ${f.name}`])) }}
        />
        <input className="input" type="number" min={1} placeholder="每分钟限流" value={form.rate_limit_per_minute} onChange={(e) => setForm({ ...form, rate_limit_per_minute: Number(e.target.value) })} />
        <input className="input" type="datetime-local" value={form.expires_at} onChange={(e) => setForm({ ...form, expires_at: e.target.value })} />
        <button type="submit" disabled={busy} className="btn btn-primary">
          {busy ? '创建中…' : '创建 Key'}
        </button>
      </form>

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
                <td className="max-w-[180px] truncate font-medium text-[#e4e4e7]" title={k.name}>
                  {k.name}
                </td>
                <td className="whitespace-nowrap font-mono text-[11px] text-[#a1a1aa]">{k.key_prefix}…</td>
                <td className="whitespace-nowrap">{k.flow_id ? `流程 #${k.flow_id}` : '全部'}</td>
                <td className="whitespace-nowrap tabular-nums">{k.rate_limit_per_minute}/min</td>
                <td className="whitespace-nowrap text-[12px] tabular-nums text-[#a1a1aa]">{k.expires_at ? new Date(k.expires_at).toLocaleString() : '永久'}</td>
                <td>
                  <button onClick={() => toggle(k)} disabled={toggling === k.id} className={`badge cursor-pointer ${k.enabled ? 'badge-green' : ''}`}>
                    {toggling === k.id ? '处理中…' : k.enabled ? '启用' : '禁用'}
                  </button>
                </td>
                <td className="text-right">
                  <button onClick={() => setDeleting(k)} className="btn btn-danger px-2 py-1 text-[11px]">
                    删除
                  </button>
                </td>
              </tr>
            ))}
            {keys.length === 0 && (
              <tr>
                <td colSpan={7} className="py-12 text-center">
                  <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-full border border-[#3b82f6]/30 bg-[#3b82f6]/10">
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
                      <circle cx="12" cy="12" r="9" stroke="#60a5fa" strokeWidth="1.8" />
                      <path d="M9.75 7.5h4.5 M12 5.25v4.5" stroke="#60a5fa" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </div>
                  <div className="text-[13px] text-[#a1a1aa]">还没有 API Key</div>
                  <div className="mt-1 text-[11px] text-[#6f6f78]">创建一个 Key 来开放你的数据端口。</div>
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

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
        </>
      )}
    </div>
  )
}
