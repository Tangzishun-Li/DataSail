import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ApiError, clearToken, flowApi, getApiBase } from '../api/client'
import TemplatePickerModal from '../components/TemplatePickerModal'
import type { TemplatePick } from '../components/TemplatePickerModal'
import { ConfirmDialog, Menu, Modal, Segmented } from '../components/ui'
import { bindTemplateDatasource, getTemplate } from '../lib/templates'
import type { FlowDSL } from '../types'

/** 新建流程模板：空白（带开始节点）/ 查询→过滤→输出骨架 / 常量→输出演示 */
const CREATE_TEMPLATES = [
  { key: 'blank', label: '空白（带开始节点）', hint: '从零开始编排' },
  { key: 'query-filter-output', label: '查询 → 过滤 → 输出', hint: '数据查询骨架' },
  { key: 'constant-output', label: '常量数据演示', hint: '无需数据源，立即试跑' },
] as const
type CreateTemplate = (typeof CREATE_TEMPLATES)[number]['key']

function templateDsl(key: CreateTemplate): FlowDSL {
  // 骨架类模板复用模板库（单一数据源，避免两处维护漂移）
  if (key === 'query-filter-output' || key === 'constant-output') {
    const tpl = getTemplate(key)
    if (tpl) return bindTemplateDatasource(tpl, null)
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
  const [creating, setCreating] = useState(false)
  const [pickerOpen, setPickerOpen] = useState(false)
  const [name, setName] = useState('')
  const [template, setTemplate] = useState<CreateTemplate>('blank')
  const [busy, setBusy] = useState(false)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<Filter>('all')
  const [renaming, setRenaming] = useState<FlowItem | null>(null)
  const [renameText, setRenameText] = useState('')
  const [deleting, setDeleting] = useState<FlowItem | null>(null)
  const navigate = useNavigate()

  const load = useCallback(async () => {
    try {
      setFlows(await flowApi.list(filter === 'archived'))
    } catch (err: any) {
      setError(err.message)
      if (err instanceof ApiError && err.status === 401) {
        clearToken()
        navigate('/login')
      }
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
      setError(`创建失败：${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  /** C3：从场景模板新建（模板 DSL 深拷贝 + 绑定所选数据源） */
  const createFromTemplate = async (pick: TemplatePick) => {
    setBusy(true)
    try {
      const dsl = bindTemplateDatasource(pick.tpl, pick.dsId)
      const flow = await flowApi.create({
        name: pick.name,
        description: pick.tpl.description,
        dsl,
      })
      setPickerOpen(false)
      navigate(`/flows/${flow.id}`)
    } catch (err: any) {
      setError(`从模板创建失败：${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  const remove = async (f: FlowItem) => {
    try {
      await flowApi.remove(f.id)
      load()
    } catch (err: any) {
      setError(`删除失败：${err.message}`)
    }
  }

  const duplicate = async (f: FlowItem) => {
    try {
      const copy = await flowApi.duplicate(f.id)
      setError('')
      navigate(`/flows/${copy.id}`)
    } catch (err: any) {
      setError(`复制失败：${err.message}`)
    }
  }

  const archive = async (f: FlowItem, archived: boolean) => {
    try {
      await flowApi.patch(f.id, { archived })
      load()
    } catch (err: any) {
      setError(`操作失败：${err.message}`)
    }
  }

  const doRename = async () => {
    if (!renaming || !renameText.trim()) return
    try {
      await flowApi.patch(renaming.id, { name: renameText.trim() })
      setRenaming(null)
      load()
    } catch (err: any) {
      setError(`重命名失败：${err.message}`)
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
          <button onClick={() => setPickerOpen(true)} className="btn">
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none">
              <path d="M2 3h12v10H2z M2 6h12" stroke="currentColor" strokeWidth="1.4" />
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

      {flows.length === 0 ? (
        <div className="card flex flex-col items-center gap-2 border-dashed p-14 text-center">
          <div className="text-sm text-[#a1a1aa]">{filter === 'archived' ? '没有归档的流程' : '还没有流程'}</div>
          <div className="text-xs text-[#6f6f78]">
            {filter === 'archived' ? '把不再使用的流程归档到这里，可随时取消归档' : '点击右上角「新建流程」，从左侧节点库拖入节点开始编排'}
          </div>
        </div>
      ) : filtered.length === 0 ? (
        <div className="card flex flex-col items-center gap-2 border-dashed p-14 text-center">
          <div className="text-sm text-[#a1a1aa]">没有匹配的流程</div>
          <div className="text-xs text-[#6f6f78]">换个关键词，或切换筛选条件试试</div>
        </div>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {filtered.map((f) => (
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
                      // 用运行时 API base 拼真实地址（桌面端 tauri.localhost 域名是死链）
                      navigator.clipboard?.writeText(`${getApiBase() || window.location.origin}/api/open/${f.id}/${f.current_version}`)
                    }}
                    className="rounded border border-[#333338] bg-[#232327] px-1.5 py-0.5 text-[10px] text-[#6f6f78] hover:text-[#e4e4e7]"
                    title="复制开放端口调用地址"
                  >
                    复制端口
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* 从模板新建（C3：场景模板库） */}
      <TemplatePickerModal
        open={pickerOpen}
        mode="create"
        busy={busy}
        onClose={() => setPickerOpen(false)}
        onPick={createFromTemplate}
      />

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
    </div>
  )
}
