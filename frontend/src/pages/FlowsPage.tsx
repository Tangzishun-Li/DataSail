import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ApiError, clearToken, flowApi } from '../api/client'

interface FlowItem {
  id: number
  name: string
  description: string
  current_version: string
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

export default function FlowsPage() {
  const [flows, setFlows] = useState<FlowItem[]>([])
  const [error, setError] = useState('')
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<'all' | 'published' | 'draft'>('all')
  const navigate = useNavigate()

  const load = async () => {
    try {
      setFlows(await flowApi.list())
    } catch (err: any) {
      setError(err.message)
      if (err instanceof ApiError && err.status === 401) {
        clearToken()
        navigate('/login')
      }
    }
  }

  useEffect(() => {
    load()
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const createFlow = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim()) return
    setBusy(true)
    try {
      const flow = await flowApi.create({ name: name.trim(), dsl: { nodes: [], edges: [] } })
      setCreating(false)
      setName('')
      navigate(`/flows/${flow.id}`)
    } catch (err: any) {
      setError(`创建失败：${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  const remove = async (id: number, name: string) => {
    if (!confirm(`删除流程「${name}」？其所有版本与绑定 Key 将一并删除。`)) return
    try {
      await flowApi.remove(id)
      load()
    } catch (err: any) {
      setError(`删除失败：${err.message}`)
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

  return (
    <div className="mx-auto max-w-6xl p-6">
      <div className="mb-5 flex items-center justify-between">
        <div>
          <h1 className="text-lg font-bold text-[#e4e4e7]">流程</h1>
          <p className="mt-0.5 text-xs text-[#6f6f78]">用节点编排数据流：查询、转换、分支、输出，一键发布为开放 API</p>
        </div>
        <button onClick={() => setCreating(!creating)} className="btn btn-primary">
          <svg width="12" height="12" viewBox="0 0 16 16" fill="none">
            <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
          </svg>
          新建流程
        </button>
      </div>

      {/* 统计 + 搜索 */}
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-1.5">
          <span className="badge">{flows.length} 个流程</span>
          <span className="badge badge-blue">{publishedCount} 已发布</span>
          <span className="badge">{flows.length - publishedCount} 草稿</span>
        </div>
        <div className="ml-auto flex items-center gap-2">
          <div className="flex overflow-hidden rounded-md border border-[#333338] bg-[#232327] text-[11px]">
            {(
              [
                ['all', '全部'],
                ['published', '已发布'],
                ['draft', '草稿'],
              ] as const
            ).map(([v, label]) => (
              <button
                key={v}
                onClick={() => setFilter(v)}
                className={`px-2.5 py-1 transition-colors ${filter === v ? 'bg-[#2b2b30] text-[#e4e4e7]' : 'text-[#6f6f78] hover:text-[#a1a1aa]'}`}
              >
                {label}
              </button>
            ))}
          </div>
          <input
            className="input w-44"
            placeholder="搜索流程…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
      </div>

      {creating && (
        <form onSubmit={createFlow} className="card mb-5 flex items-center gap-2 p-3">
          <input className="input max-w-sm" placeholder="流程名称，如：库存查询" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
          <button type="submit" disabled={busy || !name.trim()} className="btn btn-primary">
            {busy ? '创建中…' : '创建并打开'}
          </button>
          <button type="button" onClick={() => setCreating(false)} className="btn">
            取消
          </button>
        </form>
      )}

      {error && <div className="mb-4 rounded-md border border-[#ef4444]/30 bg-[#ef4444]/10 px-3 py-2 text-xs text-[#fca5a5]">{error}</div>}

      {flows.length === 0 ? (
        <div className="card flex flex-col items-center gap-2 border-dashed p-14 text-center">
          <div className="text-sm text-[#a1a1aa]">还没有流程</div>
          <div className="text-xs text-[#6f6f78]">点击右上角「新建流程」，从左侧节点库拖入节点开始编排</div>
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
              className="card card-hover flex cursor-pointer flex-col p-4 transition-colors"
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
                <span className={`badge shrink-0 ${f.current_version ? 'badge-green' : ''}`}>
                  {f.current_version ? `已发布 ${f.current_version}` : '草稿'}
                </span>
              </div>
              <p className="mt-1 line-clamp-2 min-h-[2em] text-xs leading-snug text-[#6f6f78]">{f.description || '暂无描述'}</p>
              <div className="mt-3 flex items-center justify-between border-t border-[#333338] pt-2.5 text-[11px] text-[#6f6f78]">
                <span>#{f.id} · 更新于 {formatTime(f.updated_at)}</span>
                <button
                  onClick={(e) => {
                    e.stopPropagation()
                    remove(f.id, f.name)
                  }}
                  className="text-[#ef4444]/70 hover:text-[#ef4444]"
                >
                  删除
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
