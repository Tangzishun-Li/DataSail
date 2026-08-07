import { useEffect, useState } from 'react'
import { apiKeyApi, flowApi } from '../api/client'
import type { ApiKeyItem } from '../types'

export default function ApiKeysPage() {
  const [keys, setKeys] = useState<ApiKeyItem[]>([])
  const [flows, setFlows] = useState<any[]>([])
  const [form, setForm] = useState({ name: '', flow_id: '', rate_limit_per_minute: 60, expires_at: '' })
  const [newKey, setNewKey] = useState('')

  const load = async () => {
    setKeys(await apiKeyApi.list())
    setFlows(await flowApi.list())
  }
  useEffect(() => {
    load()
  }, [])

  const create = async (e: React.FormEvent) => {
    e.preventDefault()
    const body: any = {
      name: form.name,
      flow_id: form.flow_id ? Number(form.flow_id) : null,
      rate_limit_per_minute: Number(form.rate_limit_per_minute),
    }
    if (form.expires_at) body.expires_at = new Date(form.expires_at).toISOString()
    const r = await apiKeyApi.create(body)
    setNewKey(r.key)
    setForm({ name: '', flow_id: '', rate_limit_per_minute: 60, expires_at: '' })
    load()
  }

  const toggle = async (k: ApiKeyItem) => {
    await apiKeyApi.toggle(k.id, !k.enabled)
    load()
  }

  const remove = async (k: ApiKeyItem) => {
    if (!confirm(`删除 Key「${k.name}」？`)) return
    await apiKeyApi.remove(k.id)
    load()
  }

  return (
    <div className="p-6">
      <h1 className="mb-4 text-xl font-bold text-gray-800">API Key 管理</h1>
      <div className="mb-4 rounded bg-blue-50 px-4 py-3 text-sm text-blue-700">
        调用开放端口：<code className="font-mono">POST /api/open/&#123;flow_id&#125;/&#123;version&#125;</code>，请求头
        <code className="font-mono"> Authorization: Bearer &lt;API Key&gt; </code>。Key 与登录态完全隔离。
      </div>

      {newKey && (
        <div className="mb-4 rounded-lg border border-green-200 bg-green-50 p-4">
          <div className="mb-1 text-sm font-semibold text-green-700">Key 创建成功（仅显示一次，请立即保存）</div>
          <code className="block break-all rounded bg-white p-2 font-mono text-sm text-gray-800">{newKey}</code>
        </div>
      )}

      <form onSubmit={create} className="mb-6 grid gap-3 rounded-xl border border-gray-200 bg-white p-4 sm:grid-cols-5">
        <input className="rounded border border-gray-300 px-2 py-1.5 text-sm" placeholder="Key 名称 *" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
        <select className="rounded border border-gray-300 px-2 py-1.5 text-sm" value={form.flow_id} onChange={(e) => setForm({ ...form, flow_id: e.target.value })}>
          <option value="">不限流程</option>
          {flows.map((f) => (
            <option key={f.id} value={f.id}>
              #{f.id} {f.name}
            </option>
          ))}
        </select>
        <input className="rounded border border-gray-300 px-2 py-1.5 text-sm" type="number" min={1} placeholder="每分钟限流" value={form.rate_limit_per_minute} onChange={(e) => setForm({ ...form, rate_limit_per_minute: Number(e.target.value) })} />
        <input className="rounded border border-gray-300 px-2 py-1.5 text-sm" type="datetime-local" value={form.expires_at} onChange={(e) => setForm({ ...form, expires_at: e.target.value })} />
        <button type="submit" className="rounded-lg bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700">
          创建
        </button>
      </form>

      <table className="w-full rounded-xl border border-gray-200 bg-white text-sm">
        <thead>
          <tr className="border-b border-gray-200 text-left text-xs text-gray-400">
            <th className="px-4 py-2">名称</th>
            <th className="px-4 py-2">Key 前缀</th>
            <th className="px-4 py-2">作用域</th>
            <th className="px-4 py-2">限流</th>
            <th className="px-4 py-2">过期时间</th>
            <th className="px-4 py-2">状态</th>
            <th className="px-4 py-2">操作</th>
          </tr>
        </thead>
        <tbody>
          {keys.map((k) => (
            <tr key={k.id} className="border-b border-gray-100">
              <td className="px-4 py-2 font-medium text-gray-800">{k.name}</td>
              <td className="px-4 py-2 font-mono text-xs text-gray-500">{k.key_prefix}…</td>
              <td className="px-4 py-2 text-gray-600">{k.flow_id ? `流程 #${k.flow_id}` : '全部'}</td>
              <td className="px-4 py-2 text-gray-600">{k.rate_limit_per_minute}/min</td>
              <td className="px-4 py-2 text-gray-600">{k.expires_at ? new Date(k.expires_at).toLocaleString() : '永久'}</td>
              <td className="px-4 py-2">
                <button onClick={() => toggle(k)} className={`rounded px-2 py-0.5 text-xs ${k.enabled ? 'bg-green-50 text-green-600' : 'bg-gray-100 text-gray-400'}`}>
                  {k.enabled ? '启用' : '禁用'}
                </button>
              </td>
              <td className="px-4 py-2">
                <button onClick={() => remove(k)} className="text-xs text-red-400 hover:text-red-600">
                  删除
                </button>
              </td>
            </tr>
          ))}
          {keys.length === 0 && (
            <tr>
              <td colSpan={7} className="px-4 py-10 text-center text-gray-400">
                还没有 API Key。创建一个 Key 来开放你的数据端口。
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}
