// P7-1: 表单 OpenAPI 文档页
// 路由：/forms/:id/openapi → FormOpenApiPage
// 功能：读取 openapi.json + 端点浏览 + schema 查看 + 下载 + curl 示例
// 自建轻量 JSON 展示（不引第三方 swagger-ui 依赖，符合轨道"技术栈锁定"约束）
import { useEffect, useMemo, useState } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { formsApi, getApiBase, getToken } from '../api/client'
import { toast } from '../lib/toast'

const METHOD_COLOR: Record<string, string> = {
  get: 'bg-green-100 text-green-800 dark:bg-green-900/30 dark:text-green-300',
  post: 'bg-blue-100 text-blue-800 dark:bg-blue-900/30 dark:text-blue-300',
  put: 'bg-amber-100 text-amber-800 dark:bg-amber-900/30 dark:text-amber-300',
  delete: 'bg-red-100 text-red-800 dark:bg-red-900/30 dark:text-red-300',
}

interface OpenApiDoc {
  openapi: string
  info: { title: string; version: string; description?: string }
  paths: Record<string, Record<string, any>>
  components?: { schemas?: Record<string, any> }
}

const IconArrowLeft = () => (
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <line x1="19" y1="12" x2="5" y2="12" />
    <polyline points="12 19 5 12 12 5" />
  </svg>
)

const IconDownload = () => (
  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
    <polyline points="7 10 12 15 17 10" />
    <line x1="12" y1="15" x2="12" y2="3" />
  </svg>
)

const IconCopy = () => (
  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <rect x="9" y="9" width="13" height="13" rx="2" />
    <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
  </svg>
)

/** 端点分组标签：按 path 前缀归类 */
function endpointGroup(path: string): { tag: string; desc: string } {
  if (path.startsWith('/form/')) return { tag: '公开填写', desc: '无需登录，token 为发布时生成的分享令牌' }
  if (path.startsWith('/api/open/')) return { tag: '开放数据', desc: 'Bearer 表单 API Key（开放 API 页创建）' }
  return { tag: '管理端', desc: 'Bearer 登录态 JWT' }
}

/** schema 片段 → 单行类型描述 */
function schemaType(s: any): string {
  if (!s) return 'any'
  if (s.type === 'array') return `${schemaType(s.items)}[]`
  if (s.enum) return s.enum.map((v: any) => JSON.stringify(v)).join(' | ')
  if (s.type === 'object' && s.properties) {
    const req = new Set<string>(s.required ?? [])
    return `{ ${Object.entries(s.properties).map(([k, v]) => `${k}${req.has(k) ? '' : '?'}: ${schemaType(v)}`).join(', ')} }`
  }
  return s.format ? `${s.type}<${s.format}>` : (s.type ?? 'any')
}

export default function FormOpenApiPage() {
  const { id: formIdStr } = useParams<{ id: string }>()
  const formId = Number(formIdStr)
  const navigate = useNavigate()
  const [formTitle, setFormTitle] = useState('')
  const [doc, setDoc] = useState<OpenApiDoc | null>(null)
  const [loading, setLoading] = useState(true)
  const [expanded, setExpanded] = useState<string | null>(null)
  const [copiedPath, setCopiedPath] = useState('')

  const apiBase = getApiBase()
  const docUrl = `${apiBase}/api/forms/${formId}/openapi.json`

  useEffect(() => {
    let cancelled = false
    const load = async () => {
      setLoading(true)
      try {
        const [form, schema] = await Promise.all([
          formsApi.get(formId),
          fetch(docUrl, {
            headers: { Authorization: `Bearer ${getToken()}` },
          }).then((r) => {
            if (!r.ok) throw new Error(r.status === 404 ? '该表单未启用 OpenAPI 文档' : `加载失败 (${r.status})`)
            return r.json()
          }),
        ])
        if (cancelled) return
        setFormTitle(form.title)
        setDoc(schema)
      } catch (err: any) {
        if (!cancelled) toast.error(err?.message || '加载失败')
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    if (formId) load()
    return () => { cancelled = true }
  }, [formId, docUrl])

  const endpoints = useMemo(() => {
    if (!doc) return []
    const list: { path: string; method: string; op: any }[] = []
    for (const [path, methods] of Object.entries(doc.paths)) {
      for (const [method, op] of Object.entries(methods)) {
        if (['get', 'post', 'put', 'delete', 'patch'].includes(method)) {
          list.push({ path, method, op })
        }
      }
    }
    return list
  }, [doc])

  const downloadSchema = () => {
    if (!doc) return
    const blob = new Blob([JSON.stringify(doc, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `form_${formId}_openapi.json`
    a.click()
    URL.revokeObjectURL(url)
    toast.success('schema 已下载')
  }

  const copyText = async (text: string, key: string) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopiedPath(key)
      toast.success('已复制')
      setTimeout(() => setCopiedPath(''), 1200)
    } catch {
      toast.error('复制失败')
    }
  }

  const curlExample = (path: string, method: string) => {
    const needsAuth = path.startsWith('/api/forms/') || path.startsWith('/api/open/')
    const authHeader = path.startsWith('/api/open/')
      ? '-H "Authorization: Bearer <表单APIKey>"'
      : needsAuth
        ? `-H "Authorization: Bearer <登录JWT>"`
        : ''
    const bodyOp = method === 'post' || method === 'put'
    const bodyPart = bodyOp ? " \\\n  -H 'Content-Type: application/json' \\\n  -d '{\"answers\": {...}}'" : ''
    return `curl -X ${method.toUpperCase()} ${authHeader ? authHeader + ' \\\n  ' : ''}"${apiBase || window.location.origin}${path}"${bodyPart}`
  }

  return (
    <div className="mx-auto max-w-4xl p-6">
      {/* 返回按钮 + 标题 */}
      <div className="mb-6">
        <button
          onClick={() => navigate(`/forms/${formId}/edit`)}
          className="btn btn-ghost mb-2 text-[12px] text-[var(--text-3)] hover:text-[var(--text)]"
        >
          <IconArrowLeft /> 返回编辑器
        </button>
        <div className="flex items-center justify-between">
          <h1 className="text-[20px] font-bold tracking-tight text-[var(--text)]">
            OpenAPI 文档 — {formTitle}
          </h1>
          {doc && (
            <button onClick={downloadSchema} className="btn btn-sm">
              <IconDownload /> 下载 schema
            </button>
          )}
        </div>
        <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-[var(--text-3)]">
          表单专属 OpenAPI 3.0 schema，覆盖公开填写 / 管理端 / 开放数据三类端点。
          可导入 Postman / Apifox 自动生成调用代码，fields 约束与服务端校验一致。
        </p>
        {doc && (
          <button
            onClick={() => copyText(`${window.location.origin}${docUrl}`, '__docurl__')}
            className="mt-2 inline-flex items-center gap-1.5 rounded bg-[var(--bg2)] px-2 py-1 font-mono text-[11px] text-[var(--text-2)] hover:text-[var(--text)]"
            title="点击复制文档地址"
          >
            {copiedPath === '__docurl__' ? '✓ 已复制' : docUrl}
          </button>
        )}
      </div>

      {loading ? (
        <div className="py-8 text-center text-[13px] text-[var(--text-3)]">加载中...</div>
      ) : !doc ? (
        <div className="py-12 text-center text-[13px] text-[var(--text-3)]">
          文档不可用（可能已在表单设置中关闭 OpenAPI）
        </div>
      ) : (
        <>
          {/* 端点列表 */}
          <h2 className="mb-2 text-[13px] font-semibold text-[var(--text)]">
            端点（{endpoints.length}）
          </h2>
          <div className="mb-6 overflow-hidden rounded-lg border border-[var(--border)]">
            {endpoints.map(({ path, method, op }) => {
              const group = endpointGroup(path)
              const key = `${method}:${path}`
              const open = expanded === key
              return (
                <div key={key} className="border-b border-[var(--border)] last:border-0">
                  <button
                    onClick={() => setExpanded(open ? null : key)}
                    className="flex w-full items-center gap-2 px-4 py-2.5 text-left hover:bg-[var(--bg2)]/50"
                  >
                    <span className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-bold uppercase ${METHOD_COLOR[method] ?? ''}`}>
                      {method}
                    </span>
                    <span className="flex-1 truncate font-mono text-[12px] text-[var(--text)]">{path}</span>
                    <span className="hidden rounded-full bg-[var(--bg2)] px-2 py-0.5 text-[10px] text-[var(--text-3)] sm:inline">
                      {group.tag}
                    </span>
                    <span className="max-w-[280px] truncate text-[11px] text-[var(--text-3)]">
                      {op.summary}
                    </span>
                  </button>
                  {open && (
                    <div className="border-t border-[var(--border)] bg-[var(--bg2)]/30 px-4 py-3">
                      <p className="mb-2 whitespace-pre-wrap text-[12px] leading-relaxed text-[var(--text-2)]">
                        {op.description || op.summary}
                      </p>
                      <p className="mb-2 text-[11px] text-[var(--text-3)]">鉴权：{group.desc}</p>
                      {/* 请求体 schema */}
                      {(op.requestBody || method === 'post' && path === '/form/{token}/responses') && (
                        <div className="mb-2">
                          <div className="mb-1 text-[11px] font-semibold text-[var(--text-3)]">请求体</div>
                          <SchemaTree schema={op.requestBody?.content?.['application/json']?.schema} components={doc.components?.schemas} />
                        </div>
                      )}
                      {/* curl 示例 */}
                      <div className="flex items-center gap-2">
                        <pre className="flex-1 overflow-x-auto rounded bg-[var(--bg)] p-2.5 font-mono text-[11px] text-[var(--text-2)]">
                          {curlExample(path, method)}
                        </pre>
                        <button
                          onClick={() => copyText(curlExample(path, method), key)}
                          className="btn btn-sm shrink-0"
                          title="复制 curl"
                        >
                          {copiedPath === key ? '✓' : <IconCopy />}
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              )
            })}
          </div>

          {/* Schema 组件 */}
          {doc.components?.schemas && (
            <>
              <h2 className="mb-2 text-[13px] font-semibold text-[var(--text)]">Schema 定义</h2>
              <div className="overflow-hidden rounded-lg border border-[var(--border)]">
                {Object.entries(doc.components.schemas).map(([name, schema]) => (
                  <details key={name} className="border-b border-[var(--border)] last:border-0">
                    <summary className="cursor-pointer px-4 py-2.5 text-[12px] font-mono text-[var(--text)] hover:bg-[var(--bg2)]/50">
                      {name}
                      <span className="ml-2 font-sans text-[11px] text-[var(--text-3)]">{schema.description}</span>
                    </summary>
                    <div className="border-t border-[var(--border)] bg-[var(--bg2)]/30 px-4 py-3">
                      <SchemaTree schema={schema} components={doc.components?.schemas} />
                    </div>
                  </details>
                ))}
              </div>
            </>
          )}

          {/* 导入提示 */}
          <div className="mt-6 rounded-lg border border-[var(--border)] bg-[var(--bg2)]/40 p-4">
            <div className="mb-1 text-[12px] font-semibold text-[var(--text)]">导入第三方工具</div>
            <p className="text-[12px] leading-relaxed text-[var(--text-3)]">
              Postman：Import → Link 粘贴上方文档地址；Apifox/Insomnia 同理。
              公开端点的 token 用发布表单返回的 share_token；开放数据端点用「开放 API」页创建的表单 API Key。
            </p>
          </div>
        </>
      )}
    </div>
  )
}

/** 递归 schema 渲染（轻量版，支持 $ref 解引用一层） */
function SchemaTree({ schema, components, depth = 0 }: { schema: any; components?: Record<string, any>; depth?: number }) {
  if (!schema) return null
  if (depth > 4) return <div className="font-mono text-[11px] text-[var(--text-3)]">…</div>
  if (schema.$ref) {
    const name = schema.$ref.split('/').pop()
    const target = components?.[name as string]
    return (
      <div>
        <div className="font-mono text-[11px] text-[var(--text-2)]">
          $ref → <span className="font-semibold">{name}</span>
        </div>
        {target && <SchemaTree schema={target} components={components} depth={depth + 1} />}
      </div>
    )
  }
  if (schema.type === 'object' && schema.properties) {
    const req = new Set<string>(schema.required ?? [])
    return (
      <div className={depth === 0 ? '' : 'ml-3 border-l border-[var(--border)] pl-3'}>
        {Object.entries(schema.properties).map(([key, sub]: [string, any]) => (
          <div key={key} className="py-0.5">
            <span className="font-mono text-[11px] font-medium text-[var(--text)]">{key}</span>
            {!req.has(key) && <span className="ml-1 text-[10px] text-[var(--text-3)]">?</span>}
            <span className="ml-2 font-mono text-[11px] text-[var(--text-2)]">{schemaType(sub)}</span>
            {sub.description && (
              <span className="ml-2 text-[11px] text-[var(--text-3)]">{sub.description}</span>
            )}
            {(sub.properties || sub.$ref || (sub.items && (sub.items.properties || sub.items.$ref))) && (
              <div className="mt-0.5">
                <SchemaTree schema={sub.items ?? sub} components={components} depth={depth + 1} />
              </div>
            )}
          </div>
        ))}
      </div>
    )
  }
  return <div className="font-mono text-[11px] text-[var(--text-2)]">{schemaType(schema)}</div>
}
