import { useEffect, useState } from 'react'
import { dataSourceApi } from '../api/client'
import type { DataSource } from '../types'

const EMPTY = { name: '', db_type: 'mysql', host: '', port: 3306, database: '', username: '', password: '', options: {} }

export default function DataSourcesPage() {
  const [items, setItems] = useState<DataSource[]>([])
  const [form, setForm] = useState<any>(EMPTY)
  const [showForm, setShowForm] = useState(false)
  const [testing, setTesting] = useState<number | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)

  const load = async () => setItems(await dataSourceApi.list())
  useEffect(() => {
    load()
  }, [])

  const create = async (e: React.FormEvent) => {
    e.preventDefault()
    setMsg(null)
    try {
      await dataSourceApi.create(form)
      setShowForm(false)
      setForm(EMPTY)
      load()
    } catch (err: any) {
      setMsg({ ok: false, text: err.message })
    }
  }

  const test = async (id: number) => {
    setTesting(id)
    try {
      const r = await dataSourceApi.test(id)
      setMsg({ ok: true, text: `数据源 #${id}: ${r.message}` })
    } catch (err: any) {
      setMsg({ ok: false, text: `数据源 #${id}: ${err.message}` })
    } finally {
      setTesting(null)
    }
  }

  const remove = async (id: number, name: string) => {
    if (!confirm(`删除数据源「${name}」？`)) return
    await dataSourceApi.remove(id)
    load()
  }

  const set = (k: string, v: any) => setForm({ ...form, [k]: v })

  return (
    <div className="p-6">
      <div className="mb-4 flex items-center justify-between">
        <h1 className="text-xl font-bold text-gray-800">数据源管理</h1>
        <button onClick={() => setShowForm(!showForm)} className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700">
          {showForm ? '收起' : '+ 新增数据源'}
        </button>
      </div>

      {msg && (
        <div className={`mb-4 rounded px-3 py-2 text-sm ${msg.ok ? 'bg-green-50 text-green-700' : 'bg-red-50 text-red-600'}`}>
          {msg.text}
        </div>
      )}

      {showForm && (
        <form onSubmit={create} className="mb-6 grid gap-3 rounded-xl border border-gray-200 bg-white p-4 sm:grid-cols-2 lg:grid-cols-4">
          <input className="rounded border border-gray-300 px-2 py-1.5 text-sm" placeholder="名称 *" value={form.name} onChange={(e) => set('name', e.target.value)} required />
          <select className="rounded border border-gray-300 px-2 py-1.5 text-sm" value={form.db_type} onChange={(e) => set('db_type', e.target.value)}>
            <option value="mysql">MySQL</option>
            <option value="postgresql">PostgreSQL</option>
            <option value="sqlite">SQLite</option>
          </select>
          {form.db_type === 'sqlite' ? (
            <input className="rounded border border-gray-300 px-2 py-1.5 text-sm sm:col-span-2" placeholder="SQLite 文件路径（容器内）" value={form.options?.path || ''} onChange={(e) => set('options', { path: e.target.value })} />
          ) : (
            <>
              <input className="rounded border border-gray-300 px-2 py-1.5 text-sm" placeholder="主机" value={form.host} onChange={(e) => set('host', e.target.value)} />
              <input className="rounded border border-gray-300 px-2 py-1.5 text-sm" placeholder="端口" type="number" value={form.port} onChange={(e) => set('port', Number(e.target.value))} />
              <input className="rounded border border-gray-300 px-2 py-1.5 text-sm" placeholder="数据库名" value={form.database} onChange={(e) => set('database', e.target.value)} />
              <input className="rounded border border-gray-300 px-2 py-1.5 text-sm" placeholder="用户名" value={form.username} onChange={(e) => set('username', e.target.value)} />
              <input className="rounded border border-gray-300 px-2 py-1.5 text-sm" placeholder="密码（加密存储）" type="password" value={form.password} onChange={(e) => set('password', e.target.value)} />
            </>
          )}
          <button type="submit" className="rounded-lg bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700">
            保存
          </button>
        </form>
      )}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {items.map((ds) => (
          <div key={ds.id} className="rounded-xl border border-gray-200 bg-white p-4 shadow-sm">
            <div className="flex items-center justify-between">
              <span className="text-base font-semibold text-gray-800">{ds.name}</span>
              <span className="rounded bg-blue-50 px-2 py-0.5 text-xs font-medium text-blue-600">{ds.db_type}</span>
            </div>
            <div className="mt-2 space-y-0.5 text-sm text-gray-500">
              {ds.db_type === 'sqlite' ? (
                <div>路径: {ds.options?.path || ds.database || '-'}</div>
              ) : (
                <>
                  <div>
                    {ds.host}:{ds.port}/{ds.database}
                  </div>
                  <div>用户: {ds.username || '-'} · 密码: 已加密存储 🔒</div>
                </>
              )}
            </div>
            <div className="mt-3 flex gap-2">
              <button onClick={() => test(ds.id)} disabled={testing === ds.id} className="rounded bg-gray-100 px-2 py-1 text-xs text-gray-600 hover:bg-gray-200 disabled:opacity-50">
                {testing === ds.id ? '测试中…' : '测试连接'}
              </button>
              <button onClick={() => remove(ds.id, ds.name)} className="rounded bg-red-50 px-2 py-1 text-xs text-red-500 hover:bg-red-100">
                删除
              </button>
            </div>
          </div>
        ))}
        {items.length === 0 && (
          <div className="rounded-xl border border-dashed border-gray-300 p-10 text-center text-gray-400 sm:col-span-2 lg:col-span-3">
            还没有数据源。新增一个 MySQL / PostgreSQL / SQLite 连接，供流程查询使用。
          </div>
        )}
      </div>
    </div>
  )
}
