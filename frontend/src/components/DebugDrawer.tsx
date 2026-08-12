// 开放端口在线调试台：参数表单（openapi.json schema 驱动）→ 真实调用 → 响应/耗时/行数
// 支持 API Key 或当前登录态两种鉴权；调用示例三语言 tab（curl/Python/JavaScript）同源生成一键复制；复用运行历史接口展示调用记录。
import { useCallback, useEffect, useMemo, useState } from 'react'
import { flowApi, getApiBase, getToken, openApiApi, openApiUrl, runsApi } from '../api/client'
import { fmtTime } from '../lib/time'
import { Segmented, Select } from './ui'
import ResultTable from './ResultTable'
import type { FlowRun } from '../types'

interface OpenApiParam {
  name: string
  type: string
  required: boolean
  description?: string
  default?: any
}

interface CallResult {
  status: number
  remaining: string | null
  data: any
  durationMs?: number
  rowCount?: number
  isError: boolean
  rawText: string
}

const STATUS_COLOR: Record<number, string> = {
  200: 'bg-[var(--ok)]/15 text-[var(--text-ok)] border-[var(--ok)]/40',
  400: 'bg-[var(--danger)]/15 text-[var(--text-danger)] border-[var(--danger)]/40',
  401: 'bg-[var(--danger)]/15 text-[var(--text-danger)] border-[var(--danger)]/40',
  403: 'bg-[var(--danger)]/15 text-[var(--text-danger)] border-[var(--danger)]/40',
  404: 'bg-[var(--warn)]/15 text-[var(--text-warn)] border-[var(--warn)]/40',
  429: 'bg-[var(--warn)]/15 text-[var(--text-warn)] border-[var(--warn)]/40',
}

/* 从 openapi.json 提取参数声明（POST body schema 优先，回退 GET query 参数） */
function extractParams(doc: any, path: string): OpenApiParam[] {
  const op = doc?.paths?.[path]
  if (!op) return []
  const schema = op.post?.requestBody?.content?.['application/json']?.schema
  if (schema?.properties) {
    const required = new Set<string>(schema.required ?? [])
    return Object.entries<any>(schema.properties).map(([name, s]) => ({
      name,
      type: s?.type === 'number' ? 'float' : s?.type ?? 'string',
      required: required.has(name),
      description: s?.description,
      default: s?.default,
    }))
  }
  const reserved = new Set(['page', 'page_size', 'format', 'stream'])
  return (op.get?.parameters ?? [])
    .filter((p: any) => p.in === 'query' && !reserved.has(p.name))
    .map((p: any) => ({
      name: p.name,
      type: p.schema?.type === 'number' ? 'float' : p.schema?.type ?? 'string',
      required: !!p.required,
      description: p.description || p.schema?.description,
      default: p.schema?.default,
    }))
}

function parseParamValue(p: OpenApiParam, raw: string): any {
  if (raw === '') return undefined
  switch (p.type) {
    case 'integer': {
      const n = Number(raw)
      return Number.isNaN(n) ? raw : n
    }
    case 'float': {
      const n = Number(raw)
      return Number.isNaN(n) ? raw : n
    }
    case 'boolean':
      return raw === 'true'
    case 'json': {
      try {
        return JSON.parse(raw)
      } catch {
        return raw
      }
    }
    default:
      return raw
  }
}

/** Run45-B：JSON 值 → Python 字面量（true/false/null → True/False/None，字符串/数字沿用 JSON 引号语法，Python 3 同样合法） */
function pyLiteral(v: any): string {
  if (v === null) return 'None'
  if (v === true) return 'True'
  if (v === false) return 'False'
  if (Array.isArray(v)) return `[${v.map(pyLiteral).join(', ')}]`
  if (typeof v === 'object') {
    const parts = Object.entries<any>(v).map(([k, val]) => `${JSON.stringify(k)}: ${pyLiteral(val)}`)
    return `{${parts.join(', ')}}`
  }
  return JSON.stringify(v)
}

export default function DebugDrawer({ flowId: presetFlowId, onClose }: { flowId: number | null; onClose: () => void }) {
  const [flows, setFlows] = useState<any[]>([])
  const [flowId, setFlowId] = useState<number | null>(presetFlowId)
  const [versions, setVersions] = useState<string[]>([])
  const [version, setVersion] = useState('')
  const [method, setMethod] = useState<'POST' | 'GET'>('POST')
  const [apiKey, setApiKey] = useState('')
  const [params, setParams] = useState<Record<string, string>>({})
  const [paramMeta, setParamMeta] = useState<OpenApiParam[]>([])
  const [doc, setDoc] = useState<any>(null)
  const [showDoc, setShowDoc] = useState(false)
  const [result, setResult] = useState<CallResult | null>(null)
  const [history, setHistory] = useState<FlowRun[]>([])
  const [calling, setCalling] = useState(false)
  const [notice, setNotice] = useState('')
  const [copied, setCopied] = useState(false)
  /** Run34-E：复制响应反馈（独立于 curl/文档链接共用的 copied，互不干扰） */
  const [copiedResp, setCopiedResp] = useState(false)
  /** Run45-B：调用示例三语言 tab（默认 curl，行为零变化）；每 tab 独立复制反馈，切换互不干扰 */
  const [lang, setLang] = useState<'curl' | 'python' | 'js'>('curl')
  const [copiedLang, setCopiedLang] = useState<Record<'curl' | 'python' | 'js', boolean>>({ curl: false, python: false, js: false })

  const path = flowId && version ? `/api/open/${flowId}/${version}` : ''

  /* 流程列表 */
  useEffect(() => {
    flowApi
      .list()
      .then((list) => {
        setFlows(list)
        if (!presetFlowId && list.length > 0) setFlowId(list[0].id)
      })
      .catch((e: any) => setNotice(`加载流程失败：${e.message}`))
  }, [presetFlowId])

  /* 版本列表 + 调用历史 */
  useEffect(() => {
    if (!flowId) return
    setNotice('')
    setResult(null)
    flowApi
      .versions(flowId)
      .then((vs: { version: string }[]) => {
        const list = vs.map((v) => v.version)
        setVersions(list)
        setVersion((prev) => (prev && list.includes(prev) ? prev : list[list.length - 1] ?? ''))
      })
      .catch((e: any) => setNotice(`加载版本失败：${e.message}`))
    runsApi
      .list({ flowId, limit: 8, source: 'open' })
      .then((r) => setHistory(r.items ?? []))
      .catch(() => setHistory([]))
  }, [flowId])

  /* openapi.json → 参数表单 */
  useEffect(() => {
    if (!flowId || !version) return
    setShowDoc(false)
    openApiApi
      .doc(flowId, version)
      .then((d) => {
        setDoc(d)
        const list = extractParams(d, `/api/open/${flowId}/${version}`)
        setParamMeta(list)
        const init: Record<string, string> = {}
        for (const p of list) {
          init[p.name] = p.default !== undefined && p.default !== null ? String(p.default) : ''
        }
        setParams(init)
      })
      .catch((e: any) => {
        setParamMeta([])
        setDoc(null)
        setNotice(`获取 OpenAPI 文档失败：${e.message}`)
      })
  }, [flowId, version])

  const parsed = useMemo(() => {
    const out: Record<string, any> = {}
    for (const p of paramMeta) {
      const v = parseParamValue(p, params[p.name] ?? '')
      if (v !== undefined) out[p.name] = v
    }
    return out
  }, [paramMeta, params])

  const authHeader = useCallback((): Record<string, string> => {
    const token = apiKey.trim() || getToken() || ''
    return token ? { Authorization: `Bearer ${token}` } : {}
  }, [apiKey])

  const buildQueryString = useCallback(() => {
    const q = new URLSearchParams()
    for (const [k, v] of Object.entries(parsed)) {
      q.append(k, typeof v === 'object' ? JSON.stringify(v) : String(v))
    }
    return q.toString()
  }, [parsed])

  const call = async () => {
    if (!flowId || !version) return
    setCalling(true)
    setResult(null)
    setNotice('')
    const base = openApiUrl(flowId, version)
    try {
      const res =
        method === 'POST'
          ? await fetch(base, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json', ...authHeader() },
              body: JSON.stringify(parsed),
            })
          : await fetch(`${base}${buildQueryString() ? `?${buildQueryString()}` : ''}`, {
              method: 'GET',
              headers: authHeader(),
            })
      const rawText = await res.text()
      let data: any = null
      try {
        data = rawText ? JSON.parse(rawText) : null
      } catch {
        data = rawText
      }
      const isError = !res.ok
      let durationMs: number | undefined
      let rowCount: number | undefined
      if (data?.meta?.duration_ms != null) durationMs = data.meta.duration_ms
      if (data?.result) {
        const r = data.result
        rowCount = r.count ?? r.records?.length ?? (Array.isArray(r) ? r.length : undefined)
      }
      setResult({
        status: res.status,
        remaining: res.headers.get('X-RateLimit-Remaining'),
        data,
        durationMs,
        rowCount,
        isError,
        rawText,
      })
      // 刷新调用历史
      const runs = await runsApi.list({ flowId, limit: 8, source: 'open' })
      setHistory(runs.items ?? [])
    } catch (e: any) {
      setResult({ status: 0, remaining: null, data: null, isError: true, rawText: String(e?.message ?? e) })
    } finally {
      setCalling(false)
    }
  }

  const buildCurl = useCallback((): string => {
    const auth = apiKey.trim() || getToken() || ''
    const authLine = `-H 'Authorization: Bearer ${auth}'`
    if (method === 'POST') {
      return `curl -X POST '${openApiUrl(flowId!, version)}' \\\n  ${authLine} \\\n  -H 'Content-Type: application/json' \\\n  -d '${JSON.stringify(parsed)}'`
    }
    const qs = buildQueryString()
    return `curl '${openApiUrl(flowId!, version)}${qs ? `?${qs}` : ''}' \\\n  ${authLine}`
  }, [apiKey, method, parsed, buildQueryString, flowId, version])

  /** Run45-B：Python（requests）示例——鉴权头与 curl 同源（同一 API Key/登录态），仅换代码模板 */
  const buildPython = useCallback((): string => {
    const auth = apiKey.trim() || getToken() || ''
    const url = openApiUrl(flowId!, version)
    const keyLine = `        'X-API-Key': '${auth}',`
    if (method === 'POST') {
      return `import requests

resp = requests.post(
    '${url}',
    headers={
        'Content-Type': 'application/json',
${keyLine}
    },
    json=${pyLiteral(parsed)},
    timeout=30,
)
print(resp.status_code, resp.text)`
    }
    return `import requests

resp = requests.get(
    '${url}',
    params=${pyLiteral(parsed)},
    headers={
${keyLine}
    },
    timeout=30,
)
print(resp.status_code, resp.text)`
  }, [apiKey, method, parsed, flowId, version])

  /** Run45-B：JavaScript（fetch）示例——await 读响应 + .then/.catch 错误处理 */
  const buildJs = useCallback((): string => {
    const auth = apiKey.trim() || getToken() || ''
    const url = openApiUrl(flowId!, version)
    const keyLine = `    'X-API-Key': '${auth}',`
    if (method === 'POST') {
      return `fetch('${url}', {
  method: 'POST',
  headers: {
    'Content-Type': 'application/json',
${keyLine}
  },
  body: JSON.stringify(${JSON.stringify(parsed)}),
})
  .then(async (resp) => {
    const data = await resp.json()
    console.log(resp.status, data)
  })
  .catch((err) => console.error('调用失败：', err))`
    }
    const qs = buildQueryString()
    return `fetch('${url}${qs ? `?${qs}` : ''}', {
  method: 'GET',
  headers: {
${keyLine}
  },
})
  .then(async (resp) => {
    const data = await resp.json()
    console.log(resp.status, data)
  })
  .catch((err) => console.error('调用失败：', err))`
  }, [apiKey, method, parsed, buildQueryString, flowId, version])

  const exampleCode = useMemo(() => {
    if (lang === 'python') return buildPython()
    if (lang === 'js') return buildJs()
    return buildCurl()
  }, [lang, buildPython, buildJs, buildCurl])

  const copyExample = async () => {
    try {
      await navigator.clipboard.writeText(exampleCode)
      setCopiedLang((s) => ({ ...s, [lang]: true }))
      setTimeout(() => setCopiedLang((s) => ({ ...s, [lang]: false })), 1500)
    } catch {
      setNotice('复制失败：浏览器未授予剪贴板权限')
    }
  }

  /** Run34-E：复制原始响应文本（JSON，错误/成功通用） */
  const copyResponse = async () => {
    if (!result) return
    try {
      await navigator.clipboard.writeText(result.rawText)
      setCopiedResp(true)
      setTimeout(() => setCopiedResp(false), 1500)
    } catch {
      setNotice('复制失败：浏览器未授予剪贴板权限')
    }
  }

  const docUrl = flowId && version ? `${window.location.origin}${getApiBase()}/api/open/${flowId}/${version}/openapi.json` : ''
  const copyDocUrl = async () => {
    try {
      await navigator.clipboard.writeText(docUrl)
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch {
      /* ignore */
    }
  }

  const statusCls = result ? STATUS_COLOR[result.status] ?? (result.isError ? 'bg-[var(--danger)]/15 text-[var(--text-danger)] border-[var(--danger)]/40' : 'bg-[var(--ok)]/15 text-[var(--text-ok)] border-[var(--ok)]/40') : ''

  return (
    <div className="fixed inset-0 z-[100] bg-black/65 backdrop-blur-sm" onMouseDown={onClose}>
      <div
        className="ds-modal-in absolute inset-y-0 right-0 flex w-full max-w-[880px] flex-col border-l border-[var(--border-strong)] bg-[var(--bg1)] shadow-[-24px_0_64px_rgba(0,0,0,.6)]"
        onMouseDown={(e) => e.stopPropagation()}
      >
        {/* 头部 */}
        <div className="flex items-center justify-between border-b border-[var(--border)] px-5 py-3.5">
          <div>
            <div className="text-[15px] font-semibold text-[var(--text)]">在线调试台</div>
            <div className="mt-0.5 text-[11px] text-[var(--text-3)]">
              参数表单由 openapi.json 驱动 · 真实调用开放端口 · 替代 curl
            </div>
          </div>
          <button onClick={onClose} className="rounded-md p-1.5 text-[var(--text-3)] transition-colors hover:bg-[var(--bg3)] hover:text-[var(--text)]" title="关闭">
            <svg width="13" height="13" viewBox="0 0 12 12" fill="none">
              <path d="M2 2L10 10M10 2L2 10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
          {notice && (
            <div className="rounded-lg border border-[var(--warn)]/40 bg-[var(--warn)]/10 px-3 py-2 text-[12px] text-[var(--text-warn)]">
              {notice}
            </div>
          )}

          {/* 目标选择 */}
          <div className="card grid gap-3 p-4 sm:grid-cols-[1fr_1fr_auto]">
            <div>
              <div className="mb-1.5 text-[11px] font-medium text-[var(--text-3)]">流程</div>
              <Select
                value={flowId ?? ''}
                options={flows.map((f) => f.id)}
                optionLabels={Object.fromEntries(flows.map((f) => [String(f.id), `#${f.id} ${f.name}`]))}
                placeholder="选择流程…"
                onChange={(v) => {
                  setFlowId(Number(v))
                  setVersion('')
                }}
              />
            </div>
            <div>
              <div className="mb-1.5 text-[11px] font-medium text-[var(--text-3)]">已发布版本</div>
              <Select
                value={version}
                options={versions}
                placeholder={versions.length === 0 ? '尚未发布' : '选择版本…'}
                disabled={versions.length === 0}
                onChange={setVersion}
              />
            </div>
            <div className="flex items-end">
              <Segmented
                value={method}
                testIdPrefix="debug-method"
                options={[
                  { value: 'POST', label: 'POST' },
                  { value: 'GET', label: 'GET' },
                ]}
                onChange={setMethod}
              />
            </div>
          </div>

          {/* 鉴权 */}
          <div className="card p-4">
            <div className="mb-1.5 text-[11px] font-medium text-[var(--text-3)]">
              鉴权方式
              <span className="ml-2 font-normal text-[var(--text-3)]">留空则使用当前登录态（Token）调用</span>
            </div>
            <input
              className="input font-mono"
              placeholder="粘贴 API Key（ds_live_…）— 留空用登录态"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
            />
          </div>

          {/* 参数表单 */}
          <div className="card p-4">
            <div className="mb-3 flex items-center justify-between">
              <div className="text-[13px] font-medium text-[var(--text)]">
                请求参数
                <span className="ml-2 text-[11px] font-normal text-[var(--text-3)]">来自 start 节点声明（openapi.json schema）</span>
              </div>
              {paramMeta.length > 0 && (
                <button className="text-[11px] text-[var(--text-3)] transition-colors hover:text-[var(--text)]" onClick={() => setParams(Object.fromEntries(paramMeta.map((p) => [p.name, p.default !== undefined && p.default !== null ? String(p.default) : ''])))}>
                  重置默认值
                </button>
              )}
            </div>
            {flowId === null && <div className="py-6 text-center text-[12px] text-[var(--text-3)]">请先选择流程</div>}
            {flowId !== null && versions.length === 0 && (
              <div className="py-6 text-center text-[12px] text-[var(--text-3)]">
                该流程尚未发布（无版本），请先到「流程」页发布后再调试。
              </div>
            )}
            {flowId !== null && versions.length > 0 && paramMeta.length === 0 && !notice && (
              <div className="rounded-lg border border-dashed border-[var(--border)] py-6 text-center text-[12px] text-[var(--text-3)]">
                本流程未声明开始节点参数，直接调用即可。
              </div>
            )}
            {paramMeta.length > 0 && (
              <div className="grid gap-3 sm:grid-cols-2">
                {paramMeta.map((p) => (
                  <div key={p.name}>
                    <div className="mb-1 text-[12px] text-[var(--text)]">
                      <span className="font-mono text-[var(--text-info)]">{p.name}</span>
                      {p.required && <span className="ml-1 text-[var(--text-danger)]">*必填</span>}
                      <span className="ml-1.5 text-[10px] text-[var(--text-3)]">{p.type}</span>
                      {p.description && <span className="ml-1.5 text-[10px] text-[var(--text-3)]">· {p.description}</span>}
                    </div>
                    {p.type === 'boolean' ? (
                      <Select
                        value={params[p.name] ?? ''}
                        options={['', 'true', 'false']}
                        optionLabels={{ '': '— 不传 —', true: 'true', false: 'false' }}
                        onChange={(v) => setParams((s) => ({ ...s, [p.name]: String(v) }))}
                      />
                    ) : p.type === 'json' ? (
                      <textarea
                        className="input h-[64px] resize-y font-mono text-[12px]"
                        placeholder='JSON，如 {"a": 1}'
                        value={params[p.name] ?? ''}
                        onChange={(e) => setParams((s) => ({ ...s, [p.name]: e.target.value }))}
                      />
                    ) : (
                      <input
                        className="input font-mono text-[12px]"
                        type={p.type === 'integer' || p.type === 'float' ? 'number' : 'text'}
                        placeholder={p.description || p.name}
                        value={params[p.name] ?? ''}
                        onChange={(e) => setParams((s) => ({ ...s, [p.name]: e.target.value }))}
                      />
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 操作按钮 */}
          <div className="flex flex-wrap items-center gap-2">
            <button onClick={call} disabled={calling || !flowId || !version} className="btn btn-primary px-5">
              {calling ? '调用中…' : '▶ 调用'}
            </button>
            <button
              onClick={() => setShowDoc((v) => !v)}
              disabled={!doc}
              className="btn btn-ghost px-4"
              title={docUrl}
            >
              {showDoc ? '收起 OpenAPI 文档' : '查看 OpenAPI 文档'}
            </button>
            {doc && (
              <button onClick={copyDocUrl} className="text-[11px] text-[var(--text-3)] transition-colors hover:text-[var(--text-info)]">
                {copied ? '✓ 已复制链接' : '复制文档链接'}
              </button>
            )}
            {result?.remaining != null && (
              <span className="ml-auto font-mono text-[11px] text-[var(--text-3)]">剩余额度：{result.remaining}/min</span>
            )}
          </div>
          <div className="text-[11px] leading-relaxed text-[var(--text-3)]">
            大结果集用 <code className="font-mono text-[var(--text-2)]">stream=1</code>（响应流式输出，超 1 万行截断并在 meta 提示），配合 CSV 导出全量
          </div>

          {/* 调用示例：三语言 tab（Run45-B）——同源生成，仅换代码模板 */}
          <div className="card overflow-hidden">
            <div className="flex flex-wrap items-center gap-3 border-b border-[var(--border)] px-4 py-2.5">
              <Segmented
                value={lang}
                testIdPrefix="lang-tab"
                options={[
                  { value: 'curl', label: 'curl' },
                  { value: 'python', label: 'Python' },
                  { value: 'js', label: 'JavaScript' },
                ]}
                onChange={setLang}
              />
              <span className="text-[11px] text-[var(--text-3)]">同一鉴权与参数，复制即用</span>
              <button
                data-testid={`debug-copy-example-${lang}`}
                onClick={copyExample}
                disabled={!flowId || !version}
                className="ml-auto rounded px-2 py-1 text-[11px] text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)] disabled:opacity-50"
                title="复制当前语言调用示例"
              >
                {copiedLang[lang] ? '✓ 已复制' : '复制'}
              </button>
            </div>
            {flowId && version ? (
              <pre data-testid="debug-example-code" className="max-h-[300px] overflow-auto bg-[var(--bg0)] p-4 font-mono text-[12px] leading-relaxed text-[var(--text)]">
                {exampleCode}
              </pre>
            ) : (
              <div className="bg-[var(--bg0)] px-4 py-6 text-center text-[12px] text-[var(--text-3)]">
                选择流程与已发布版本后生成调用示例
              </div>
            )}
          </div>

          {/* 响应区 */}
          {result && (
            <div className="card overflow-hidden">
              <div className="flex flex-wrap items-center gap-3 border-b border-[var(--border)] px-4 py-2.5">
                <span className={`rounded-full border px-2.5 py-0.5 font-mono text-[12px] font-semibold ${statusCls}`}>
                  {result.status === 0 ? '网络错误' : `HTTP ${result.status}`}
                </span>
                {result.durationMs != null && (
                  <span className="text-[12px] text-[var(--text-2)]">
                    耗时 <span className="font-mono text-[var(--text)]">{result.durationMs} ms</span>
                  </span>
                )}
                {result.rowCount != null && (
                  <span className="text-[12px] text-[var(--text-2)]">
                    行数 <span className="font-mono text-[var(--text)]">{result.rowCount}</span>
                  </span>
                )}
                {result.data?.meta?.truncated && (
                  <span className="rounded-full border border-[var(--warn)]/40 bg-[var(--warn)]/10 px-2.5 py-0.5 text-[11px] font-medium text-[var(--text-warn)]">
                    已截断：仅返回前 {result.data.meta.truncated_at} 行（共 {result.data.meta.total} 行）
                  </span>
                )}
                <span className="ml-auto flex items-center gap-3">
                  <button
                    data-testid="debug-copy-response"
                    onClick={copyResponse}
                    className="rounded px-1.5 py-0.5 text-[10px] text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                    title="复制原始响应文本（JSON）"
                  >
                    {copiedResp ? '已复制 ✓' : '复制响应'}
                  </button>
                  <span className="text-[11px] text-[var(--text-3)]">
                    {method} {path}
                  </span>
                </span>
              </div>
              <pre className="max-h-[320px] overflow-auto bg-[var(--bg0)] p-4 font-mono text-[12px] leading-relaxed text-[var(--text)]">
                {result.isError
                  ? typeof result.data === 'string'
                    ? result.rawText
                    : JSON.stringify(result.data, null, 2)
                  : JSON.stringify(result.data, null, 2)}
              </pre>
            </div>
          )}

          {/* OpenAPI 文档 */}
          {showDoc && doc && (
            <div className="card overflow-hidden">
              <div className="border-b border-[var(--border)] px-4 py-2.5 text-[12px] font-medium text-[var(--text)]">
                openapi.json
                <span className="ml-2 font-mono text-[10px] text-[var(--text-3)]">{docUrl}</span>
              </div>
              <pre className="max-h-[280px] overflow-auto bg-[var(--bg0)] p-4 font-mono text-[11px] leading-relaxed text-[var(--text-2)]">
                {JSON.stringify(doc, null, 2)}
              </pre>
            </div>
          )}

          {/* 调用历史 */}
          <div className="card overflow-hidden">
            <div className="flex items-center justify-between border-b border-[var(--border)] px-4 py-2.5">
              <div className="text-[13px] font-medium text-[var(--text)]">调用历史</div>
              <span className="text-[11px] text-[var(--text-3)]">来自运行记录接口（source=open）</span>
            </div>
            {history.length === 0 ? (
              <div className="py-6 text-center text-[12px] text-[var(--text-3)]">该流程还没有开放端口调用记录</div>
            ) : (
              <ResultTable
                columns={[
                  {
                    key: 'created_at',
                    label: '时间',
                    width: 150,
                    render: (r) => (
                      <span className="whitespace-nowrap text-[12px] text-[var(--text-2)]">
                        {fmtTime(r.created_at as string | null)}
                      </span>
                    ),
                  },
                  {
                    key: 'status',
                    label: '状态',
                    width: 90,
                    render: (r) => {
                      const s = r.status
                      const cls =
                        s === 'ok'
                          ? 'border-[var(--ok)]/40 bg-[var(--ok)]/10 text-[var(--text-ok)]'
                          : s === 'rate_limited'
                            ? 'border-[var(--warn)]/40 bg-[var(--warn)]/10 text-[var(--text-warn)]'
                            : 'border-[var(--danger)]/40 bg-[var(--danger)]/10 text-[var(--text-danger)]'
                      const label = s === 'ok' ? '成功' : s === 'rate_limited' ? '限流' : '失败'
                      return <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${cls}`}>{label}</span>
                    },
                  },
                  {
                    key: 'version',
                    label: '版本',
                    width: 90,
                    mono: true,
                    render: (_r, v) => <span className="text-[12px] text-[var(--text)]">{String(v ?? '')}</span>,
                  },
                  {
                    key: 'duration_ms',
                    label: '耗时',
                    width: 100,
                    mono: true,
                    render: (_r, v) => <span className="text-[12px] text-[var(--text)]">{String(v ?? '')} ms</span>,
                  },
                  {
                    key: 'row_count',
                    label: '行数',
                    width: 80,
                    mono: true,
                    render: (_r, v) => <span className="text-[12px] text-[var(--text)]">{String(v ?? '')}</span>,
                  },
                  {
                    key: 'params_keys',
                    label: '参数',
                    width: 220,
                    render: (r) => {
                      const joined = (Array.isArray(r.params_keys) ? (r.params_keys as string[]) : []).join(', ') || '—'
                      return (
                        <span className="block max-w-[220px] truncate font-mono text-[11px] text-[var(--text-3)]" title={joined}>
                          {joined}
                        </span>
                      )
                    },
                  },
                ]}
                rows={history as unknown as Record<string, unknown>[]}
                rowKey={(r) => String(r.id ?? '')}
                resizable
                columnToggle
                storageKey="debug-history"
                maxHeight={360}
              />
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
