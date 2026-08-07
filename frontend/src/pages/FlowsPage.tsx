import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ApiError, clearToken, flowApi } from '../api/client'

export default function FlowsPage() {
  const [flows, setFlows] = useState<any[]>([])
  const [error, setError] = useState('')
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

  const createFlow = async () => {
    const name = prompt('流程名称：', '新流程')
    if (!name) return
    const dsl = { nodes: [], edges: [] }
    try {
      const flow = await flowApi.create({ name, dsl })
      navigate(`/flows/${flow.id}`)
    } catch (err: any) {
      alert(`创建失败：${err.message}`)
    }
  }

  const remove = async (id: number, name: string) => {
    if (!confirm(`删除流程「${name}」？其所有版本与绑定 Key 将一并删除。`)) return
    try {
      await flowApi.remove(id)
      load()
    } catch (err: any) {
      alert(`删除失败：${err.message}`)
    }
  }

  return (
    <div className="p-6">
      <div className="mb-4 flex items-center justify-between">
        <h1 className="text-xl font-bold text-gray-800">流程列表</h1>
        <button onClick={createFlow} className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700">
          + 新建流程
        </button>
      </div>
      {error && <div className="mb-4 rounded bg-red-50 px-3 py-2 text-sm text-red-600">{error}</div>}
      {flows.length === 0 ? (
        <div className="rounded-xl border border-dashed border-gray-300 p-12 text-center text-gray-400">
          还没有流程。点击右上角「新建流程」，拖拽节点开始编排你的第一个数据流。
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {flows.map((f) => (
            <div key={f.id} className="rounded-xl border border-gray-200 bg-white p-4 shadow-sm hover:shadow-md">
              <Link to={`/flows/${f.id}`} className="text-base font-semibold text-gray-800 hover:text-blue-600">
                {f.name}
              </Link>
              <p className="mt-1 line-clamp-2 text-sm text-gray-400">{f.description || '暂无描述'}</p>
              <div className="mt-3 flex items-center justify-between text-xs text-gray-400">
                <span>
                  {f.current_version ? `已发布 ${f.current_version}` : '未发布'}
                </span>
                <button onClick={() => remove(f.id, f.name)} className="text-red-400 hover:text-red-600">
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
