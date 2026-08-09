import { useEffect, useMemo, useState } from 'react'
import { dataSourceApi } from '../api/client'
import EmptyState from '../components/EmptyState'
import { CardListSkeleton, LoadError, TableSkeleton } from '../components/Skeleton'
import { ConfirmDialog, Modal, Select } from '../components/ui'
import { toast } from '../lib/toast'
import type { DataSource } from '../types'

const EMPTY = { name: '', db_type: 'mysql', host: '', port: 3306, database: '', username: '', password: '', options: {}, tags: [] }

const DB_LABELS: Record<string, string> = { mysql: 'MySQL', postgresql: 'PostgreSQL', sqlite: 'SQLite' }

/** F4 标签输入：回车 / 逗号（中英文）生成 chip，可点 × 删除，退格删最后一个 */
function TagInput({ value, onChange }: { value: string[]; onChange: (tags: string[]) => void }) {
  const [text, setText] = useState('')

  const commit = (raw: string) => {
    const parts = raw
      .split(/[,，]/)
      .map((s) => s.trim())
      .filter(Boolean)
    if (parts.length === 0) return
    onChange([...value, ...parts.filter((p) => !value.includes(p))])
    setText('')
  }

  return (
    <div className="input flex flex-wrap items-center gap-1.5 py-1.5 sm:col-span-2">
      {value.map((t) => (
        <span key={t} className="ds-fade-in inline-flex items-center gap-1 rounded-md bg-[var(--bg-hover)] px-1.5 py-0.5 text-[11px] text-[var(--text-2)]">
          {t}
          <button
            type="button"
            aria-label={`删除标签 ${t}`}
            onClick={() => onChange(value.filter((x) => x !== t))}
            className="rounded-full text-[var(--text-3)] transition-colors hover:bg-[var(--border)] hover:text-[var(--text)]"
          >
            <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </span>
      ))}
      <input
        className="min-w-[120px] flex-1 bg-transparent text-[12px] outline-none placeholder:text-[var(--text-3)]"
        placeholder={value.length === 0 ? '标签（回车或逗号分隔，如：测试 / 订单域）' : '继续添加标签…'}
        value={text}
        onChange={(e) => {
          const v = e.target.value
          if (/[,，]/.test(v)) commit(v)
          else setText(v)
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ',') {
            e.preventDefault()
            commit(text)
          } else if (e.key === 'Backspace' && text === '' && value.length > 0) {
            onChange(value.slice(0, -1))
          }
        }}
      />
    </div>
  )
}

/** 类型徽章：色点 + 弱底色（MySQL 蓝 / PostgreSQL 紫 / SQLite 青） */
const DB_DOT: Record<string, string> = { mysql: '#3b82f6', postgresql: '#8b5cf6', sqlite: '#14b8a6' }
const DB_BADGE: Record<string, string> = {
  mysql: 'border-[rgba(59,130,246,0.4)] bg-[rgba(59,130,246,0.12)] text-[#93c5fd]',
  postgresql: 'border-[rgba(139,92,246,0.4)] bg-[rgba(139,92,246,0.12)] text-[#c4b5fd]',
  sqlite: 'border-[rgba(20,184,166,0.4)] bg-[rgba(20,184,166,0.12)] text-[#5eead4]',
}

/** 连接状态点：未测试灰 / 测试中蓝脉冲 / 成功绿脉动 / 失败红 */
function StatusDot({ state }: { state: 'none' | 'testing' | 'ok' | 'fail' }) {
  const title = state === 'ok' ? '连接正常' : state === 'fail' ? '连接失败' : state === 'testing' ? '测试中…' : '未测试'
  if (state === 'ok') return <span title={title} className="ds-pulse-dot shrink-0" />
  return (
    <span
      title={title}
      className={`h-2 w-2 shrink-0 rounded-full ${
        state === 'testing' ? 'animate-pulse bg-[var(--accent)]' : state === 'fail' ? 'bg-[var(--danger)]' : 'bg-[#3a3a41]'
      }`}
    />
  )
}

export default function DataSourcesPage() {
  const [items, setItems] = useState<DataSource[]>([])
  const [form, setForm] = useState<any>(EMPTY)
  const [editing, setEditing] = useState<DataSource | null>(null)
  const [showForm, setShowForm] = useState(false)
  const [showPwd, setShowPwd] = useState(false)
  const [testing, setTesting] = useState<number | null>(null)
  /** T10：最近一次测试连接结果（绿/红状态点），仅本次会话有效 */
  const [testResult, setTestResult] = useState<Record<number, 'ok' | 'fail'>>({})
  const [deleting, setDeleting] = useState<DataSource | null>(null)
  const [refs, setRefs] = useState<{ total: number; flows: { id: number; name: string }[] } | null>(null)
  const [refsLoading, setRefsLoading] = useState(false)
  /** D2：列表加载态 / 加载失败态 */
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  /** F4：标签筛选（null = 全部） */
  const [filterTag, setFilterTag] = useState<string | null>(null)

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
    setShowPwd(false)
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
      tags: ds.tags || [],
    })
    setShowPwd(false)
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
      setTestResult((prev) => ({ ...prev, [id]: 'ok' }))
      toast.success(`数据源 #${id}: ${r.message}`)
    } catch (err: any) {
      setTestResult((prev) => ({ ...prev, [id]: 'fail' }))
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

  /** F4：全部出现过的标签（按首次出现顺序去重），供筛选条使用 */
  const allTags = useMemo(() => {
    const seen = new Set<string>()
    items.forEach((ds) => (ds.tags || []).forEach((t) => seen.add(t)))
    return [...seen]
  }, [items])
  const filteredItems = filterTag ? items.filter((ds) => (ds.tags || []).includes(filterTag)) : items

  return (
    <div className="mx-auto max-w-6xl p-6">
      {/* 页面标题区：标题 + 说明 + 主操作（渐变按钮） */}
      <div className="page-head">
        <div>
          <h1 className="text-[20px] font-bold tracking-tight text-[var(--text)]">数据源</h1>
          <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-[var(--text-3)]">
            连接外部业务库，供流程节点查询。连接密码加密存储。
          </p>
        </div>
        <button onClick={openCreate} className="btn btn-primary">
          新增数据源
        </button>
      </div>

      {/* F4：标签筛选条（仅当存在标签时展示；点击切换筛选） */}
      {allTags.length > 0 && (
        <div data-testid="ds-tag-filter" className="mb-4 flex flex-wrap items-center gap-1.5">
          <span className="mr-1 text-[11px] text-[var(--text-3)]">按标签筛选</span>
          <button
            onClick={() => setFilterTag(null)}
            className={`rounded-full border px-2.5 py-1 text-[11px] transition-colors ${
              filterTag === null
                ? 'border-[var(--accent)] bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] text-[var(--accent)]'
                : 'border-[var(--border)] bg-[var(--bg-card)] text-[var(--text-2)] hover:border-[var(--text-3)]'
            }`}
          >
            全部
          </button>
          {allTags.map((t) => (
            <button
              key={t}
              onClick={() => setFilterTag(filterTag === t ? null : t)}
              className={`rounded-full border px-2.5 py-1 text-[11px] transition-colors ${
                filterTag === t
                  ? 'border-[var(--accent)] bg-[var(--accent)]/12 text-[var(--accent)]'
                  : 'border-[var(--border)] bg-[var(--bg-card)] text-[var(--text-2)] hover:border-[var(--text-3)]'
              }`}
            >
              {t}
            </button>
          ))}
        </div>
      )}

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
      ) : filteredItems.length === 0 ? (
        <div className="card ds-fade-in flex flex-col items-center gap-2 rounded-[14px] px-6 py-10 text-center">
          <div className="text-[13px] font-medium text-[var(--text-2)]">没有带「{filterTag}」标签的数据源</div>
          <button onClick={() => setFilterTag(null)} className="btn text-[11px]">
            清除筛选
          </button>
        </div>
      ) : (
        <div className="ds-fade-in grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {filteredItems.map((ds) => (
            <div key={ds.id} className="card card-hover rounded-[14px] flex flex-col p-4">
              <div className="flex items-center gap-2">
                <StatusDot state={testing === ds.id ? 'testing' : testResult[ds.id] || 'none'} />
                <span className="truncate text-[15px] font-semibold text-[var(--text)]">{ds.name}</span>
                <span className={`badge ds-fade-in ml-auto inline-flex shrink-0 items-center gap-1.5 ${DB_BADGE[ds.db_type] || ''}`}>
                  <span className="h-1.5 w-1.5 rounded-full" style={{ background: DB_DOT[ds.db_type] || '#a1a1aa' }} />
                  {DB_LABELS[ds.db_type] || ds.db_type}
                </span>
              </div>
              <div className="mt-2.5 space-y-1 font-mono text-[11px] text-[var(--text-2)]">
                {ds.db_type === 'sqlite' ? (
                  <div className="truncate">file: {ds.options?.path || ds.database || '-'}</div>
                ) : (
                  <>
                    <div>
                      {ds.host}:{ds.port}/{ds.database}
                    </div>
                    <div className="text-[var(--text-3)]">用户: {ds.username || '-'} · 密码已加密存储</div>
                  </>
                )}
              </div>
              {/* F4：标签 chips（空标签不渲染） */}
              {ds.tags && ds.tags.length > 0 && (
                <div className="mt-2.5 flex flex-wrap gap-1">
                  {ds.tags.map((t) => (
                    <span
                      key={t}
                      className="ds-fade-in rounded-md bg-[var(--bg-hover)] px-1.5 py-0.5 text-[10px] leading-4 text-[var(--text-2)]"
                    >
                      {t}
                    </span>
                  ))}
                </div>
              )}
              <div className="mt-3 flex gap-2 border-t border-[var(--border)] pt-2.5">
                <button onClick={() => test(ds.id)} disabled={testing === ds.id} className="btn flex-1 justify-center text-[11px]">
                  {testing === ds.id ? '测试中…' : '测试连接'}
                </button>
                <button onClick={() => openEdit(ds)} className="btn text-[11px]">
                  编辑
                </button>
                <button onClick={() => confirmDelete(ds)} className="btn btn-danger text-[11px]">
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
            <input autoFocus className="input sm:col-span-2" placeholder="名称（必填）" value={form.name} onChange={(e) => set('name', e.target.value)} required />
            <Select
              value={form.db_type}
              options={['mysql', 'postgresql', 'sqlite']}
              optionLabels={DB_LABELS}
              onChange={(v) => set('db_type', v)}
              searchable={false}
            />
            <TagInput value={form.tags || []} onChange={(tags) => set('tags', tags)} />
            {form.db_type === 'sqlite' ? (
              <input className="input sm:col-span-2" placeholder="SQLite 文件路径（容器内）" value={form.options?.path || ''} onChange={(e) => set('options', { path: e.target.value })} />
            ) : (
              <>
                <input className="input" placeholder="主机" value={form.host} onChange={(e) => set('host', e.target.value)} />
                <input className="input" placeholder="端口" type="number" value={form.port} onChange={(e) => set('port', Number(e.target.value))} />
                <input className="input" placeholder="数据库名" value={form.database} onChange={(e) => set('database', e.target.value)} />
                <input className="input" placeholder="用户名" value={form.username} onChange={(e) => set('username', e.target.value)} />
                <div className="relative sm:col-span-2">
                  <input
                    className="input pr-9"
                    placeholder={editing ? '密码（留空则保持原密码不变）' : '密码（加密存储）'}
                    type={showPwd ? 'text' : 'password'}
                    value={form.password}
                    onChange={(e) => set('password', e.target.value)}
                  />
                  <button
                    type="button"
                    onClick={() => setShowPwd(!showPwd)}
                    title={showPwd ? '隐藏密码' : '显示密码'}
                    aria-label={showPwd ? '隐藏密码' : '显示密码'}
                    className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-1 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-2)] active:scale-90"
                  >
                    {showPwd ? (
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                        <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24" />
                        <line x1="1" y1="1" x2="23" y2="23" />
                      </svg>
                    ) : (
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                        <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
                        <circle cx="12" cy="12" r="3" />
                      </svg>
                    )}
                  </button>
                </div>
              </>
            )}
            {editing && (
              <div className="text-[11px] text-[var(--text-3)] sm:col-span-2">提示：修改连接信息后，引用该数据源的流程可能受影响，请保存后重新测试连接。</div>
            )}
            <div className="flex justify-end gap-2 sm:col-span-2">
              <button type="button" onClick={closeForm} className="btn">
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
                <div className="mb-2 text-xs text-[var(--text-3)]">正在查询引用该数据源的流程…</div>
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
                      className="code-chip block truncate rounded-md border border-[var(--border)] px-2 py-1 font-mono text-[12px] text-[#fca5a5]"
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
