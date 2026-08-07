import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { ReactFlowProvider } from '@xyflow/react'
import FlowCanvas from '../components/FlowCanvas'
import { ApiError, clearToken, flowApi } from '../api/client'
import type { DebugResult, FlowDSL, StartParam } from '../types'

type Msg = { ok: boolean; text: string }

export default function FlowEditorPage() {
  const { id } = useParams<{ id: string }>()
  const flowId = Number(id)
  const navigate = useNavigate()

  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [dsl, setDsl] = useState<FlowDSL | null>(null)
  const [version, setVersion] = useState('')
  const [saved, setSaved] = useState(false)
  const [msg, setMsg] = useState<Msg | null>(null)
  const [debug, setDebug] = useState<DebugResult | null>(null)
  const [running, setRunning] = useState(false)
  const [publishInfo, setPublishInfo] = useState<{ version: string; url: string } | null>(null)
  const [debugParams, setDebugParams] = useState<Record<string, any>>({})
  const [paramErrors, setParamErrors] = useState<string[]>([])
  const [debugJson, setDebugJson] = useState('{}')

  const load = useCallback(async () => {
    try {
      const flow = await flowApi.get(flowId)
      setName(flow.name)
      setDescription(flow.description)
      setVersion(flow.current_version)
      const d = await flowApi.getDsl(flowId)
      setDsl(d)
    } catch (err: any) {
      setMsg({ ok: false, text: err.message })
      if (err instanceof ApiError && err.status === 401) {
        clearToken()
        navigate('/login')
      }
    }
  }, [flowId, navigate])

  useEffect(() => {
    load()
  }, [load])

  /* 开始节点声明的参数 → 试运行表单 */
  const startParams = useMemo<StartParam[]>(() => {
    const start = dsl?.nodes.find((n) => n.type === 'start')
    return start?.config?.params ?? []
  }, [dsl])

  useEffect(() => {
    if (!startParams.length) return
    setDebugParams((prev) => {
      const next: Record<string, any> = { ...prev }
      for (const p of startParams) {
        if (next[p.name] === undefined && p.default !== null && p.default !== undefined) {
          next[p.name] = p.default
        }
      }
      return next
    })
  }, [startParams])

  const flash = (ok: boolean, text: string) => {
    setMsg({ ok, text })
    setTimeout(() => setMsg((m) => (m && m.text === text ? null : m)), 4000)
  }

  const save = useCallback(async () => {
    if (!dsl) return
    try {
      await flowApi.update(flowId, { name, description, dsl })
      setSaved(true)
      flash(true, '已保存')
      setTimeout(() => setSaved(false), 2000)
    } catch (err: any) {
      flash(false, `保存失败：${err.message}`)
    }
  }, [dsl, flowId, name, description]) // eslint-disable-line react-hooks/exhaustive-deps

  /* Ctrl/Cmd+S 保存 */
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
        e.preventDefault()
        save()
      }
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [save])

  const publish = async () => {
    try {
      const r = await flowApi.publish(flowId)
      setVersion(r.version)
      setPublishInfo(r)
      flash(true, `已发布 ${r.version}`)
    } catch (err: any) {
      flash(false, `发布失败：${err.message}`)
    }
  }

  const runDebug = async () => {
    let params = debugParams
    if (!startParams.length) {
      try {
        params = JSON.parse(debugJson || '{}')
      } catch {
        flash(false, '试运行参数 JSON 格式错误')
        return
      }
    }
    const errors = startParams.filter((p) => p.required && (params[p.name] === undefined || params[p.name] === null || params[p.name] === ''))
    setParamErrors(errors.map((p) => p.name))
    if (errors.length) {
      flash(false, `缺少必填参数：${errors.map((p) => p.name).join('、')}`)
      return
    }
    setRunning(true)
    try {
      const r = await flowApi.debugRun(flowId, params)
      setDebug(r)
    } catch (err: any) {
      flash(false, `试运行失败：${err.message}`)
    } finally {
      setRunning(false)
    }
  }

  const hasDsl = dsl !== null

  return (
    <div className="flex h-full flex-col bg-[#151517]">
      {/* 顶部工具栏 */}
      <div className="flex items-center gap-3 border-b border-[#333338] bg-[#1c1c1f] px-4 py-2">
        <button onClick={() => navigate('/flows')} className="btn btn-ghost -ml-2" title="返回流程列表">
          <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
            <path d="M10 3L5 8l5 5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          返回
        </button>
        <input
          className="w-52 rounded-md border border-transparent bg-transparent px-2 py-1 text-[15px] font-semibold text-[#e4e4e7] transition-colors hover:border-[#333338] focus:border-[#3b82f6] focus:outline-none"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="流程名称"
        />
        <input
          className="hidden w-64 rounded-md border border-[#333338] bg-transparent px-2 py-1 text-xs text-[#6f6f78] sm:block"
          value={description}
          placeholder="流程描述（可选）"
          onChange={(e) => setDescription(e.target.value)}
        />
        <span className={`badge ${version ? 'badge-blue' : ''}`}>{version ? `已发布 ${version}` : '未发布'}</span>
        {hasDsl && (
          <span className="hidden text-[11px] text-[#6f6f78] md:inline">
            {dsl!.nodes.length} 节点 · {dsl!.edges.length} 连线
          </span>
        )}
        <div className="ml-auto flex items-center gap-2">
          {saved && <span className="text-[11px] text-[#22c55e]">已保存</span>}
          <button onClick={save} className="btn" title="保存（Ctrl/Cmd+S）">
            保存
          </button>
          <button onClick={publish} className="btn btn-ok">
            发布
          </button>
          <button onClick={runDebug} disabled={running} className="btn btn-primary">
            {running ? '运行中…' : '试运行'}
          </button>
        </div>
      </div>

      {msg && (
        <div className={`border-b px-4 py-1.5 text-xs ${msg.ok ? 'border-[#22c55e]/30 bg-[#22c55e]/10 text-[#86efac]' : 'border-[#ef4444]/30 bg-[#ef4444]/10 text-[#fca5a5]'}`}>
          {msg.text}
        </div>
      )}

      {/* 试运行参数栏 */}
      {hasDsl && (
        <div className="flex flex-wrap items-center gap-2 border-b border-[#333338] bg-[#18181b] px-4 py-1.5">
          <span className="text-[10px] font-medium uppercase tracking-wider text-[#6f6f78]">试运行参数</span>
          {startParams.length > 0 ? (
            <>
              {startParams.map((p) => (
                <DebugParamInput
                  key={p.name}
                  param={p}
                  value={debugParams[p.name]}
                  invalid={paramErrors.includes(p.name)}
                  onChange={(v) => setDebugParams({ ...debugParams, [p.name]: v })}
                />
              ))}
              <span className="ml-auto text-[10px] text-[#6f6f78]">参数由「开始」节点声明</span>
            </>
          ) : (
            <>
              <input
                className="input w-72 font-mono text-xs"
                placeholder='{"status": "PAID", "page": 1}'
                value={debugJson}
                onChange={(e) => setDebugJson(e.target.value)}
              />
              <span className="ml-auto text-[10px] text-[#6f6f78]">未声明参数，直接以 JSON 传入</span>
            </>
          )}
        </div>
      )}

      <div className="flex min-h-0 flex-1">
        <div className="min-w-0 flex-1">
          {hasDsl ? (
            <ReactFlowProvider>
              <FlowCanvas dsl={dsl} onChange={setDsl} onValidationError={(m) => flash(false, m)} />
            </ReactFlowProvider>
          ) : (
            <div className="flex h-full items-center justify-center text-sm text-[#6f6f78]">加载中…</div>
          )}
        </div>

        {debug && <DebugPanel debug={debug} onClose={() => setDebug(null)} />}
      </div>

      {/* 发布信息 */}
      {publishInfo && (
        <div className="border-t border-[#333338] bg-[#1c1c1f] px-4 py-2.5">
          <div className="flex items-center gap-3 text-xs">
            <span className="badge badge-green">已发布 {publishInfo.version}</span>
            <span className="text-[#a1a1aa]">开放端口：</span>
            <code className="rounded bg-[#232327] px-2 py-1 font-mono text-[11px] text-[#86efac]">POST /api/open/{flowId}/{publishInfo.version}</code>
            <span className="text-[#6f6f78]">调用需携带 API Key（见「API Key」页）</span>
            <button onClick={() => setPublishInfo(null)} className="btn btn-ghost ml-auto px-2 text-[11px]">
              关闭
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

/* ============ 试运行侧栏 ============ */

function DebugParamInput({
  param,
  value,
  invalid,
  onChange,
}: {
  param: StartParam
  value: any
  invalid?: boolean
  onChange: (v: any) => void
}) {
  const cls = `input !w-40 font-mono text-xs ${invalid ? '!border-[#ef4444]' : ''}`
  if (param.type === 'boolean') {
    return (
      <label className={`flex cursor-pointer items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs ${invalid ? '!border-[#ef4444]' : 'border-[#333338] bg-[#232327]'} ${value ? 'text-[#86efac]' : 'text-[#6f6f78]'}`} title={param.description}>
        <input
          type="checkbox"
          checked={!!value}
          onChange={(e) => onChange(e.target.checked)}
        />
        {param.name}
        {param.required && <span className="text-[#ef4444]">*</span>}
      </label>
    )
  }
  return (
    <div className="flex items-center gap-1" title={param.description}>
      <span className="text-[11px] text-[#a1a1aa]">
        {param.name}
        {param.required && <span className="ml-0.5 text-[#ef4444]">*</span>}
      </span>
      <input
        className={cls}
        type={param.type === 'integer' || param.type === 'float' ? 'number' : 'text'}
        value={value ?? ''}
        placeholder={param.default !== null && param.default !== undefined ? `默认 ${param.default}` : param.type}
        onChange={(e) => onChange(param.type === 'integer' || param.type === 'float' ? (e.target.value === '' ? undefined : Number(e.target.value)) : e.target.value)}
      />
    </div>
  )
}

function DebugPanel({ debug, onClose }: { debug: DebugResult; onClose: () => void }) {
  const output = debug.output?.records ?? []
  const cols = useMemo(() => {
    if (!output.length) return []
    const names = new Set<string>()
    for (const r of output.slice(0, 20)) for (const k of Object.keys(r)) names.add(k)
    return [...names].slice(0, 8)
  }, [output])

  return (
    <div className="flex w-[380px] shrink-0 flex-col border-l border-[#333338] bg-[#1c1c1f]">
      <div className="flex items-center justify-between border-b border-[#333338] px-4 py-2.5">
        <span className="text-[13px] font-semibold text-[#e4e4e7]">试运行结果</span>
        <button onClick={onClose} className="btn btn-ghost px-2 py-1 text-[11px]">
          关闭
        </button>
      </div>
      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        <div className="text-[11px] text-[#6f6f78]">
          耗时 {debug.duration_ms} ms · 输出 {debug.output?.count ?? 0} 条
        </div>

        <div>
          <div className="label mb-1.5">最终输出</div>
          {output.length === 0 ? (
            <div className="rounded-md border border-dashed border-[#333338] p-4 text-center text-xs text-[#6f6f78]">无记录</div>
          ) : (
            <div className="overflow-x-auto rounded-md border border-[#333338]">
              <table className="tbl !text-xs">
                <thead>
                  <tr>
                    {cols.map((c) => (
                      <th key={c} className="font-mono">
                        {c}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {output.slice(0, 20).map((r, i) => (
                    <tr key={i}>
                      {cols.map((c) => (
                        <td key={c} className="max-w-[140px] truncate font-mono text-[11px]">
                          {String(r[c] ?? '')}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div>
          <div className="label mb-1.5">各节点中间输出</div>
          <div className="space-y-2">
            {Object.entries(debug.node_outputs || {}).map(([nid, df]) => (
              <details key={nid} className="group rounded-md border border-[#333338] bg-[#232327]">
                <summary className="cursor-pointer px-3 py-2 text-xs text-[#a1a1aa] hover:text-[#e4e4e7]">
                  <span className="font-mono">{nid}</span>
                  <span className="ml-2 text-[#6f6f78]">
                    {df.records.length} 行 · {df.schema.map((c) => c.name).join(', ')}
                  </span>
                </summary>
                <pre className="max-h-48 overflow-auto border-t border-[#333338] p-2 font-mono text-[10px] leading-relaxed text-[#a1a1aa]">
                  {JSON.stringify(df.records.slice(0, 15), null, 1)}
                </pre>
              </details>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
