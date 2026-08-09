import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ApiError, clearToken, flowApi, openApiUrl } from '../api/client'
import EmptyState from '../components/EmptyState'
import ShareDialog from '../components/ShareDialog'
import { CardListSkeleton, LoadError } from '../components/Skeleton'
import { ConfirmDialog, Menu, Modal, Segmented } from '../components/ui'
import { copyText } from '../lib/clipboard'
import { getPageSize } from '../lib/prefs'
import { toast } from '../lib/toast'
import { FLOW_TEMPLATES } from '../lib/templates'
import type { FlowDSL } from '../types'

/** 新建流程模板：空白（带开始节点）/ 查询→过滤→输出骨架 / 常量→输出演示 */
const CREATE_TEMPLATES = [
  { key: 'blank', label: '空白（带开始节点）', hint: '从零开始编排' },
  { key: 'query-filter-output', label: '查询 → 过滤 → 输出', hint: '数据查询骨架' },
  { key: 'constant-output', label: '常量数据演示', hint: '无需数据源，立即试跑' },
] as const
type CreateTemplate = (typeof CREATE_TEMPLATES)[number]['key']

function templateDsl(key: CreateTemplate): FlowDSL {
  if (key === 'query-filter-output') {
    return {
      nodes: [
        { id: 'n1', type: 'start', label: '开始', config: { params: [] } },
        { id: 'n2', type: 'sql_source', label: '数据查询', config: { datasource_id: null, sql: 'SELECT * FROM your_table', params: {} } },
        { id: 'n3', type: 'transform', label: '数据转换', config: { operation: 'filter', rules: [{ expr: '' }] } },
        { id: 'n4', type: 'output', label: '输出', config: { fields: [] } },
      ],
      edges: [
        { id: 'e1', source: 'n1', target: 'n2' },
        { id: 'e2', source: 'n2', target: 'n3' },
        { id: 'e3', source: 'n3', target: 'n4' },
      ],
    }
  }
  if (key === 'constant-output') {
    return {
      nodes: [
        { id: 'n1', type: 'constant', label: '常量数据', config: { fields: ['name', 'amount'], rows: [{ name: '示例', amount: 100 }] } },
        { id: 'n2', type: 'output', label: '输出', config: { fields: [] } },
      ],
      edges: [{ id: 'e1', source: 'n1', target: 'n2' }],
    }
  }
  // 空白：自动带「开始」节点（Coze/Dify 新建 workflow 都自带开始节点）
  return {
    nodes: [{ id: 'n1', type: 'start', label: '开始', config: { params: [] } }],
    edges: [],
  }
}

interface FlowItem {
  id: number
  name: string
  description: string
  current_version: string
  archived: boolean
  updated_at: string | null
}

function formatTime(iso: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  const now = Date.now()
  const diff = now - d.getTime()
  if (diff < 60_000) return '刚刚'
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

type Filter = 'all' | 'published' | 'draft' | 'archived'

export default function FlowsPage() {
  const [flows, setFlows] = useState<FlowItem[]>([])
  const [error, setError] = useState('')
  /** D2：列表加载态 / 加载失败态（与操作类 error 分离，失败可一键重试） */
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [msg, setMsg] = useState('')
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState('')
  const [template, setTemplate] = useState<CreateTemplate>('blank')
  const [busy, setBusy] = useState(false)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<Filter>('all')
  const [renaming, setRenaming] = useState<FlowItem | null>(null)
  const [renameText, setRenameText] = useState('')
  const [deleting, setDeleting] = useState<FlowItem | null>(null)
  const [templateOpen, setTemplateOpen] = useState(false)
  const [tplBusy, setTplBusy] = useState(false)
  const [sharing, setSharing] = useState<FlowItem | null>(null)
  const [importing, setImporting] = useState(false)
  const importRef = useRef<HTMLInputElement>(null)
  const [copiedId, setCopiedId] = useState<number | null>(null)
  const navigate = useNavigate()
  /* S1 设置页偏好：列表每页条数（localStorage，翻页浏览） */
  const pageSize = getPageSize()
  const [page, setPage] = useState(1)

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError('')
    try {
      setFlows(await flowApi.list(filter === 'archived'))
    } catch (err: any) {
      toast.error(err.message)
      setLoadError(err.message)
      setError(err.message)
      if (err instanceof ApiError && err.status === 401) {
        clearToken()
        navigate('/login')
      }
    } finally {
      setLoading(false)
    }
  }, [filter, navigate])

  useEffect(() => {
    load()
  }, [load])

  const createFlow = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim()) return
    setBusy(true)
    try {
      // 按模板创建：空白模板自动带「开始」节点（不再发空 DSL 导致 422）
      const flow = await flowApi.create({ name: name.trim(), dsl: templateDsl(template) })
      setCreating(false)
      setName('')
      setTemplate('blank')
      navigate(`/flows/${flow.id}`)
    } catch (err: any) {
      toast.error(`创建失败：${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  /* ---------- Run 12：从模板库创建流程 ---------- */

  const createWithDsl = async (flowName: string, dsl: FlowDSL, description = '') => {
    setTplBusy(true)
    try {
      const flow = await flowApi.create({ name: flowName, description, dsl })
      setTemplateOpen(false)
      navigate(`/flows/${flow.id}`)
    } catch (err: any) {
      toast.error(`创建失败：${err.message}`)
    } finally {
      setTplBusy(false)
    }
  }

  const createFromTemplate = (key: string) => {
    const tpl = FLOW_TEMPLATES.find((t) => t.key === key)
    if (!tpl) return
    // 深拷贝，避免多个流程共享同一对象引用
    createWithDsl(tpl.name, JSON.parse(JSON.stringify(tpl.dsl)), tpl.description)
  }

  /* ---------- C2：导入流程包（服务端校验+脱敏+重名后缀）/ 导出 / 分享 ---------- */

  const exportFlow = async (f: FlowItem) => {
    try {
      await flowApi.download(f.id, f.name)
    } catch (err: any) {
      toast.error(`导出失败：${err.message}`)
    }
  }

  const onImportFile = async (file: File) => {
    setImporting(true)
    try {
      const r = await flowApi.import(file)
      const warns = r.warnings?.length ? `（${r.warnings.length} 项需注意：${r.warnings[0].message}）` : ''
      toast.success(`导入成功：${r.flow.name}${warns}`)
      load()
    } catch (err: any) {
      toast.error(`导入失败：${err.message}`)
    } finally {
      setImporting(false)
      if (importRef.current) importRef.current.value = ''
    }
  }

  const remove = async (f: FlowItem) => {
    try {
      await flowApi.remove(f.id)
      load()
    } catch (err: any) {
      toast.error(`删除失败：${err.message}`)
    }
  }

  const duplicate = async (f: FlowItem) => {
    try {
      const copy = await flowApi.duplicate(f.id)
      navigate(`/flows/${copy.id}`)
    } catch (err: any) {
      toast.error(`复制失败：${err.message}`)
    }
  }

  const archive = async (f: FlowItem, archived: boolean) => {
    try {
      await flowApi.patch(f.id, { archived })
      load()
    } catch (err: any) {
      toast.error(`操作失败：${err.message}`)
    }
  }

  const doRename = async () => {
    if (!renaming || !renameText.trim()) return
    try {
      await flowApi.patch(renaming.id, { name: renameText.trim() })
      setRenaming(null)
      load()
    } catch (err: any) {
      toast.error(`重命名失败：${err.message}`)
    }
  }

  /** P0-2：复制开放端口调用地址（桌面端运行时 API base / Web 同源），带成功/失败反馈 */
  const copyEndpoint = async (f: FlowItem) => {
    const url = openApiUrl(f.id, f.current_version)
    const ok = await copyText(url)
    if (ok) {
      setCopiedId(f.id)
      setError('')
      setMsg(`已复制 ${f.current_version} 调用地址`)
      setTimeout(() => setMsg(''), 4000)
      setTimeout(() => setCopiedId((c) => (c === f.id ? null : c)), 2000)
    } else {
      // 剪贴板权限拒绝 / 降级也失败：把地址亮出来，用户可以手动复制
      setError(`复制失败：浏览器未授权剪贴板，请手动复制 ${url}`)
    }
  }

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return flows.filter((f) => {
      if (filter === 'published' && !f.current_version) return false
      if (filter === 'draft' && f.current_version) return false
      if (!q) return true
      return f.name.toLowerCase().includes(q) || (f.description || '').toLowerCase().includes(q)
    })
  }, [flows, query, filter])

  /* S1 分页：搜索/筛选变化回第一页；页码越界自动收敛 */
  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize))
  useEffect(() => {
    setPage(1)
  }, [query, filter])
  useEffect(() => {
    if (page > totalPages) setPage(totalPages)
  }, [page, totalPages])
  const paged = filtered.slice((page - 1) * pageSize, page * pageSize)

  const publishedCount = flows.filter((f) => f.current_version).length
  const archivedCount = flows.filter((f) => f.archived).length

  return (
    <div className="mx-auto max-w-6xl p-6">
      <div className="mb-5 flex items-center justify-between">
        <div>
          <h1 className="text-lg font-bold text-[#e4e4e7]">流程</h1>
          <p className="mt-0.5 text-xs text-[#6f6f78]">用节点编排数据流：查询、转换、分支、输出，一键发布为开放 API</p>
        </div>
        <div className="flex items-center gap-2">
          {/* 导入流程包（.flow.json）：跨环境迁移 / 复用他人分享 */}
          <input
            ref={importRef}
            type="file"
            accept=".json,application/json"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0]
              if (f) onImportFile(f)
            }}
          />
          <button onClick={() => importRef.current?.click()} disabled={importing} className="btn" title="导入 .flow.json 流程包（跨环境迁移 / 复用分享）">
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none">
              <path d="M8 2v8M5 7l3 3 3-3M2 13h12" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            {importing ? '导入中…' : '导入'}
          </button>
          <button onClick={() => setTemplateOpen(true)} className="btn" title="从内置模板一键创建流程">
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none">
              <path d="M2 3h12v10H2z M6 3v10 M2 8h4 M10 8h4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            从模板新建
          </button>
          <button onClick={() => setCreating(!creating)} className="btn btn-primary">
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none">
              <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
            </svg>
            新建流程
          </button>
        </div>
      </div>

      {/* 统计 + 筛选 + 搜索 */}
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-1.5">
          <span className="badge">{flows.length} 个流程</span>
          <span className="badge badge-blue">{publishedCount} 已发布</span>
          <span className="badge">{flows.length - publishedCount} 草稿</span>
          {archivedCount > 0 && <span className="badge">{archivedCount} 已归档</span>}
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <Segmented<Filter>
            value={filter}
            onChange={setFilter}
            options={[
              { value: 'all', label: '全部' },
              { value: 'published', label: '已发布' },
              { value: 'draft', label: '草稿' },
              { value: 'archived', label: `归档${archivedCount ? ` ${archivedCount}` : ''}` },
            ]}
          />
          <input
            className="input w-44"
            placeholder="搜索流程…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
      </div>

      {creating && (
        <form onSubmit={createFlow} className="card mb-5 flex flex-wrap items-center gap-2 p-3">
          <input className="input max-w-sm" placeholder="流程名称，如：库存查询" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
          {/* 从模板创建（问题7：一键生成骨架） */}
          <div className="flex items-center gap-1.5">
            <span className="text-[11px] text-[#6f6f78]">模板</span>
            <Segmented<CreateTemplate>
              value={template}
              onChange={setTemplate}
              options={CREATE_TEMPLATES.map((t) => ({ value: t.key, label: t.label }))}
            />
          </div>
          <button type="submit" disabled={busy || !name.trim()} className="btn btn-primary">
            {busy ? '创建中…' : '创建并打开'}
          </button>
          <button type="button" onClick={() => setCreating(false)} className="btn">
            取消
          </button>
          <div className="w-full text-[11px] text-[#6f6f78]">
            {CREATE_TEMPLATES.find((t) => t.key === template)?.hint} — 创建后可继续拖入节点调整
          </div>
        </form>
      )}

      {error && <div className="mb-4 rounded-md border border-[#ef4444]/30 bg-[#ef4444]/10 px-3 py-2 text-xs text-[#fca5a5]">{error}</div>}
      {msg && <div className="mb-4 rounded-md border border-[#22c55e]/30 bg-[#22c55e]/10 px-3 py-2 text-xs text-[#86efac]">{msg}</div>}

      {loading && flows.length === 0 ? (
        <CardListSkeleton count={6} />
      ) : loadError && flows.length === 0 ? (
        <LoadError message={`流程列表加载失败：${loadError}`} onRetry={load} />
      ) : flows.length === 0 ? (
        filter === 'archived' ? (
          <EmptyState title="没有归档的流程" description="把不再使用的流程归档到这里，可随时取消归档" />
        ) : (
          <EmptyState
            title="还没有流程"
            description="从模板一键生成骨架，或从空白开始拖入节点编排；发布后即可开放为 API 端口。"
            action={
              <button onClick={() => setTemplateOpen(true)} className="btn btn-primary">
                从模板新建
              </button>
            }
            secondaryAction={
              <button onClick={() => setCreating(true)} className="btn">
                新建流程
              </button>
            }
          />
        )
      ) : filtered.length === 0 ? (
        <EmptyState title="没有匹配的流程" description="换个关键词，或切换筛选条件试试" />
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {paged.map((f) => (
            <div
              key={f.id}
              onClick={() => navigate(`/flows/${f.id}`)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') navigate(`/flows/${f.id}`)
              }}
              role="link"
              tabIndex={0}
              className={`card card-hover flex cursor-pointer flex-col p-4 transition-colors ${f.archived ? 'opacity-70' : ''}`}
              title="打开流程"
            >
              <div className="flex items-start justify-between gap-2">
                <Link
                  to={`/flows/${f.id}`}
                  onClick={(e) => e.stopPropagation()}
                  className="truncate text-[15px] font-semibold text-[#e4e4e7] hover:text-[#60a5fa]"
                >
                  {f.name}
                </Link>
                <div className="flex shrink-0 items-center gap-1">
                  <span className={`badge ${f.current_version ? 'badge-green' : ''}`}>
                    {f.archived ? '已归档' : f.current_version ? f.current_version : '草稿'}
                  </span>
                  <Menu
                    items={[
                      { key: 'open', label: '打开', onClick: () => navigate(`/flows/${f.id}`) },
                      { key: 'dup', label: '复制为副本', onClick: () => duplicate(f) },
                      { key: 'export', label: '导出 .flow.json', onClick: () => exportFlow(f) },
                      { key: 'share', label: '管理分享链接…', onClick: () => setSharing(f) },
                      {
                        key: 'rename',
                        label: '重命名',
                        onClick: () => {
                          setRenameText(f.name)
                          setRenaming(f)
                        },
                      },
                      ...(f.archived
                        ? [{ key: 'unarchive', label: '取消归档', onClick: () => archive(f, false) }]
                        : [{ key: 'archive', label: '归档', onClick: () => archive(f, true) }]),
                      { key: 'delete', label: '删除…', danger: true, onClick: () => setDeleting(f) },
                    ]}
                  />
                </div>
              </div>
              <p className="mt-1 line-clamp-2 min-h-[2em] text-xs leading-snug text-[#6f6f78]">{f.description || '暂无描述'}</p>
              <div className="mt-3 flex items-center justify-between border-t border-[#333338] pt-2.5 text-[11px] text-[#6f6f78]">
                <span>
                  #{f.id} · 更新于 {formatTime(f.updated_at)}
                </span>
                {f.current_version && !f.archived && (
                  <button
                    onClick={(e) => {
                      e.stopPropagation()
                      copyEndpoint(f)
                    }}
                    className={`rounded border px-1.5 py-0.5 text-[10px] ${
                      copiedId === f.id
                        ? 'border-[#22c55e]/40 bg-[#22c55e]/10 text-[#86efac]'
                        : 'border-[#333338] bg-[#232327] text-[#6f6f78] hover:text-[#e4e4e7]'
                    }`}
                    title="复制开放端口调用地址"
                  >
                    {copiedId === f.id ? '已复制 ✓' : '复制调用地址'}
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* S1 分页：仅当超过每页条数时显示（条数来自设置页偏好） */}
      {filtered.length > pageSize && (
        <div className="mt-4 flex items-center justify-between text-xs text-[#6f6f78]">
          <span>
            共 {filtered.length} 条 · 第 {page} / {totalPages} 页（每页 {pageSize} 条，可在「设置 → 偏好」调整）
          </span>
          <div className="flex items-center gap-2">
            <button className="btn px-2.5 py-1 text-[11px]" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
              上一页
            </button>
            <button
              className="btn px-2.5 py-1 text-[11px]"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => p + 1)}
            >
              下一页
            </button>
          </div>
        </div>
      )}

      {/* 重命名 */}
      {renaming && (
        <Modal
          title="重命名流程"
          width={400}
          onClose={() => setRenaming(null)}
          footer={
            <>
              <button onClick={() => setRenaming(null)} className="rounded-md border border-[#333338] bg-[#232327] px-3 py-1.5 text-[13px] text-[#d4d4d8] hover:bg-[#2b2b30]">
                取消
              </button>
              <button onClick={doRename} disabled={!renameText.trim()} className="rounded-md bg-[#3b82f6] px-3 py-1.5 text-[13px] font-medium text-white hover:bg-[#2563eb] disabled:opacity-50">
                保存
              </button>
            </>
          }
        >
          <input
            className="input"
            value={renameText}
            autoFocus
            onChange={(e) => setRenameText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') doRename()
            }}
            placeholder="新的流程名称"
          />
        </Modal>
      )}

      {/* 删除确认 */}
      {deleting && (
        <ConfirmDialog
          title="删除流程"
          message={`删除流程「${deleting.name}」？其所有版本与绑定的 API Key 将一并删除，且不可恢复。`}
          confirmText="删除"
          danger
          onConfirm={() => remove(deleting)}
          onClose={() => setDeleting(null)}
        />
      )}

      {/* 模板库（Run 12） */}
      {templateOpen && (
        <Modal
          title="从模板新建流程"
          width={640}
          onClose={() => setTemplateOpen(false)}
          footer={
            <button onClick={() => setTemplateOpen(false)} className="rounded-md border border-[#333338] bg-[#232327] px-3 py-1.5 text-[13px] text-[#d4d4d8] hover:bg-[#2b2b30]">
              取消
            </button>
          }
        >
          <div className="grid gap-3 sm:grid-cols-2">
            {FLOW_TEMPLATES.map((tpl) => (
              <button
                key={tpl.key}
                onClick={() => createFromTemplate(tpl.key)}
                disabled={tplBusy}
                className="rounded-lg border border-[#333338] bg-[#232327] p-3 text-left transition-colors hover:border-[#3b82f6]/50 hover:bg-[#2b2b30] disabled:opacity-50"
              >
                <div className="text-[13px] font-semibold text-[#e4e4e7]">{tpl.name}</div>
                <div className="mt-0.5 text-[11px] leading-snug text-[#6f6f78]">{tpl.description}</div>
              </button>
            ))}
          </div>
        </Modal>
      )}

      {/* 生成分享链接（C2：只读、7 天过期、可撤销） */}
      {sharing && (
        <ShareDialog
          flowId={sharing.id}
          flowName={sharing.name}
          onClose={() => setSharing(null)}
          onChanged={(m) => toast.success(m)}
        />
      )}
    </div>
  )
}
