import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { ReactFlowProvider } from '@xyflow/react'
import FlowCanvas from '../components/FlowCanvas'
import { ConfirmDialog, Modal, Segmented, Select, Toggle } from '../components/ui'
import { ApiError, clearToken, flowApi, runsApi } from '../api/client'
import { applyLayout, needsLayout } from '../lib/layout'
import type { DebugResult, FlowDSL, FlowRun, StartParam } from '../types'

type Msg = { ok: boolean; text: string }
type EditorMode = 'visual' | 'json'

export default function FlowEditorPage() {
  const { id } = useParams<{ id: string }>()
  const flowId = Number(id)
  const navigate = useNavigate()

  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [dsl, setDsl] = useState<FlowDSL | null>(null)
  const [version, setVersion] = useState('')
  const [versions, setVersions] = useState<{ version: string; created_at: string | null }[]>([])
  const [mode, setMode] = useState<EditorMode>('visual')
  const [jsonText, setJsonText] = useState('')
  const [jsonError, setJsonError] = useState('')
  const [msg, setMsg] = useState<Msg | null>(null)
  const [debug, setDebug] = useState<DebugResult | null>(null)
  const [running, setRunning] = useState(false)
  const [publishInfo, setPublishInfo] = useState<{ version: string; url: string } | null>(null)
  const [debugParams, setDebugParams] = useState<Record<string, any>>({})
  const [paramErrors, setParamErrors] = useState<string[]>([])
  const [debugJson, setDebugJson] = useState('{}')
  const [leavePending, setLeavePending] = useState<{ target: string } | null>(null)
  const [layoutEpoch, setLayoutEpoch] = useState(0)
  const [runsOpen, setRunsOpen] = useState(false)
  const [runs, setRuns] = useState<FlowRun[] | null>(null)
  const [runsError, setRunsError] = useState('')

  // 未保存状态追踪：name/description/dsl 任一变化即 dirty
  const savedRef = useRef('')
  const dirtyRef = useRef(false)
  const lastHashRef = useRef(window.location.hash)

  const snapshot = useCallback(() => JSON.stringify({ name, description, dsl }), [name, description, dsl])
  const dirty = dsl !== null && snapshot() !== savedRef.current

  useEffect(() => {
    dirtyRef.current = dirty
  }, [dirty])

  const flash = (ok: boolean, text: string) => {
    setMsg({ ok, text })
    setTimeout(() => setMsg((m) => (m && m.text === text ? null : m)), 4000)
  }

  const load = useCallback(async () => {
    try {
      const flow = await flowApi.get(flowId)
      setName(flow.name)
      setDescription(flow.description)
      setVersion(flow.current_version)
      let d = await flowApi.getDsl(flowId)
      // 自动化生成/JSON 导入的流程可能没有位置或全部叠放 → 自动布局（不重叠、有条理）
      if (needsLayout(d)) {
        d = applyLayout(d)
        setLayoutEpoch((e) => e + 1) // 触发画布按实际节点尺寸自愈
      }
      setDsl(d)
      savedRef.current = JSON.stringify({ name: flow.name, description: flow.description, dsl: d })
      dirtyRef.current = false
      const vs = await flowApi.versions(flowId)
      setVersions(vs ?? [])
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

  /* ---------- 未保存离开提醒（返回按钮 / 浏览器前进后退 / 关闭窗口） ---------- */

  const confirmLeave = () => {
    if (leavePending) {
      dirtyRef.current = false
      savedRef.current = snapshot()
      const target = leavePending.target
      setLeavePending(null)
      if (target === 'back') navigate('/flows')
      else window.location.hash = target
    }
  }

  const backToFlows = () => {
    if (dirtyRef.current) setLeavePending({ target: 'back' })
    else navigate('/flows')
  }

  // 浏览器后退/前进（hash 变化）：有未保存内容时先还原并弹确认，不直接离开
  useEffect(() => {
    const onHashChange = () => {
      const current = window.location.hash
      if (dirtyRef.current && current !== lastHashRef.current) {
        // replaceState 还原 URL（不触发 hashchange），等用户确认后再跳转
        lastHashRef.current = current
        history.replaceState(null, '', current)
        setLeavePending({ target: current })
      } else {
        lastHashRef.current = current
      }
    }
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [])

  // 关闭窗口 / 刷新（桌面 App 退出）
  useEffect(() => {
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      if (dirtyRef.current) {
        e.preventDefault()
        e.returnValue = ''
      }
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [])

  /* ---------- 保存 / 发布 / 试运行 ---------- */

  const save = useCallback(async () => {
    if (!dsl) return
    try {
      await flowApi.update(flowId, { name, description, dsl })
      savedRef.current = snapshot()
      dirtyRef.current = false
      flash(true, '已保存')
    } catch (err: any) {
      flash(false, `保存失败：${err.message}`)
    }
  }, [dsl, flowId, name, description, snapshot])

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
      const vs = await flowApi.versions(flowId)
      setVersions(vs ?? [])
      flash(true, `已发布 ${r.version}（不影响旧版本 URL）`)
    } catch (err: any) {
      flash(false, `发布失败：${err.message}`)
    }
  }

  const openRuns = async () => {
    setRunsOpen(true)
    setRuns(null)
    setRunsError('')
    try {
      const data = await runsApi.list(flowId, 50)
      setRuns(data.items ?? [])
    } catch (err: any) {
      setRunsError(err.message || '加载失败')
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

  /* ---------- JSON 双轨（专业模式） ---------- */

  const switchMode = (m: EditorMode) => {
    if (m === 'json' && dsl) {
      setJsonText(JSON.stringify(dsl, null, 2))
      setJsonError('')
    }
    setMode(m)
  }

  const applyJson = () => {
    try {
      const parsed = JSON.parse(jsonText)
      if (!Array.isArray(parsed.nodes) || !Array.isArray(parsed.edges)) {
        setJsonError('DSL 必须是 { nodes: [...], edges: [...] } 结构')
        return
      }
      setDsl(applyLayout(parsed)) // 自动布局：防止节点叠放
      setLayoutEpoch((e) => e + 1) // 触发画布按实际节点尺寸自愈
      setMode('visual')
      flash(true, 'JSON 已应用并自动整理布局（记得保存）')
    } catch (err: any) {
      setJsonError(`JSON 格式错误：${err.message}`)
    }
  }

  const formatJson = () => {
    try {
      setJsonText(JSON.stringify(JSON.parse(jsonText), null, 2))
      setJsonError('')
    } catch {
      /* 不打断输入 */
    }
  }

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

  const hasDsl = dsl !== null

  return (
    <div className="flex h-full flex-col bg-[#151517]">
      {/* 顶部工具栏 */}
      <div className="flex items-center gap-3 border-b border-[#333338] bg-[#1c1c1f] px-4 py-2">
        <button onClick={backToFlows} className="btn btn-ghost -ml-2" title="返回流程列表">
          <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
            <path d="M10 3L5 8l5 5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          返回
        </button>
        <input
          className="w-64 rounded-md border border-transparent bg-transparent px-2 py-1 text-[15px] font-semibold text-[#e4e4e7] transition-colors hover:border-[#333338] focus:border-[#3b82f6] focus:outline-none"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="流程名称"
          title="点击修改流程名称"
        />
        {/* 版本标签：自然迭代（v1 → v2 …），再次发布即迭代新版本 */}
        {version ? (
          <div className="flex items-center gap-1.5">
            <span className="badge badge-green" title="最新发布版本；再次点击发布将迭代为下一版本，旧版本 URL 不受影响">
              已发布 · {version}
            </span>
            {versions.length > 1 && (
              <div className="w-52">
                <Select
                  value=""
                  options={versions.map((v) => v.version)}
                  optionLabels={Object.fromEntries(
                    versions.map((v) => [v.version, `${v.version} · ${v.created_at ? new Date(v.created_at).toLocaleString() : ''}`]),
                  )}
                  onChange={(v) => {
                    if (v) {
                      navigator.clipboard?.writeText(`${window.location.origin}#/open?flow=${flowId}&version=${v}`)
                      flash(true, `已复制 ${v} 开放端口地址`)
                    }
                  }}
                  placeholder={`版本历史 (${versions.length})`}
                  searchable={false}
                />
              </div>
            )}
          </div>
        ) : (
          <span className="badge" title="尚未发布；发布后生成开放 API 端口">
            草稿
          </span>
        )}
        {hasDsl && (
          <span className="hidden text-[11px] text-[#6f6f78] md:inline">
            {dsl!.nodes.length} 节点 · {dsl!.edges.length} 连线
          </span>
        )}
        <div className="ml-auto flex items-center gap-2">
          {hasDsl && (
            <Segmented<EditorMode>
              value={mode}
              onChange={switchMode}
              options={[
                { value: 'visual', label: '可视化' },
                { value: 'json', label: 'JSON' },
              ]}
            />
          )}
          {dirty && <span className="text-[11px] text-[#fcd34d]" title="有未保存的修改">未保存</span>}
          <button onClick={openRuns} className="btn" title="本流程的开放端口调用与试运行记录">
            调用记录
          </button>
          <button onClick={save} className="btn" title="保存（Ctrl/Cmd+S）">
            保存
          </button>
          <button onClick={publish} className="btn btn-ok" title="发布为新版本（自动迭代版本号）">
            发布
          </button>
          <button onClick={runDebug} disabled={running} className="btn btn-primary">
            {running ? '运行中…' : '试运行'}
          </button>
        </div>
      </div>

      {/* 流程描述：整行加宽（客户可写长备注） */}
      {hasDsl && (
        <div className="border-b border-[#333338] bg-[#18181b] px-4 py-1.5">
          <input
            className="w-full rounded-md border border-transparent bg-transparent px-2 py-1 text-xs text-[#a1a1aa] transition-colors hover:border-[#333338] focus:border-[#3b82f6] focus:text-[#e4e4e7] focus:outline-none"
            value={description}
            placeholder="流程描述 / 备注（可写任意长度，例如：数据口径、上游依赖、注意事项…）"
            onChange={(e) => setDescription(e.target.value)}
          />
        </div>
      )}

      {msg && (
        <div className={`border-b px-4 py-1.5 text-xs ${msg.ok ? 'border-[#22c55e]/30 bg-[#22c55e]/10 text-[#86efac]' : 'border-[#ef4444]/30 bg-[#ef4444]/10 text-[#fca5a5]'}`}>
          {msg.text}
        </div>
      )}

      {/* 试运行参数栏 */}
      {hasDsl && mode === 'visual' && (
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
            mode === 'visual' ? (
              <ReactFlowProvider>
                <FlowCanvas dsl={dsl} onChange={setDsl} onValidationError={(m) => flash(false, m)} layoutEpoch={layoutEpoch} />
              </ReactFlowProvider>
            ) : (
              /* JSON 双轨：专业模式直接编辑 DSL */
              <div className="flex h-full flex-col">
                <div className="flex items-center gap-2 border-b border-[#333338] bg-[#1c1c1f] px-4 py-1.5">
                  <span className="text-[10px] font-medium uppercase tracking-wider text-[#6f6f78]">流程 DSL（JSON）</span>
                  <span className="text-[10px] text-[#6f6f78]">nodes + edges；字段与后端 DSL 校验对齐，保存时后端会二次校验</span>
                  <div className="ml-auto flex items-center gap-1.5">
                    <button onClick={formatJson} className="btn px-2 py-1 text-[11px]">
                      格式化
                    </button>
                    <button onClick={applyJson} className="btn btn-primary px-2 py-1 text-[11px]">
                      应用并回到画布
                    </button>
                  </div>
                </div>
                {jsonError && (
                  <div className="border-b border-[#ef4444]/30 bg-[#ef4444]/10 px-4 py-1 text-xs text-[#fca5a5]">{jsonError}</div>
                )}
                <textarea
                  className="min-h-0 flex-1 resize-none bg-[#151517] p-4 font-mono text-[12px] leading-relaxed text-[#d4d4d8] outline-none"
                  spellCheck={false}
                  value={jsonText}
                  onChange={(e) => {
                    setJsonText(e.target.value)
                    try {
                      JSON.parse(e.target.value)
                      setJsonError('')
                    } catch (err: any) {
                      setJsonError(`JSON 格式错误：${err.message}`)
                    }
                  }}
                />
              </div>
            )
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
            <code className="rounded bg-[#232327] px-2 py-1 font-mono text-[11px] text-[#86efac]">
              POST {publishInfo.url.replace('/api/open', ' /api/open')}
            </code>
            <span className="text-[#6f6f78]">支持 GET · 分页(?page&page_size) · CSV 导出(Accept: text/csv)，详见「文档」</span>
            <button onClick={() => setPublishInfo(null)} className="btn btn-ghost ml-auto px-2 text-[11px]">
              关闭
            </button>
          </div>
        </div>
      )}

      {/* 调用记录弹窗 */}
      {runsOpen && (
        <Modal title="调用记录" width={720} onClose={() => setRunsOpen(false)}>
          <div className="space-y-2">
            <p className="text-xs text-[#6f6f78]">
              最近 50 次：开放端口调用（open）与试运行（debug）都会记录在这里；参数只记名称不记值。
            </p>
            {runsError && <div className="rounded-md border border-[#ef4444]/40 bg-[#ef4444]/10 px-3 py-2 text-xs text-[#fca5a5]">{runsError}</div>}
            {runs === null && !runsError && <div className="py-6 text-center text-xs text-[#6f6f78]">加载中…</div>}
            {runs !== null && runs.length === 0 && (
              <div className="py-6 text-center text-xs text-[#6f6f78]">
                暂无调用记录。发布流程后用 API Key 调用开放端口，或点「试运行」，记录会出现在这里。
              </div>
            )}
            {runs !== null && runs.length > 0 && (
              <div className="overflow-x-auto rounded-md border border-[#333338]">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-[#333338] bg-[#232327] text-[10px] uppercase tracking-wider text-[#6f6f78]">
                      <th className="px-3 py-2 font-medium">时间</th>
                      <th className="px-3 py-2 font-medium">来源</th>
                      <th className="px-3 py-2 font-medium">版本</th>
                      <th className="px-3 py-2 font-medium">状态</th>
                      <th className="px-3 py-2 font-medium">耗时</th>
                      <th className="px-3 py-2 font-medium">行数</th>
                      <th className="px-3 py-2 font-medium">参数</th>
                      <th className="px-3 py-2 font-medium">错误</th>
                    </tr>
                  </thead>
                  <tbody>
                    {runs.map((r) => (
                      <tr key={r.id} className="border-b border-[#26262b] last:border-0">
                        <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] text-[#a1a1aa]">
                          {r.created_at ? new Date(r.created_at).toLocaleString() : '—'}
                        </td>
                        <td className="px-3 py-2">
                          <span className={`badge ${r.source === 'debug' ? '' : r.source === 'schedule' ? 'badge-violet' : 'badge-blue'}`}>
                            {r.source === 'debug' ? '试运行' : r.source === 'schedule' ? '定时任务' : '开放端口'}
                          </span>
                        </td>
                        <td className="px-3 py-2 font-mono text-[11px] text-[#a1a1aa]">{r.version || '—'}</td>
                        <td className="px-3 py-2">
                          {r.status === 'ok' && <span className="text-[#86efac]">成功</span>}
                          {r.status === 'error' && <span className="text-[#fca5a5]">失败</span>}
                          {r.status === 'rate_limited' && <span className="text-[#fcd34d]">限流</span>}
                        </td>
                        <td className="px-3 py-2 font-mono text-[11px] text-[#a1a1aa]">{r.duration_ms}ms</td>
                        <td className="px-3 py-2 font-mono text-[11px] text-[#a1a1aa]">{r.row_count}</td>
                        <td className="max-w-[120px] truncate px-3 py-2 font-mono text-[11px] text-[#a1a1aa]" title={r.params_keys.join(', ')}>
                          {r.params_keys.join(', ') || '—'}
                        </td>
                        <td className="max-w-[180px] truncate px-3 py-2 text-[#fca5a5]" title={r.error}>
                          {r.error || '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </Modal>
      )}

      {/* 未保存离开确认 */}
      {leavePending && (
        <ConfirmDialog
          title="有未保存的修改"
          message="当前流程尚未保存。离开后修改将丢失，确定要离开吗？"
          confirmText="放弃修改并离开"
          danger
          onConfirm={confirmLeave}
          onClose={() => setLeavePending(null)}
        />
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
      <label className={`flex cursor-pointer items-center gap-2 rounded-md border px-2.5 py-1.5 text-xs ${invalid ? '!border-[#ef4444]' : 'border-[#333338] bg-[#232327]'} ${value ? 'text-[#86efac]' : 'text-[#6f6f78]'}`} title={param.description}>
        <Toggle checked={!!value} onChange={onChange} />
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
