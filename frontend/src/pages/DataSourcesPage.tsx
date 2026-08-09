import { useEffect, useState } from 'react'
import { dataSourceApi } from '../api/client'
import EmptyState from '../components/EmptyState'
import { CardListSkeleton, LoadError, TableSkeleton } from '../components/Skeleton'
import { ConfirmDialog, Modal, Select } from '../components/ui'
import { toast } from '../lib/toast'
import type { DataSource } from '../types'

const EMPTY = { name: '', db_type: 'mysql', host: '', port: 3306, database: '', username: '', password: '', options: {} }

const DB_LABELS: Record<string, string> = { mysql: 'MySQL', postgresql: 'PostgreSQL', sqlite: 'SQLite' }

export default function DataSourcesPage() {
  const [form, setForm] = useState<any>(EMPTY)
  const [editing, setEditing] = useState<DataSource | null>(null)
  const [showForm, setShowForm] = useState(false)
  const [testing, setTesting] = useState<number | null>(null)
  const [deleting, setDeleting] = useState<DataSource | null>(null)
  // B3：删除前先查引用该数据源的流程，弹窗里列出影响面
  const [refs, setRefs] = useState<{ total: number; flows: { id: number; name: string }[] } | null>(null)
  const [refsLoading, setRefsLoading] = useState(false)
  /** D2：列表加载态 / 加载失败态 */
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')

  const load = async () => {
    setLoading(true)
    setLoadError('')
    try {
      setItems(await dataSourceApi.list())
    } catch (err: any) {
      setLoadError(err.message)
    } finally {
      setLoading(false)
    }
  }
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
    try {
      if (editing) {
        await dataSourceApi.patch(editing.id, form)
        const refs = await dataSourceApi.referencingFlows(editing.id)
        closeForm()
        load()
        if (refs.length > 0) {
          toast.success(
            `已保存。该数据源被 ${refs.length} 个流程引用：${refs.map((r) => `「${r.name}」`).join('、')}。如修改了连接信息，请到相关流程重新测试运行。`,
          )
        } else {
          toast.success('已保存。')
        }
      } else {
        await dataSourceApi.create(form)
        closeForm()
        toast.success(`已创建数据源「${form.name}」`)
        load()
      }
    } catch (err: any) {
      toast.error(err.message)
    }
  }

  const test = async (id: number) => {
    setTesting(id)
    try {
      const r = await dataSourceApi.test(id)
      toast.success(`数据源 #${id}: ${r.message}`)
    } catch (err: any) {
      toast.error(`数据源 #${id}: ${err.message}`)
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
    try {
      await dataSourceApi.remove(ds.id)
      setDeleting(null)
      setRefs(null)
      toast.success(`已删除数据源「${ds.name}」`)
      load()
    } catch (err: any) {
      toast.error(`删除失败：${err.message}`)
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
        <button onClick={openCreate} className="btn btn-primary">
          新增数据源
        </button>
      </div>

      {loading && items.length === 0 ? (
        <CardListSkeleton count={6} />
      ) : loadError && items.length === 0 ? (
        <LoadError message={`数据源列表加载失败：${loadError}`} onRetry={load} />
      ) : items.length === 0 ? (
        <EmptyState
          title="还没有数据源"
          description="新增一个 MySQL / PostgreSQL / SQLite 连接，供流程查询节点使用。"
          action={
            <button onClick={openCreate} className="btn btn-primary">
              新增数据源
            </button>
          }
        />
      ) : (
        <>
          {showForm && (
            <form ref={formRef} onSubmit={create} className="card mb-6 grid gap-3 p-4 sm:grid-cols-2 lg:grid-cols-4">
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
            <EmptyState
              title="还没有数据源"
              description="新增一个 MySQL / PostgreSQL / SQLite 连接，供流程查询节点使用。"
              action={
                <button onClick={openForm} className="btn btn-primary">
                  新增数据源
                </button>
                <button onClick={() => openEdit(ds)} className="btn text-[11px]">
                  编辑
                </button>
                <button onClick={() => confirmDelete(ds)} className="btn btn-danger text-[11px]">
                  删除
                </button>
              </div>
            </div>
          )}
        </>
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

      {/* 删除确认：列出引用该数据源的流程（B3），无引用保持现状文案 */}
      {deleting && (
        <ConfirmDialog
          title="删除数据源"
          message={
            refsLoading ? (
              <div className="py-2">
                <div className="mb-2 text-xs text-[#6f6f78]">正在查询引用该数据源的流程…</div>
                <TableSkeleton rows={2} cols={3} />
              </div>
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
