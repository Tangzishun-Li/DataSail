import { useEffect, useRef, useState } from 'react'
import { dataSourceApi } from '../api/client'
import { ConfirmDialog, Select } from '../components/ui'
import { toast } from '../lib/toast'
import type { DataSource } from '../types'

const EMPTY = { name: '', db_type: 'mysql', host: '', port: 3306, database: '', username: '', password: '', options: {} }

const DB_LABELS: Record<string, string> = { mysql: 'MySQL', postgresql: 'PostgreSQL', sqlite: 'SQLite' }

export default function DataSourcesPage() {
  const [items, setItems] = useState<DataSource[]>([])
  const [form, setForm] = useState<any>(EMPTY)
  const [showForm, setShowForm] = useState(false)
  const [testing, setTesting] = useState<number | null>(null)
  const [deleting, setDeleting] = useState<DataSource | null>(null)
  const [refs, setRefs] = useState<{ total: number; flows: { id: number; name: string }[] } | null>(null)
  const [refsLoading, setRefsLoading] = useState(false)
  const [loading, setLoading] = useState(true)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const msgTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  /** A4：创建/删除 busy 态（防重复提交） */
  const [saving, setSaving] = useState(false)
  const [removing, setRemoving] = useState(false)

  const flashMsg = (m: { ok: boolean; text: string }) => {
    setMsg(m)
    if (msgTimer.current) clearTimeout(msgTimer.current)
    msgTimer.current = setTimeout(() => setMsg(null), 6000)
  }

  const load = async () => {
    try {
      setItems(await dataSourceApi.list())
    } catch (err: any) {
      flashMsg({ ok: false, text: err.message || '加载失败' })
    } finally {
      setLoading(false)
    }
  }
  useEffect(() => {
    load().catch((e: any) => setError(e.message))
  }, [])

  const create = async (e: React.FormEvent) => {
    e.preventDefault()
    setMsg(null)
    setSaving(true)
    try {
      await dataSourceApi.create(form)
      setShowForm(false)
      setForm(EMPTY)
      toast('ok', `已创建数据源「${form.name}」`)
      load()
    } catch (err: any) {
      setMsg({ ok: false, text: err.message })
    } finally {
      setSaving(false)
    }
  }

  const test = async (id: number) => {
    setTesting(id)
    try {
      const r = await dataSourceApi.test(id)
      flashMsg({ ok: true, text: `数据源 #${id}: ${r.message}` })
    } catch (err: any) {
      flashMsg({ ok: false, text: `数据源 #${id}: ${err.message}` })
    } finally {
      setTesting(null)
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
    setDeleting(null)
    setRemoving(true)
    try {
      await dataSourceApi.remove(ds.id)
      setRefs(null)
      toast('ok', `已删除数据源「${ds.name}」`)
      load()
    } catch (err: any) {
      toast('err', `删除失败：${err.message}`)
    } finally {
      setRemoving(false)
    }
  }

  const set = (k: string, v: any) => setForm({ ...form, [k]: v })

  return (
    <div className="mx-auto max-w-6xl p-6">
      <div className="page-head">
        <div>
          <h1 className="text-lg font-bold text-[#e4e4e7]">数据源</h1>
          <p className="mt-0.5 text-xs text-[#6f6f78]">连接外部业务库，供流程节点查询。连接密码加密存储。</p>
        </div>
        <button onClick={() => setShowForm(!showForm)} className="btn btn-primary">
          {showForm ? '收起表单' : '新增数据源'}
        </button>
      </div>

      {msg && (
        <div className={`alert mb-4 ${msg.ok ? 'alert-success' : 'alert-error'}`}>{msg.text}</div>
      )}

      {loading ? (
        <div className="loading">加载中…</div>
      ) : (
        <>
          {showForm && (
            <form onSubmit={create} className="card mb-6 grid gap-3 p-4 sm:grid-cols-2 lg:grid-cols-4">
              <input className="input" placeholder="名称（必填）" value={form.name} onChange={(e) => set('name', e.target.value)} required autoFocus />
              <Select
                value={form.db_type}
                options={['mysql', 'postgresql', 'sqlite']}
                optionLabels={DB_LABELS}
                onChange={(v) => set('db_type', v)}
                searchable={false}
              />
              {form.db_type === 'sqlite' ? (
                <input className="input sm:col-span-2" placeholder="SQLite 文件路径（容器内）" value={form.options?.path || ''} onChange={(e) => set('options', { path: e.target.value })} />
              ) : (
                <>
                  <input className="input" placeholder="主机" value={form.host} onChange={(e) => set('host', e.target.value)} />
                  <input className="input" placeholder="端口" type="number" value={form.port} onChange={(e) => set('port', Number(e.target.value))} />
                  <input className="input" placeholder="数据库名" value={form.database} onChange={(e) => set('database', e.target.value)} />
                  <input className="input" placeholder="用户名" value={form.username} onChange={(e) => set('username', e.target.value)} />
                  <input className="input" placeholder="密码（加密存储）" type="password" value={form.password} onChange={(e) => set('password', e.target.value)} />
                </>
              )}
              <button type="submit" disabled={saving} className="btn btn-primary">
                {saving ? '保存中…' : '保存'}
              </button>
            </form>
          )}

          {items.length === 0 ? (
            <div className="card flex flex-col items-center gap-2 border-dashed p-14 text-center">
              <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-full border border-[#3b82f6]/30 bg-[#3b82f6]/10">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
                  <ellipse cx="12" cy="5.5" rx="7" ry="2.5" stroke="#60a5fa" strokeWidth="1.8" />
                  <path d="M5 5.5v7c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5v-7 M5 12.5v7c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5v-7" stroke="#60a5fa" strokeWidth="1.8" strokeLinecap="round" />
                </svg>
              </div>
              <div className="text-sm font-medium text-[#a1a1aa]">还没有数据源</div>
              <div className="text-xs text-[#6f6f78]">新增一个 MySQL / PostgreSQL / SQLite 连接，供流程查询使用</div>
            </div>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {items.map((ds) => (
                <div key={ds.id} className="card flex flex-col p-4">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-[15px] font-semibold text-[#e4e4e7]">{ds.name}</span>
                    <span className="badge badge-blue shrink-0">{DB_LABELS[ds.db_type] || ds.db_type}</span>
                  </div>
                  <div className="mt-2 space-y-1 font-mono text-[11px] text-[#a1a1aa]">
                    {ds.db_type === 'sqlite' ? (
                      <div className="truncate">file: {ds.options?.path || ds.database || '-'}</div>
                    ) : (
                      <>
                        <div>
                          {ds.host}:{ds.port}/{ds.database}
                        </div>
                        <div className="text-[#6f6f78]">用户: {ds.username || '-'} · 密码已加密存储</div>
                      </>
                    )}
                  </div>
                  <div className="mt-3 flex gap-2 border-t border-[#333338] pt-2.5">
                    <button onClick={() => test(ds.id)} disabled={testing === ds.id} className="btn flex-1 justify-center text-[11px]">
                      {testing === ds.id ? '测试中…' : '测试连接'}
                    </button>
                    <button onClick={() => confirmDelete(ds)} disabled={removing} className="btn btn-danger text-[11px]">
                      删除
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </>
      )}

      {/* 删除确认：列出引用该数据源的流程（B3），无引用保持现状文案 */}
      {deleting && (
        <ConfirmDialog
          title="删除数据源"
          message={
            refsLoading ? (
              '正在查询引用该数据源的流程…'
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
                      className="rounded-md border border-[#333338] bg-[#232327] px-2 py-1 font-mono text-[12px] text-[#fca5a5]"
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
    </div>
  )
}
