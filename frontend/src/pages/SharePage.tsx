// 只读分享视图（C2）：任何人凭链接查看流程结构，不可编辑；
// 登录后可「复制为我的流程」（走导入接口，数据源引用需重新选择）。
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { flowApi, getApiBase, getToken } from '../api/client'
import ResultTable from '../components/ResultTable'
import QRCanvas from '../components/QRCanvas'
import { Menu, Modal } from '../components/ui'
import { toast } from '../lib/toast'
import { fmtTime } from '../lib/time'
import type { FlowDSL, NodeType } from '../types'
import { NODE_META } from '../types'

/** Run35-B：start 节点参数声明（与后端 _start_params / PropertyPanel StartParam 同构） */
interface ShareParam {
  name: string
  type: 'string' | 'integer' | 'float' | 'boolean' | 'json'
  required?: boolean
  default?: string | number | boolean | null
  description?: string
}

interface ShareData {
  name: string
  description: string
  dsl: FlowDSL
  current_version: string
  warnings: { node_id: string; message: string }[]
  /** Run35-B：start 参数声明列表；空 = 无参数流程（直接显示运行按钮） */
  params: ShareParam[]
  expires_at: string | null
  created_at: string | null
  /** Run29-D 访问统计：本链接已被成功查看的次数（含本次） */
  view_count: number
}

/** Run35-B：run 端点响应（后端保证仅这 5 个键，无 DSL/节点中间输出/数据源信息） */
interface RunResult {
  output: Record<string, unknown>[]
  count: number
  duration_ms: number
  warnings: string[]
  error: string | null
}

/* 品牌 Logo：渐变底 + 数据帆 */
function Logo() {
  return (
    <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-[var(--accent)] to-[var(--accent-dim)] shadow-[0_0_0_1px_rgba(59,130,246,0.35),0_2px_8px_rgba(59,130,246,0.25)]">
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden>
        <path d="M3 17 L9 7 L14 13 L21 4" stroke="#fff" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
        <path d="M3 21 L21 21" stroke="#fff" strokeWidth="2" strokeLinecap="round" opacity="0.6" />
      </svg>
    </span>
  )
}

const ClockIcon = () => (
  <svg width="11" height="11" viewBox="0 0 16 16" fill="none" aria-hidden>
    <circle cx="8" cy="8" r="6.2" stroke="currentColor" strokeWidth="1.3" />
    <path d="M8 4.8V8l2.2 1.4" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
  </svg>
)

const LockIcon = () => (
  <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden className="mt-px shrink-0">
    <rect x="3" y="7" width="10" height="7" rx="1.8" stroke="currentColor" strokeWidth="1.3" />
    <path d="M5.2 7V5a2.8 2.8 0 0 1 5.6 0v2" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
  </svg>
)

const CheckIcon = () => (
  <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden className="ds-check mt-px shrink-0">
    <circle cx="8" cy="8" r="6.2" stroke="#22c55e" strokeWidth="1.3" />
    <path d="M5 8.2 7.2 10.4 11 6" stroke="#22c55e" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
)

const Spinner = () => (
  <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden className="ds-spin-slow shrink-0">
    <circle cx="8" cy="8" r="6" stroke="currentColor" strokeWidth="1.6" opacity="0.25" />
    <path d="M14 8a6 6 0 0 0-6-6" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
  </svg>
)

/** 节点摘要：分享视图卡片上的一行说明 */
function nodeSummary(node: { id: string; type: NodeType; label: string; config: Record<string, any> }): string {
  const c = node.config ?? {}
  switch (node.type) {
    case 'start':
      return `参数：${(c.params ?? []).map((p: any) => p.name).join('、') || '无'}`
    case 'sql_source':
      return String(c.sql ?? '').slice(0, 90) || 'SQL 查询'
    case 'join':
      return `左 ${c.left_node} ⨝ 右 ${c.right_node}  ON ${c.left_key} = ${c.right_key}`
    case 'transform':
      return `操作：${c.operation ?? ''}`
    case 'union':
      return `操作：${c.operation ?? 'union'}`
    case 'constant':
      return `${(c.rows ?? []).length} 行数据`
    case 'script':
      return (c.code ?? '').trim() ? `Python 代码节点` : `${(c.expressions ?? []).length} 条表达式`
    case 'branch':
      return String(c.condition ?? '') || '条件分支'
    case 'validate':
      return `${(c.rules ?? []).length} 条规则 · ${c.mode === 'rows' ? '异常行' : '校验报告'}`
    case 'output':
      return (c.fields ?? []).length ? `输出 ${(c.fields ?? []).length} 个字段` : '原样输出全部字段'
    default:
      return ''
  }
}

/** 表单字符串 → 参数值（照 DebugDrawer.parseParamValue 口径：空串=不传） */
function parseParamValue(p: ShareParam, raw: string): unknown {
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

/** 按拓扑深度分列：同列节点并列，列间为数据流向 */
function useColumns(dsl: FlowDSL | null): { id: string; depth: number }[] {
  return useMemo(() => {
    if (!dsl) return []
    const nodes = dsl.nodes ?? []
    const nodeIds = new Set(nodes.map((n) => n.id))
    const depthOf: Record<string, number> = {}
    const edges = dsl.edges ?? []
    // 迭代求深度：depth = max(入边源节点深度) + 1
    let changed = true
    for (const n of nodes) depthOf[n.id] = 0
    while (changed) {
      changed = false
      for (const e of edges) {
        if (!nodeIds.has(e.source) || !nodeIds.has(e.target)) continue
        const d = depthOf[e.source] + 1
        if (d > depthOf[e.target]) {
          depthOf[e.target] = d
          changed = true
        }
      }
    }
    return nodes.map((n) => ({ id: n.id, depth: depthOf[n.id] ?? 0 }))
  }, [dsl])
}

export default function SharePage() {
  const { token } = useParams<{ token: string }>()
  const navigate = useNavigate()
  const [data, setData] = useState<ShareData | null>(null)
  const [error, setError] = useState('')
  const [copying, setCopying] = useState(false)
  const [copiedMsg, setCopiedMsg] = useState('')
  /** Run30-E 访问码闸门：need_code 响应时展示输码框；通过前不渲染流程内容 */
  const [needCode, setNeedCode] = useState(false)
  const [code, setCode] = useState('')
  const [codeError, setCodeError] = useState('')
  const [checking, setChecking] = useState(false)
  /** Run52-C 密码闸门：403 {code: password_required} 时展示密码输入门；通过 POST verify 解锁后
   *  密码仅存内存态（刷新需重输），后续 GET 走 X-Share-Password 头、run/导出走 body.password。
   *  pwInput = 密码门输入框（不参与请求）；pw = 已解锁密码（仅 verify 成功后写入，避免输入抖动触发请求） */
  const [needPassword, setNeedPassword] = useState(false)
  const [pwInput, setPwInput] = useState('')
  const [pw, setPw] = useState('')
  const [passwordError, setPasswordError] = useState('')
  const [verifying, setVerifying] = useState(false)
  /** Run35-B：参数化运行：表单值（字符串态，提交时按类型解析）/ 运行中 / 错误 / 结果 */
  const [runParams, setRunParams] = useState<Record<string, string>>({})
  const [running, setRunning] = useState(false)
  const [runError, setRunError] = useState('')
  const [runResult, setRunResult] = useState<RunResult | null>(null)
  /** Run37-E：分享页结果导出（公开端点，免登录）——format=csv|xlsx，带访问码时随 query 传 code */
  const [exporting, setExporting] = useState<'csv' | 'xlsx' | null>(null)
  /** Run45-A：标题栏「二维码」放大展示弹窗（现场演示：把当前分享页 URL 生成大码供扫） */
  const [qrOpen, setQrOpen] = useState(false)

  const load = useCallback(
    async (withCode?: string) => {
      if (!token) return
      try {
        const url = `${getApiBase()}/share/${token}${withCode ? `?code=${encodeURIComponent(withCode)}` : ''}`
        // Run52-C：已解锁（密码在内存态）→ 随请求携带 X-Share-Password 头（不走 URL，避免落日志）
        const headers: Record<string, string> = {}
        if (pw) headers['X-Share-Password'] = pw
        const res = await fetch(url, { headers })
        if (res.status === 401) {
          // 访问码错误 / 密码错误（链接有效但凭证不对）
          setCodeError('访问码错误，请重新输入')
          setPasswordError('密码错误')
          return
        }
        if (res.status === 403) {
          // Run52-C：设了密码且未携带 → 渲染密码输入门（token 不变，不渲染任何内容）
          let codeFlag = ''
          try {
            const j = await res.json()
            codeFlag = j?.detail?.code ?? j?.code ?? ''
          } catch {
            /* ignore */
          }
          if (codeFlag === 'password_required') {
            setNeedPassword(true)
            setData(null)
            setNeedCode(false)
            setCode('')
            setRunResult(null)
            return
          }
        }
        if (!res.ok) {
          let detail = res.statusText
          try {
            detail = (await res.json()).detail || detail
          } catch {
            /* ignore */
          }
          throw new Error(detail)
        }
        const body = await res.json()
        if (body?.need_code) {
          // Run30-E：该分享设置了访问码，渲染输码框（token 不变）。
          // Run37-E 修复：从其他分享页切过来时旧 data 仍在，闸门被 !data 条件挡住
          // → 带码分享内容经状态残留泄漏给无码访问者；必须清空旧内容与残留码。
          setNeedCode(true)
          setData(null)
          setCode('')
          setCodeError('')
          return
        }
        setData(body)
        setNeedCode(false)
        setNeedPassword(false)
        setError('')
        // Run37-E 修复：仅显式提交访问码（withCode）时保留 code——供带码分享的
        // 运行（body.code）与导出（?code=）携带；无码加载清空，避免切换分享串码。
        // 原 setCode('') 把已解锁的访问码清掉，导致带码分享运行/导出必 401（Run35-B 遗留）。
        setCode(withCode ?? '')
        setCodeError('')
        setPasswordError('')
        // Run35-B：加载成功后重置运行区（清空上次结果/错误，表单按默认值初始化）
        setRunResult(null)
        setRunError('')
        setRunParams(
          Object.fromEntries(
            ((body.params ?? []) as ShareParam[]).map((p) => [
              p.name,
              p.default !== undefined && p.default !== null ? String(p.default) : '',
            ]),
          ),
        )
      } catch (err: any) {
        setError(err.message || '链接无效')
        setData(null)
      }
    },
    [token, pw],
  )

  useEffect(() => {
    load()
  }, [load])

  /** Run30-E：提交访问码重新请求（链接/token 不变，仅带 code 参数） */
  const submitCode = () => {
    setChecking(true)
    setCodeError('')
    load(code.trim())
      .catch(() => {})
      .finally(() => setChecking(false))
  }

  /** Run52-C：提交密码 → POST /share/{token}/verify → 通过后写入内存态密码并重新拉取内容。
   *  密码不落任何存储（localStorage/sessionStorage 均不写），页面刷新需重输；错误 toast「密码错误」。 */
  const submitPassword = async () => {
    const value = pwInput.trim()
    if (!value || verifying) return
    setVerifying(true)
    setPasswordError('')
    try {
      const res = await fetch(`${getApiBase()}/share/${token}/verify`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: value }),
      })
      if (res.status === 401) {
        toast.error('密码错误')
        setPasswordError('密码错误')
        return
      }
      if (!res.ok) {
        let detail = res.statusText
        try {
          detail = (await res.json()).detail || detail
        } catch {
          /* ignore */
        }
        toast.error(detail || '校验失败')
        return
      }
      // 解锁成功：写入内存态密码 → load 依赖变化自动重拉内容（GET 携带 X-Share-Password）
      setPw(value)
      setPwInput('')
      setNeedPassword(false)
    } catch (err: any) {
      toast.error(err.message || '网络错误，请稍后重试')
    } finally {
      setVerifying(false)
    }
  }

  /** Run35-B：调 run 端点执行已发布版本 → 结果表（Run37-E 起有结果数据时可导出 CSV/Excel，走公开导出端点） */
  const runFlow = async () => {
    if (!data || running) return
    setRunning(true)
    setRunError('')
    setRunResult(null)
    try {
      const params: Record<string, unknown> = {}
      for (const p of data.params ?? []) {
        const v = parseParamValue(p, runParams[p.name] ?? '')
        if (v !== undefined) params[p.name] = v
      }
      const body: Record<string, unknown> = { params }
      // 设了访问码的分享：run 端点独立校验 code，随请求体带上（语义同 GET ?code=）
      if (code) body.code = code
      // Run52-C：设了密码的分享：随请求体带上（语义同 GET X-Share-Password 头）
      if (pw) body.password = pw
      const res = await fetch(`${getApiBase()}/share/${token}/run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      let json: any = {}
      try {
        json = await res.json()
      } catch {
        /* 非 JSON 响应（代理错误页等）按空处理 */
      }
      if (!res.ok) {
        setRunError(json?.detail || `运行失败（HTTP ${res.status}）`)
        return
      }
      setRunResult(json as RunResult)
    } catch (err: any) {
      setRunError(err.message || '网络错误，请稍后重试')
    } finally {
      setRunning(false)
    }
  }

  /** Run37-E：分享结果导出——POST /share/{token}/run?format=csv|xlsx（Run37-A 契约：公开免登录，
   *  请求体 {code?, params} 与运行端点同形，导出即按当前表单参数重跑并下载）。blob 下载
   *  share_{token前8位}.{ext}，成功/失败 toast 反馈。 */
  const doShareExport = async (fmt: 'csv' | 'xlsx') => {
    if (!token || exporting) return
    setExporting(fmt)
    try {
      const params: Record<string, unknown> = {}
      for (const p of data?.params ?? []) {
        const v = parseParamValue(p, runParams[p.name] ?? '')
        if (v !== undefined) params[p.name] = v
      }
      const body: Record<string, unknown> = { params }
      // 设了访问码的分享：随请求体带上（语义同运行端点）
      if (code) body.code = code
      // Run52-C：设了密码的分享：随请求体带上（语义同运行端点）
      if (pw) body.password = pw
      const res = await fetch(
        `${getApiBase()}/share/${token}/run?format=${fmt}`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        },
      )
      if (!res.ok) {
        let detail = res.statusText
        try {
          detail = (await res.json()).detail || detail
        } catch {
          /* ignore */
        }
        throw new Error(detail)
      }
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `share_${token.slice(0, 8)}.${fmt}`
      a.click()
      URL.revokeObjectURL(url)
      toast.success(`已导出 ${runResult?.count ?? 0} 行${fmt === 'csv' ? ' CSV' : ' Excel'}`)
    } catch (err: any) {
      toast.error(`导出失败：${err.message || '网络错误'}`)
    } finally {
      setExporting(null)
    }
  }

  /** Run35-B：结果表列 = 各行字段并集（保持首见顺序） */
  const resultColumns = useMemo(() => {
    const keys: string[] = []
    for (const row of runResult?.output ?? []) {
      for (const k of Object.keys(row)) {
        if (!keys.includes(k)) keys.push(k)
      }
    }
    return keys.map((k) => ({ key: k, label: k, mono: true, width: 140 }))
  }, [runResult])

  const columns = useColumns(data?.dsl ?? null)
  const depths = useMemo(() => [...new Set(columns.map((c) => c.depth))].sort((a, b) => a - b), [columns])
  const nodeMap = useMemo(() => {
    const m = new Map<string, FlowDSL['nodes'][number]>()
    for (const n of data?.dsl?.nodes ?? []) m.set(n.id, n)
    return m
  }, [data])

  const warningsByNode = useMemo(() => {
    const m = new Map<string, string[]>()
    for (const w of data?.warnings ?? []) {
      m.set(w.node_id, [...(m.get(w.node_id) ?? []), w.message])
    }
    return m
  }, [data])

  /** 复制为我的流程：把分享载荷作为流程包导入（需要登录） */
  const copyToMine = async () => {
    if (!data) return
    if (!getToken()) {
      navigate('/login')
      return
    }
    setCopying(true)
    try {
      const file = new File([JSON.stringify({ name: data.name, description: data.description, dsl: data.dsl })], 'shared.flow.json', {
        type: 'application/json',
      })
      const r = await flowApi.import(file)
      setCopiedMsg(`已复制为「${r.flow.name}」`)
      setTimeout(() => navigate(`/flows/${r.flow.id}`), 1200)
    } catch (err: any) {
      setError(`复制失败：${err.message}`)
    } finally {
      setCopying(false)
    }
  }

  const loggedIn = !!getToken()

  return (
    <div className="flex h-full flex-col bg-[var(--bg0)]">
      {/* 品牌顶栏 */}
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-[var(--border)] bg-[var(--bg1)]/90 px-4 backdrop-blur">
        <Logo />
        <span className="text-[14px] font-bold tracking-wide text-[var(--text)]">
          DataSail <span className="font-normal text-[var(--text-3)]">数帆</span>
        </span>
        <span className="badge badge-blue ml-1">只读分享</span>
        {data && (
          <span className="ml-2 hidden items-center gap-1.5 text-[11px] text-[var(--text-3)] sm:flex">
            <ClockIcon />
            有效期至 {fmtTime(data.expires_at)}
            {/* Run29-D 访问统计：灰字小标签（含本次访问） */}
            <span className="ml-2 flex items-center gap-1" data-testid="run29d-view-count">
              {data.view_count > 0 ? `访问 ${data.view_count} 次` : '未访问'}
            </span>
          </span>
        )}
        <div className="ml-auto flex items-center gap-2">
          {/* Run45-A：标题栏「二维码」按钮（分享有效时显示）——放大展示，供现场演示扫码 */}
          {data && (
            <button
              onClick={() => setQrOpen(true)}
              className="btn btn-ghost px-3"
              title="二维码"
              aria-label="二维码"
              data-testid="run45a-sharepage-qr-btn"
            >
              <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden>
                <rect x="2" y="2" width="5" height="5" rx="1" stroke="currentColor" strokeWidth="1.3" />
                <rect x="9" y="2" width="5" height="5" rx="1" stroke="currentColor" strokeWidth="1.3" />
                <rect x="2" y="9" width="5" height="5" rx="1" stroke="currentColor" strokeWidth="1.3" />
                <path d="M9 9h2.5v2.5H9zM12.5 12.5H14V14h-1.5z" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round" />
              </svg>
              二维码
            </button>
          )}
          <button onClick={() => (loggedIn ? navigate('/flows') : navigate('/login'))} className="btn btn-ghost px-3">
            {loggedIn ? '进入控制台' : '登录'}
          </button>
        </div>
      </header>

      <main className="min-h-0 flex-1 overflow-auto">
        <div className="mx-auto max-w-4xl p-6">
          {error && (
            <div className="card empty ds-fade-in rounded-xl">
              <span className="flex h-12 w-12 items-center justify-center rounded-full border border-[var(--danger)]/30 bg-[var(--danger)]/10 text-[var(--text-danger)]">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden>
                  <path
                    d="M12 3 21 19.5H3L12 3Z"
                    stroke="currentColor"
                    strokeWidth="1.6"
                    strokeLinejoin="round"
                  />
                  <path d="M12 9.5v4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                  <circle cx="12" cy="16.6" r="1" fill="currentColor" />
                </svg>
              </span>
              <div className="empty-title">分享链接不可用</div>
              <div className="empty-hint">{error}（可能已过期、被撤销或地址有误）</div>
              <button
                onClick={() => (loggedIn ? navigate('/flows') : navigate('/login'))}
                className="btn btn-ghost mt-1 px-4"
              >
                {loggedIn ? '返回控制台' : '去登录'}
              </button>
            </div>
          )}

          {!data && !error && !needCode && !needPassword && <div className="loading">加载分享内容…</div>}

          {/* Run30-E 访问码闸门：分享设置了访问码，先输码再看内容（token 不变） */}
          {needCode && !data && !error && (
            <div className="card ds-fade-in mx-auto max-w-sm rounded-xl p-6 text-center">
              <span className="mx-auto flex h-12 w-12 items-center justify-center rounded-full border border-[var(--accent)]/30 bg-[var(--accent)]/10 text-[var(--accent)]">
                <svg width="20" height="20" viewBox="0 0 16 16" fill="none" aria-hidden>
                  <rect x="3" y="7" width="10" height="7" rx="1.8" stroke="currentColor" strokeWidth="1.4" />
                  <path d="M5.2 7V5a2.8 2.8 0 0 1 5.6 0v2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                </svg>
              </span>
              <div className="empty-title mt-3">该分享已设置访问码</div>
              <div className="empty-hint">输入访问码后即可查看流程内容</div>
              <div className="mt-4 flex gap-2">
                <input
                  value={code}
                  onChange={(e) => {
                    setCode(e.target.value)
                    setCodeError('')
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && code.trim() && !checking) submitCode()
                  }}
                  maxLength={32}
                  placeholder="访问码"
                  autoFocus
                  className={`input h-10 flex-1 px-3 text-center font-mono text-[13px] ${codeError ? 'border-[var(--danger)]' : ''}`}
                  data-testid="run30e-code-input"
                />
                <button
                  onClick={submitCode}
                  disabled={!code.trim() || checking}
                  className="btn btn-primary h-10 shrink-0 px-4"
                  data-testid="run30e-code-submit"
                >
                  {checking ? <Spinner /> : '确认'}
                </button>
              </div>
              {codeError && (
                <div className="mt-2 text-[12px] text-[var(--text-danger)]" data-testid="run30e-code-error">
                  {codeError}
                </div>
              )}
            </div>
          )}

          {/* Run52-C 密码闸门：分享设置了访问密码，先输密码再看内容（token 不变）。
              密码只存内存态：POST verify 解锁后 GET 携带 X-Share-Password 头重拉，
              刷新页面需重新输入；错误 toast「密码错误」+ 行内提示。 */}
          {needPassword && !data && !error && (
            <div className="card ds-fade-in mx-auto max-w-sm rounded-xl p-6 text-center">
              <span className="mx-auto flex h-12 w-12 items-center justify-center rounded-full border border-[var(--accent)]/30 bg-[var(--accent)]/10 text-[var(--accent)]">
                <svg width="20" height="20" viewBox="0 0 16 16" fill="none" aria-hidden>
                  <rect x="3" y="7" width="10" height="7" rx="1.8" stroke="currentColor" strokeWidth="1.4" />
                  <path d="M5.2 7V5a2.8 2.8 0 0 1 5.6 0v2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                </svg>
              </span>
              <div className="empty-title mt-3">该分享已设置访问密码</div>
              <div className="empty-hint">输入密码后即可查看流程内容（密码请向分享者单独索取）</div>
              <div className="mt-4 flex gap-2">
                <input
                  type="password"
                  value={pwInput}
                  onChange={(e) => {
                    setPwInput(e.target.value)
                    setPasswordError('')
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && pwInput.trim() && !verifying) submitPassword()
                  }}
                  maxLength={128}
                  placeholder="访问密码"
                  autoFocus
                  className={`input h-10 flex-1 px-3 text-center font-mono text-[13px] ${passwordError ? 'border-[var(--danger)]' : ''}`}
                  data-testid="share-password-input"
                />
                <button
                  onClick={submitPassword}
                  disabled={!pwInput.trim() || verifying}
                  className="btn btn-primary h-10 shrink-0 px-4"
                  data-testid="share-password-submit"
                >
                  {verifying ? <Spinner /> : '确认'}
                </button>
              </div>
              {passwordError && (
                <div className="mt-2 text-[12px] text-[var(--text-danger)]" data-testid="share-password-error">
                  {passwordError}
                </div>
              )}
            </div>
          )}

          {data && (
            <>
              {/* 标题区：流程名 + 版本徽章 + 主操作 */}
              <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <h1 className="flex flex-wrap items-center gap-2.5 text-[19px] font-bold tracking-tight text-[var(--text)]">
                    <span className="truncate">{data.name}</span>
                    {data.current_version && (
                      <span className="badge badge-green shrink-0 rounded-md px-2 py-0.5 font-mono text-[11px]">
                        {data.current_version}
                      </span>
                    )}
                  </h1>
                  {data.description && (
                    <p className="mt-1.5 max-w-xl text-[12px] leading-relaxed text-[var(--text-3)]">{data.description}</p>
                  )}
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <button onClick={copyToMine} disabled={copying} className="btn btn-primary px-4">
                    {copying ? <Spinner /> : (
                      <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden>
                        <rect x="5.5" y="5.5" width="8" height="8" rx="1.6" stroke="currentColor" strokeWidth="1.3" />
                        <path d="M10.5 5.5v-1A1.5 1.5 0 0 0 9 3H4.5A1.5 1.5 0 0 0 3 4.5V9a1.5 1.5 0 0 0 1.5 1.5h1" stroke="currentColor" strokeWidth="1.3" />
                      </svg>
                    )}
                    {copying ? '复制中…' : loggedIn ? '复制为我的流程' : '登录后复制为我的流程'}
                  </button>
                </div>
              </div>

              {copiedMsg && (
                <div className="alert alert-success ds-toast-in mb-4 rounded-lg">
                  <CheckIcon />
                  {copiedMsg}
                </div>
              )}

              {/* 只读提示条 */}
              <div className="alert alert-info mb-4 rounded-lg">
                <LockIcon />
                这是只读视图：可查看流程结构并复制为自己的流程。涉及数据源的节点在复制后需重新选择数据源。
              </div>

              {/* Run35-B 参数化运行：填参数 → 出结果表（分享即「数据产品」） */}
              <div className="card mb-4 rounded-xl p-4">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                  <div className="text-[13px] font-medium text-[var(--text)]">
                    参数化运行
                    <span className="ml-2 text-[11px] font-normal text-[var(--text-3)]">
                      执行已发布版本{data.current_version ? `（${data.current_version}）` : ''}，结果可导出
                    </span>
                  </div>
                  {(data.params ?? []).length > 0 && (
                    <button
                      className="text-[11px] text-[var(--text-3)] transition-colors hover:text-[var(--text)]"
                      onClick={() =>
                        setRunParams(
                          Object.fromEntries(
                            (data.params ?? []).map((p) => [
                              p.name,
                              p.default !== undefined && p.default !== null ? String(p.default) : '',
                            ]),
                          ),
                        )
                      }
                    >
                      重置默认值
                    </button>
                  )}
                </div>

                {(data.params ?? []).length > 0 ? (
                  <div className="mb-3 grid gap-3 sm:grid-cols-2">
                    {(data.params ?? []).map((p) => (
                      <div key={p.name}>
                        <div className="mb-1 text-[12px] text-[var(--text)]">
                          <span className="font-mono text-[var(--text-info)]">{p.name}</span>
                          {p.required && <span className="ml-1 text-[var(--text-danger)]">*必填</span>}
                          <span className="ml-1.5 text-[10px] text-[var(--text-3)]">{p.type}</span>
                          {p.description && <span className="ml-1.5 text-[10px] text-[var(--text-3)]">· {p.description}</span>}
                        </div>
                        {p.type === 'boolean' ? (
                          <select
                            className="input font-mono text-[12px]"
                            value={runParams[p.name] ?? ''}
                            onChange={(e) => setRunParams((s) => ({ ...s, [p.name]: e.target.value }))}
                            data-testid={`share-param-${p.name}`}
                          >
                            <option value="">— 不传 —</option>
                            <option value="true">true</option>
                            <option value="false">false</option>
                          </select>
                        ) : p.type === 'json' ? (
                          <textarea
                            className="input h-[64px] resize-y font-mono text-[12px]"
                            placeholder='JSON，如 {"a": 1}'
                            value={runParams[p.name] ?? ''}
                            onChange={(e) => setRunParams((s) => ({ ...s, [p.name]: e.target.value }))}
                            data-testid={`share-param-${p.name}`}
                          />
                        ) : (
                          <input
                            className="input font-mono text-[12px]"
                            type={p.type === 'integer' || p.type === 'float' ? 'number' : 'text'}
                            placeholder={p.description || p.name}
                            value={runParams[p.name] ?? ''}
                            onChange={(e) => setRunParams((s) => ({ ...s, [p.name]: e.target.value }))}
                            data-testid={`share-param-${p.name}`}
                          />
                        )}
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="mb-3 rounded-lg border border-dashed border-[var(--border)] py-3 text-center text-[12px] text-[var(--text-3)]">
                    本流程未声明开始节点参数，直接运行即可。
                  </div>
                )}

                <button
                  onClick={runFlow}
                  disabled={running}
                  className="btn btn-primary px-5"
                  data-testid="share-run-btn"
                >
                  {running ? (
                    <>
                      <Spinner />
                      运行中…
                    </>
                  ) : (
                    '▶ 运行'
                  )}
                </button>

                {runError && (
                  <div
                    className="alert alert-danger ds-fade-in mt-3 rounded-lg"
                    data-testid="share-run-error"
                  >
                    <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden className="mt-px shrink-0">
                      <path d="M8 2 14 13H2L8 2Z" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
                      <path d="M8 6.5v3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                    </svg>
                    运行失败：{runError}
                  </div>
                )}

                {runResult && runResult.count > 0 && (
                  <div className="mt-3 ds-fade-in" data-testid="share-run-result">
                    <div className="mb-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-[var(--text-3)]">
                      <span>
                        共 <span className="font-mono text-[var(--text)]">{runResult.count}</span> 行
                      </span>
                      <span>
                        耗时 <span className="font-mono text-[var(--text)]">{runResult.duration_ms}</span> ms
                      </span>
                      {runResult.warnings?.length > 0 &&
                        runResult.warnings.map((w) => (
                          <span key={w} className="text-[var(--text-warn)]">
                            ⚠ {w}
                          </span>
                        ))}
                      {/* Run37-E：分享结果导出（公开端点）——有结果数据时显示，格式 CSV/Excel */}
                      <Menu
                        testId="share-export-btn"
                        label={exporting ? '导出中…' : '导出结果'}
                        disabled={exporting !== null}
                        align="left"
                        width={128}
                        items={[
                          { key: 'csv', label: '导出 CSV', testId: 'share-export-csv', onClick: () => doShareExport('csv') },
                          { key: 'xlsx', label: '导出 Excel', testId: 'share-export-xlsx', onClick: () => doShareExport('xlsx') },
                        ]}
                      />
                    </div>
                    <div className="overflow-hidden rounded-lg border border-[var(--border)]">
                      <ResultTable
                        columns={resultColumns}
                        rows={(runResult.output ?? []) as Record<string, unknown>[]}
                        maxHeight={360}
                        emptyText="无数据"
                        storageKey="share-run"
                      />
                    </div>
                  </div>
                )}
              </div>

              {/* 拓扑分列图 */}
              {data.dsl?.nodes?.length ? (
                <div className="overflow-x-auto rounded-xl border border-[var(--border)] bg-[var(--bg-inset)] p-5">
                  <div className="flex w-max items-start gap-3">
                    {depths.map((d, ci) => (
                      <div key={ci} className="flex items-start gap-3">
                        {ci > 0 && (
                          <div className="mt-8 flex items-center text-[var(--border-strong)]">
                            <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden>
                              <path d="M2 8h10M9 4.5L12.5 8 9 11.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                            </svg>
                          </div>
                        )}
                        <div className="flex flex-col gap-3">
                          {columns
                            .filter((n) => n.depth === d)
                            .map((n) => {
                              const node = nodeMap.get(n.id)
                              if (!node) return null
                              const meta = NODE_META[node.type]
                              const warns = warningsByNode.get(n.id) ?? []
                              const outTargets = (data.dsl?.edges ?? []).filter((e) => e.source === n.id).map((e) => nodeMap.get(e.target)?.label ?? e.target)
                              return (
                                <div
                                  key={n.id}
                                  className="w-60 rounded-xl border border-[var(--border)] bg-[var(--bg2)] p-3 shadow-[var(--shadow-low)] transition-all duration-200 hover:-translate-y-0.5 hover:border-[var(--border-strong)] hover:shadow-[var(--shadow-md)]"
                                >
                                  <div className="flex items-center gap-1.5">
                                    <span
                                      className="inline-block h-2 w-2 shrink-0 rounded-full"
                                      style={{ background: meta.color, boxShadow: `0 0 6px ${meta.color}66` }}
                                    />
                                    <span className="truncate text-[13px] font-semibold text-[var(--text)]">{node.label || meta.label}</span>
                                    <span className="ml-auto shrink-0 rounded-md border border-[var(--border)] bg-[var(--bg1)] px-1.5 py-px font-mono text-[9px] text-[var(--text-3)]">
                                      {meta.label}
                                    </span>
                                  </div>
                                  <div className="mt-1.5 line-clamp-3 text-[11px] leading-snug text-[var(--text-2)]">{nodeSummary(node)}</div>
                                  {warns.map((w, i) => (
                                    <div
                                      key={i}
                                      className="mt-1.5 flex items-start gap-1 rounded-md border border-[var(--warn)]/25 bg-[var(--warn)]/8 px-1.5 py-1 text-[10px] leading-snug text-[var(--text-warn)]"
                                    >
                                      <svg width="9" height="9" viewBox="0 0 16 16" fill="none" aria-hidden className="mt-px shrink-0">
                                        <path d="M8 2 14 13H2L8 2Z" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
                                        <path d="M8 6.5v3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                                      </svg>
                                      {w}
                                    </div>
                                  ))}
                                  {outTargets.length > 0 && (
                                    <div className="mt-2 flex items-center gap-1 border-t border-[var(--border-soft)] pt-1.5 text-[10px] text-[var(--text-3)]">
                                      <svg width="10" height="10" viewBox="0 0 16 16" fill="none" aria-hidden className="shrink-0">
                                        <path d="M2 8h10M9 4.5L12.5 8 9 11.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                                      </svg>
                                      <span className="truncate">{outTargets.join('、')}</span>
                                    </div>
                                  )}
                                </div>
                              )
                            })}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="card empty rounded-xl">
                  <span className="flex h-12 w-12 items-center justify-center rounded-full border border-[var(--border)] bg-[var(--bg2)] text-[var(--text-3)]">
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden>
                      <rect x="3" y="4" width="18" height="14" rx="2.5" stroke="currentColor" strokeWidth="1.5" />
                      <path d="M3 9h18" stroke="currentColor" strokeWidth="1.5" />
                    </svg>
                  </span>
                  <div className="empty-hint">该流程画布为空</div>
                </div>
              )}

              {/* 字段字典 */}
              {data.dsl?.field_notes && Object.keys(data.dsl.field_notes).length > 0 && (
                <div className="card mt-4 rounded-xl p-4">
                  <div className="mb-2 flex items-center gap-1.5 text-[12px] font-semibold text-[var(--text)]">
                    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden className="text-[var(--accent)]">
                      <path d="M3 8h10M8 3v10" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                      <circle cx="8" cy="8" r="6.2" stroke="currentColor" strokeWidth="1.2" opacity="0.5" />
                    </svg>
                    字段字典
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {Object.entries(data.dsl.field_notes).map(([k, v]) => (
                      <span
                        key={k}
                        className="rounded-md border border-[var(--border)] bg-[var(--bg1)] px-1.5 py-0.5 text-[11px] text-[var(--text-2)]"
                      >
                        <span className="font-mono text-[var(--text-info)]">{k}</span> = {v}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </main>

      {/* Run45-A：二维码放大弹窗——当前分享页 URL 生成大码，现场演示扫码用 */}
      {qrOpen && (
        <Modal
          title="扫码打开本分享"
          width={380}
          onClose={() => setQrOpen(false)}
          footer={
            <button onClick={() => setQrOpen(false)} className="btn-dialog">
              关闭
            </button>
          }
        >
          <div className="flex flex-col items-center gap-2.5 py-1 text-center">
            <QRCanvas
              value={window.location.href}
              size={240}
              ariaLabel="分享二维码"
              testId="run45a-sharepage-qr-large"
              caption="手机扫码打开"
            />
            <div className="max-w-full break-all font-mono text-[10px] leading-relaxed text-[var(--text-3)]">
              {window.location.href}
            </div>
          </div>
        </Modal>
      )}
    </div>
  )
}
