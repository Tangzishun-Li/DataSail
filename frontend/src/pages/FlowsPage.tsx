import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ApiError, clearToken, flowApi } from '../api/client'

interface FlowItem {
  id: number
  name: string
  description: string
  current_version: string
  updated_at: string | null
}

export default function FlowsPage() {
  const [flows, setFlows] = useState<FlowItem[]>([])
  const [error, setError] = useState('')
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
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
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {flows.map((f) => (
            <div key={f.id} className="card card-hover flex flex-col p-4 transition-colors">
              <div className="flex items-start justify-between gap-2">
                <Link to={`/flows/${f.id}`} className="truncate text-[15px] font-semibold text-[#e4e4e7] hover:text-[#60a5fa]">
                  {f.name}
                </Link>
                <span className={`badge shrink-0 ${f.current_version ? 'badge-blue' : ''}`}>{f.current_version ? `v${f.current_version.slice(1)}` : '草稿'}</span>
              </div>
              <p className="mt-1 line-clamp-2 min-h-[2em] text-xs leading-snug text-[#6f6f78]">{f.description || '暂无描述'}</p>
              <div className="mt-3 flex items-center justify-between border-t border-[#333338] pt-2.5 text-[11px] text-[#6f6f78]">
                <span>#{f.id}</span>
                <button onClick={() => remove(f.id, f.name)} className="text-[#ef4444]/70 hover:text-[#ef4444]">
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
