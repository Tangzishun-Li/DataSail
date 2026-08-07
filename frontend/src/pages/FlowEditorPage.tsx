import { useCallback, useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { ReactFlowProvider } from '@xyflow/react'
import FlowCanvas from '../components/FlowCanvas'
import { ApiError, clearToken, flowApi } from '../api/client'
import type { DebugResult, FlowDSL } from '../types'

export default function FlowEditorPage() {
  const { id } = useParams<{ id: string }>()
  const flowId = Number(id)
  const navigate = useNavigate()

  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [dsl, setDsl] = useState<FlowDSL | null>(null)
  const [version, setVersion] = useState('')
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState('')
  const [debug, setDebug] = useState<DebugResult | null>(null)
  const [debugParams, setDebugParams] = useState('{}')

  const load = useCallback(async () => {
    try {
      const flow = await flowApi.get(flowId)
      setName(flow.name)
      setDescription(flow.description)
      setVersion(flow.current_version)
      const d = await flowApi.getDsl(flowId)
      setDsl(d)
    } catch (err: any) {
      setError(err.message)
      if (err instanceof ApiError && err.status === 401) {
        clearToken()
        navigate('/login')
      }
    }
  }, [flowId, navigate])

  useEffect(() => {
    load()
  }, [load])

  const save = async () => {
    if (!dsl) return
    try {
      await flowApi.update(flowId, { name, description, dsl })
      setSaved(true)
      setTimeout(() => setSaved(false), 2000)
    } catch (err: any) {
      alert(`保存失败：${err.message}`)
    }
  }

  const publish = async () => {
    try {
      const r = await flowApi.publish(flowId)
      setVersion(r.version)
      alert(`已发布 ${r.version}\n开放端口：POST /api/open/${flowId}/${r.version}`)
    } catch (err: any) {
      alert(`发布失败：${err.message}`)
    }
  }

  const runDebug = async () => {
    let params: Record<string, any> = {}
    try {
      params = JSON.parse(debugParams || '{}')
    } catch {
      alert('参数 JSON 格式错误')
      return
    }
    try {
      const r = await flowApi.debugRun(flowId, params)
      setDebug(r)
    } catch (err: any) {
      alert(`试运行失败：${err.message}`)
    }
  }

  const hasDsl = dsl !== null

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-3 border-b border-gray-200 bg-white px-4 py-2">
        <button onClick={() => navigate('/flows')} className="text-sm text-gray-400 hover:text-gray-600">
          ← 返回
        </button>
        <input
          className="w-48 rounded border border-transparent px-2 py-1 text-base font-semibold text-gray-800 hover:border-gray-300 focus:border-blue-400 focus:outline-none"
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <input
          className="hidden w-64 rounded border border-gray-200 px-2 py-1 text-sm text-gray-400 sm:block"
          value={description}
          placeholder="流程描述"
          onChange={(e) => setDescription(e.target.value)}
        />
        <span className="rounded bg-gray-100 px-2 py-0.5 text-xs text-gray-500">{version || '未发布'}</span>
        <div className="ml-auto flex items-center gap-2">
          {saved && <span className="text-xs text-green-600">已保存</span>}
          <button onClick={save} className="rounded-lg border border-gray-300 px-3 py-1.5 text-sm hover:bg-gray-50">
            保存
          </button>
          <button onClick={publish} className="rounded-lg bg-green-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-green-700">
            发布
          </button>
          <button onClick={runDebug} className="rounded-lg bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700">
            试运行
          </button>
          <input
            className="w-36 rounded border border-gray-200 px-2 py-1.5 font-mono text-xs"
            value={debugParams}
            onChange={(e) => setDebugParams(e.target.value)}
            placeholder='{"city": "Beijing"}'
            title="试运行参数 JSON"
          />
        </div>
      </div>

      {error && <div className="bg-red-50 px-4 py-2 text-sm text-red-600">{error}</div>}

      <div className="flex min-h-0 flex-1">
        <div className="min-w-0 flex-1">
          {hasDsl ? (
            <ReactFlowProvider>
              <FlowCanvas dsl={dsl} onChange={(d) => setDsl(d)} onValidationError={(m) => alert(m)} />
            </ReactFlowProvider>
          ) : (
            <div className="flex h-full items-center justify-center text-gray-400">加载中…</div>
          )}
        </div>

        {debug && (
          <div className="w-96 shrink-0 overflow-y-auto border-l border-gray-200 bg-gray-50 p-4">
            <div className="mb-2 flex items-center justify-between">
              <span className="text-sm font-semibold text-gray-700">试运行结果</span>
              <button onClick={() => setDebug(null)} className="text-xs text-gray-400 hover:text-gray-600">
                关闭 ✕
              </button>
            </div>
            <div className="mb-3 text-xs text-gray-400">耗时 {debug.duration_ms}ms · 输出 {debug.output?.count ?? 0} 条</div>
            <div className="mb-2 text-xs font-semibold text-gray-500">最终输出</div>
            <pre className="mb-4 max-h-56 overflow-auto rounded bg-white p-2 font-mono text-[11px] text-gray-700">
              {JSON.stringify(debug.output, null, 2)}
            </pre>
            <div className="mb-2 text-xs font-semibold text-gray-500">各节点中间输出</div>
            {Object.entries(debug.node_outputs || {}).map(([nid, df]) => (
              <div key={nid} className="mb-2 rounded bg-white p-2">
                <div className="mb-1 text-xs font-medium text-gray-600">节点 {nid} · {df.records.length} 行</div>
                <pre className="max-h-32 overflow-auto font-mono text-[10px] text-gray-500">
                  {JSON.stringify(df.records.slice(0, 10), null, 1)}
                </pre>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
