import { useEffect, useState } from 'react'
import { getApiBase } from '../api/client'

interface SSOItem {
  id: number
  provider_name: string
  authorize_url: string
}

/** P9-3 企业 SSO 登录按钮组：从后端获取可用 SSO 列表，点击后重定向到 IdP。 */
export default function SSOLoginButton() {
  const [providers, setProviders] = useState<SSOItem[]>([])
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    fetch(`${getApiBase()}/api/auth/sso-list`)
      .then((r) => (r.ok ? r.json() : []))
      .then((data: SSOItem[]) => setProviders(data))
      .catch(() => setProviders([]))
      .finally(() => setLoading(false))
  }, [])

  if (loading || providers.length === 0) return null

  return (
    <div className="space-y-2">
      <div className="relative flex items-center gap-3">
        <div className="h-px flex-1 bg-(--border)" />
        <span className="shrink-0 text-[11px] text-(--text-3)">或使用企业账号</span>
        <div className="h-px flex-1 bg-(--border)" />
      </div>
      {providers.map((p) => (
        <a
          key={p.id}
          href={`${getApiBase()}/api/sso/login/${p.id}`}
          className="btn h-10 w-full justify-center gap-2 border border-(--border) bg-(--bg2) text-[13px] text-(--text) hover:bg-(--bg3)"
        >
          <svg className="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4" />
            <polyline points="10 17 15 12 10 7" />
            <line x1="15" y1="12" x2="3" y2="12" />
          </svg>
          企业登录 — {p.provider_name}
        </a>
      ))}
    </div>
  )
}
