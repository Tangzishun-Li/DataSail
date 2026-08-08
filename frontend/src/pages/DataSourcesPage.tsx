import { useEffect, useState } from 'react'
import { dataSourceApi } from '../api/client'
import { ConfirmDialog, Modal, Select } from '../components/ui'
import type { DataSource } from '../types'

const EMPTY = { name: '', db_type: 'mysql', host: '', port: 3306, database: '', username: '', password: '', options: {} }

const DB_LABELS: Record<string, string> = { mysql: 'MySQL', postgresql: 'PostgreSQL', sqlite: 'SQLite' }

export default function DataSourcesPage() {
  const [items, setItems] = useState<DataSource[]>([])
  const [form, setForm] = useState<any>(EMPTY)
  const [editing, setEditing] = useState<DataSource | null>(null)
  const [showForm, setShowForm] = useState(false)
  const [testing, setTesting] = useState<number | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [deleting, setDeleting] = useState<DataSource | null>(null)

  const load = async () => setItems(await dataSourceApi.list())
  useEffect(() => {
    load()
  }, [])

  const openCreate = () => {
    setEditing(null)
    setForm(EMPTY)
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
    })
    setShowForm(true)
  }

  const closeForm = () => {
    setShowForm(false)
    setEditing(null)
    setForm(EMPTY)
  }

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setMsg(null)
    try {
      if (editing) {
        await dataSourceApi.patch(editing.id, form)
        const refs = await dataSourceApi.referencingFlows(editing.id)
        closeForm()
        load()
        if (refs.length > 0) {
          setMsg({
            ok: true,
            text: `已保存。该数据源被 ${refs.length} 个流程引用：${refs.map((r) => `「${r.name}」`).join('、')}。如修改了连接信息，请到相关流程重新测试运行。`,
          })
        } else {
          setMsg({ ok: true, text: '已保存。' })
        }
      } else {
        await dataSourceApi.create(form)
        closeForm()
        load()
      }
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

  const remove = async (ds: DataSource) => {
    await dataSourceApi.remove(ds.id)
    setDeleting(null)
    load()
  }

  const set = (k: string, v: any) => setForm({ ...form, [k]: v })

  return (
    <div className="mx-auto max-w-6xl p-6">
      <div className="mb-5 flex items-center justify-between">
        <div>
          <h1 className="text-lg font-bold text-[#e4e4e7]">数据源</h1>
          <p className="mt-0.5 text-xs text-[#6f6f78]">连接外部业务库，供流程节点查询。连接密码加密存储。</p>
        </div>
        <button onClick={openCreate} className="btn btn-primary">
          新增数据源
        </button>
      </div>

      {msg && (
        <div className={`mb-4 rounded-md border px-3 py-2 text-xs ${msg.ok ? 'border-[#22c55e]/30 bg-[#22c55e]/10 text-[#86efac]' : 'border-[#ef4444]/30 bg-[#ef4444]/10 text-[#fca5a5]'}`}>
          {msg.text}
        </div>
      )}

      {items.length === 0 ? (
        <div className="card border-dashed p-12 text-center">
          <div className="text-sm text-[#a1a1aa]">还没有数据源</div>
          <div className="mt-1 text-xs text-[#6f6f78]">新增一个 MySQL / PostgreSQL / SQLite 连接，供流程查询使用</div>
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
                <button onClick={() => openEdit(ds)} className="btn text-[11px]">
                  编辑
                </button>
                <button onClick={() => setDeleting(ds)} className="btn btn-danger text-[11px]">
                  删除
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* 新增 / 编辑表单弹窗 */}
      {showForm && (
        <Modal title={editing ? `编辑数据源「${editing.name}」` : '新增数据源'} width={560} onClose={closeForm}>
          <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
            <input className="input sm:col-span-2" placeholder="名称（必填）" value={form.name} onChange={(e) => set('name', e.target.value)} required />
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
                <input
                  className="input sm:col-span-2"
                  placeholder={editing ? '密码（留空则保持原密码不变）' : '密码（加密存储）'}
                  type="password"
                  value={form.password}
                  onChange={(e) => set('password', e.target.value)}
                />
              </>
            )}
            {editing && (
              <div className="text-[11px] text-[#6f6f78] sm:col-span-2">提示：修改连接信息后，引用该数据源的流程可能受影响，请保存后重新测试连接。</div>
            )}
            <div className="flex justify-end gap-2 sm:col-span-2">
              <button type="button" onClick={closeForm} className="rounded-lg border border-[#333338] bg-[#232327] px-3 py-1.5 text-[13px] text-[#d4d4d8] transition-colors hover:bg-[#2b2b30]">
                取消
              </button>
              <button type="submit" className="btn btn-primary">
                保存
              </button>
            </div>
          </form>
        </Modal>
      )}

      {/* 删除确认 */}
      {deleting && (
        <ConfirmDialog
          title="删除数据源"
          message={`删除数据源「${deleting.name}」？引用它的流程查询节点将无法运行。`}
          confirmText="删除"
          danger
          onConfirm={() => remove(deleting)}
          onClose={() => setDeleting(null)}
        />
      )}
    </div>
  )
}
