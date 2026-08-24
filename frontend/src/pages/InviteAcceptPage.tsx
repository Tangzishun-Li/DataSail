// 邀请落地页（orgspace P3-H）：公开路由 /invite/:token，无需登录即可预览邀请
// （组织名/邀请人/角色/有效期）；未登录点「登录并加入」跳 /login 携带 return_to，
// 登录成功回本页一键接受入组 → 跳转组织详情。
// API 契约（00 文档 §6 冻结 + INTEG-P2 实装为准）：
//   GET  /api/invites/{token}        公开预览 {org_name, inviter, role, expires_at}
//   POST /api/invites/{token}/accept 登录即可 {org_id, my_role}
// 失败态口径：404=链接无效（伪造/不存在，服务端统一文案）/ 410+撤销 / 410+过期。
import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { getApiBase, getToken } from '../api/client'

/** 预览响应（只暴露展示字段） */
interface InvitePreview {
  org_name: string
  inviter: string
  role: string
  expires_at: string
}

/** 接受响应 */
interface AcceptResult {
  org_id: number
  my_role: string
}

const ROLE_META: Record<string, { label: string; desc: string }> = {
  owner: { label: '所有者', desc: '全部权限 + 转让/删除组织' },
  admin: { label: '管理员', desc: '成员与邀请管理、组织改名' },
  editor: { label: '编辑者', desc: '创建和编辑流程/数据源/表单等资源' },
  viewer: { label: '只读', desc: '查看流程、运行记录与改动记录' },
}

function roleLabel(role: string): string {
  return ROLE_META[role]?.label ?? role
}

function roleDesc(role: string): string {
  return ROLE_META[role]?.desc ?? ''
}

/** 后端 expires_at 为无时区标记的 UTC isoformat；补 Z 按 UTC 解析（否则按本地时区偏 8 小时） */
function parseUtcIso(s: string): number {
  return Date.parse(/[zZ]|[+-]\d{2}:?\d{2}$/.test(s) ? s : `${s}Z`)
}

function fmtExpires(s: string): string {
  return new Date(parseUtcIso(s)).toLocaleString('zh-CN', { hour12: false })
}

/* 品牌 Logo：渐变色块 + 双帆 + 波浪（与登录页同款缩小版） */
function Logo({ size = 40 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" fill="none" aria-hidden>
      <defs>
        <linearGradient id="ds-invite-logo" x1="4" y1="2" x2="44" y2="46" gradientUnits="userSpaceOnUse">
          <stop stopColor="#60a5fa" />
          <stop offset="0.45" stopColor="#3b82f6" />
          <stop offset="1" stopColor="#8b5cf6" />
        </linearGradient>
      </defs>
      <rect x="1" y="1" width="46" height="46" rx="13" fill="url(#ds-invite-logo)" />
      <rect x="1" y="1" width="46" height="46" rx="13" stroke="rgba(255,255,255,0.22)" strokeWidth="1.5" />
      <path d="M14.5 36.5 23.5 11.5 32.5 36.5Z" fill="rgba(255,255,255,0.95)" stroke="rgba(255,255,255,0.95)" strokeWidth="1.5" strokeLinejoin="round" />
      <path d="M23.5 11.5 30.5 24.5 23.5 24.5Z" fill="rgba(255,255,255,0.45)" />
      <path d="M23.5 11.5v25" stroke="rgba(255,255,255,0.85)" strokeWidth="1.6" strokeLinecap="round" />
      <path d="M11 41.5c3.6-2.6 7.4-2.6 11 0s7.4 2.6 11 0" stroke="rgba(255,255,255,0.75)" strokeWidth="2" strokeLinecap="round" />
    </svg>
  )
}

type Phase = 'loading' | 'ready' | 'error'

export default function InviteAcceptPage() {
  const { token } = useParams<{ token: string }>()
  const navigate = useNavigate()
  const [phase, setPhase] = useState<Phase>('loading')
  const [preview, setPreview] = useState<InvitePreview | null>(null)
  /** 服务端 detail 文案（404 无效 / 410 已撤销 / 410 已过期三态直接展示） */
  const [errorMsg, setErrorMsg] = useState('')
  const [accepting, setAccepting] = useState(false)
  const [acceptError, setAcceptError] = useState('')

  // 未登录跳登录携带 return_to；HashRouter 下用 location.hash 拼 query（#/login?return_to=…）
  const loginHref = `/login?return_to=${encodeURIComponent(`/invite/${token ?? ''}`)}`

  const load = useCallback(async () => {
    if (!token) return
    setPhase('loading')
    setErrorMsg('')
    try {
      // 公开预览免登录：自建轻量 fetch 封装（不走全局 api()，避免其 401 兜底逻辑误伤公开路由）
      const res = await fetch(`${getApiBase()}/api/invites/${encodeURIComponent(token)}`)
      if (!res.ok) {
        let detail = res.statusText
        try {
          detail = (await res.json()).detail || detail
        } catch {
          /* ignore：非 JSON 响应（代理错误页等）退回 statusText */
        }
        setPreview(null)
        setErrorMsg(detail)
        setPhase('error')
        return
      }
      const body = (await res.json()) as InvitePreview
      // 后端预览对过期/撤销也返回 200（状态只在 accept 时执行）；过期可在前端按有效期直接判定，
      // 与后端 resolve_invite 的惰性 expired 口径一致——避免用户面对必然失败的接受按钮。
      if (parseUtcIso(body.expires_at) <= Date.now()) {
        setPreview(null)
        setErrorMsg('邀请已过期')
        setPhase('error')
        return
      }
      setPreview(body)
      setPhase('ready')
    } catch {
      setPreview(null)
      setErrorMsg('网络连接失败，请稍后重试')
      setPhase('error')
    }
  }, [token])

  useEffect(() => {
    void load()
  }, [load])

  /** 一键接受入组（登录态）→ 成功跳组织详情（org_id 来自 accept 响应） */
  const accept = async () => {
    if (!token || accepting) return
    setAccepting(true)
    setAcceptError('')
    try {
      const headers: Record<string, string> = { 'Content-Type': 'application/json' }
      const t = getToken()
      if (t) headers['Authorization'] = `Bearer ${t}`
      const res = await fetch(`${getApiBase()}/api/invites/${encodeURIComponent(token)}/accept`, {
        method: 'POST',
        headers,
      })
      if (!res.ok) {
        let detail = res.statusText
        try {
          detail = (await res.json()).detail || detail
        } catch {
          /* ignore */
        }
        if (res.status === 401) {
          // token 中途失效（被登出/过期）：回到未登录分支重新走 return_to 流程
          setAcceptError('')
          navigate(loginHref)
          return
        }
        // 410 已撤销/已过期（预览端不暴露状态，accept 才判定）：切终态失败卡，不留死按钮
        setAcceptError('')
        setErrorMsg(detail || '接受失败，请稍后重试')
        setPhase('error')
        return
      }
      const r = (await res.json()) as AcceptResult
      navigate(`/orgs/${r.org_id}`)
    } catch {
      setAcceptError('网络连接失败，请稍后重试')
    } finally {
      setAccepting(false)
    }
  }

  const loggedIn = !!getToken()

  return (
    <div className="flex h-full flex-col bg-[var(--bg0)]">
      {/* 品牌顶栏（公开页极简头：Logo + 返回入口） */}
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-[var(--border)] bg-[var(--bg1)]/90 px-4 backdrop-blur">
        <span className="flex h-7 w-7 items-center justify-center">
          <Logo size={22} />
        </span>
        <span className="text-[14px] font-bold tracking-wide text-[var(--text)]">
          DataSail <span className="font-normal text-[var(--text-3)]">数帆</span>
        </span>
        <span className="badge badge-blue ml-1">组织邀请</span>
        <div className="ml-auto flex items-center gap-2">
          {loggedIn ? (
            <Link to="/orgs" className="btn btn-ghost px-3">
              我的组织
            </Link>
          ) : (
            <Link to="/login" className="btn btn-ghost px-3">
              登录
            </Link>
          )}
        </div>
      </header>

      <main className="flex min-h-0 flex-1 items-center justify-center overflow-auto px-4 py-8">
        <div className="w-full max-w-sm">
          {/* 加载中 */}
          {phase === 'loading' && (
            <div className="card empty rounded-xl" data-testid="invite-loading">
              <div className="loading">正在获取邀请信息…</div>
            </div>
          )}

          {/* 失败态：404 无效 / 410 已撤销 / 410 已过期——文案直出服务端统一口径 */}
          {phase === 'error' && (
            <div className="card empty ds-fade-in rounded-xl" data-testid="invite-error">
              <span className="flex h-12 w-12 items-center justify-center rounded-full border border-[var(--danger)]/30 bg-[var(--danger)]/10 text-[var(--text-danger)]">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden>
                  <path d="M12 3 21 19.5H3L12 3Z" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
                  <path d="M12 9.5v4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                  <circle cx="12" cy="16.6" r="1" fill="currentColor" />
                </svg>
              </span>
              <div className="empty-title">邀请链接不可用</div>
              <div className="empty-hint">{errorMsg || '链接无效或已失效'}（可能已过期、被撤销或地址有误）</div>
              <Link to={loggedIn ? '/dashboard' : '/login'} className="btn btn-ghost mt-1 px-4">
                {loggedIn ? '返回工作台' : '去登录'}
              </Link>
            </div>
          )}

          {/* 就绪态：邀请卡片预览 + 接受动作 */}
          {phase === 'ready' && preview && (
            <div className="card ds-fade-in rounded-xl p-6" data-testid="invite-card">
              {/* 组织名大字居中（卡片式布局：主信息突出） */}
              <div className="flex flex-col items-center text-center">
                <span className="flex h-14 w-14 items-center justify-center rounded-2xl border border-[var(--accent)]/30 bg-[var(--accent)]/10 text-[var(--accent)]">
                  <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                    <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
                    <circle cx="9" cy="7" r="4" />
                    <path d="M22 21v-2a4 4 0 0 0-3-3.87" />
                    <path d="M16 3.13a4 4 0 0 1 0 7.75" />
                  </svg>
                </span>
                <div className="mt-3 text-[13px] text-[var(--text-3)]">{preview.inviter || '组织成员'} 邀请你加入</div>
                <h1 className="mt-1 text-[20px] font-bold leading-snug text-[var(--text)]" data-testid="invite-org-name">
                  {preview.org_name}
                </h1>
              </div>

              {/* 角色说明卡（入组角色发链接时已定死） */}
              <div className="mt-5 grid gap-2 rounded-lg border border-[var(--border)] bg-[var(--bg-inset)]/60 p-3 text-[13px]">
                <div className="flex items-center justify-between">
                  <span className="text-[var(--text-3)]">入组角色</span>
                  <span className="badge badge-blue" data-testid="invite-role">
                    {roleLabel(preview.role)}
                  </span>
                </div>
                <div className="text-[11px] leading-relaxed text-[var(--text-3)]">{roleDesc(preview.role)}</div>
                <div className="mt-1 flex items-center justify-between border-t border-[var(--border)] pt-2">
                  <span className="text-[var(--text-3)]">有效期至</span>
                  <span className="text-[var(--text-2)]" data-testid="invite-expires-at">
                    {fmtExpires(preview.expires_at)}
                  </span>
                </div>
              </div>

              {/* 动作区：未登录=登录并加入（携 return_to 回跳）；已登录=一键接受 */}
              {!loggedIn ? (
                <>
                  <Link
                    to={loginHref}
                    className="btn btn-primary mt-5 h-10 w-full justify-center text-[13px]"
                    data-testid="invite-login-btn"
                  >
                    登录后加入组织
                  </Link>
                  <div className="mt-2 text-center text-[11px] leading-relaxed text-[var(--text-3)]">
                    还没有账号？请联系组织管理员开通后再回来接受邀请
                  </div>
                </>
              ) : (
                <>
                  <button
                    onClick={() => void accept()}
                    disabled={accepting}
                    className="btn btn-primary mt-5 h-10 w-full justify-center gap-2 text-[13px]"
                    data-testid="invite-accept-btn"
                  >
                    {accepting && (
                      <svg className="ds-spin-slow h-4 w-4" viewBox="0 0 24 24" fill="none" aria-hidden>
                        <circle cx="12" cy="12" r="9" stroke="rgba(255,255,255,0.3)" strokeWidth="2.5" />
                        <path d="M21 12a9 9 0 0 0-9-9" stroke="#fff" strokeWidth="2.5" strokeLinecap="round" />
                      </svg>
                    )}
                    {accepting ? '正在加入…' : '接受邀请加入组织'}
                  </button>
                  {acceptError && (
                    <div
                      role="alert"
                      aria-live="polite"
                      className="alert alert-error mt-3"
                      data-testid="invite-accept-error"
                    >
                      <svg className="mt-px h-3.5 w-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
                        <circle cx="12" cy="12" r="9" />
                        <line x1="12" y1="8" x2="12" y2="12.5" />
                        <line x1="12" y1="16" x2="12.01" y2="16" />
                      </svg>
                      <span>{acceptError}</span>
                    </div>
                  )}
                </>
              )}
            </div>
          )}
        </div>
      </main>
    </div>
  )
}
