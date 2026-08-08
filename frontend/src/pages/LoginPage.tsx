import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { authApi, setMe, setToken } from '../api/client'

export default function LoginPage() {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [firstRun, setFirstRun] = useState(false)
  const navigate = useNavigate()

  // 首次部署（系统尚无任何用户）时才提示默认账号；正常状态下不预填、不泄露凭据
  useEffect(() => {
    authApi
      .firstRun()
      .then((r) => setFirstRun(r.first_run))
      .catch(() => setFirstRun(false))
  }, [])

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setLoading(true)
    setError('')
    try {
      const { access_token } = await authApi.login(username, password)
      setToken(access_token)
      const me = await authApi.me() // 缓存登录态（用户名/角色），供顶栏展示
      setMe({ id: me.id, username: me.username, is_admin: me.is_admin })
      navigate('/flows')
    } catch (err: any) {
      setError(err.message || '登录失败')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="flex h-full items-center justify-center bg-[#151517]">
      <form onSubmit={submit} className="w-[360px] rounded-lg border border-[#333338] bg-[#1c1c1f] p-8 shadow-[0_10px_40px_rgba(0,0,0,0.5)]">
        <div className="mb-7 text-center">
          <svg width="34" height="34" viewBox="0 0 24 24" fill="none" className="mx-auto mb-3">
            <path d="M3 17 L9 7 L14 13 L21 4" stroke="#3b82f6" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            <path d="M3 21 L21 21" stroke="#3b82f6" strokeWidth="2" strokeLinecap="round" opacity="0.5" />
          </svg>
          <div className="text-xl font-bold text-[#e4e4e7]">DataSail 数帆</div>
          <div className="mt-1 text-xs text-[#6f6f78]">面向数据库处理的低代码平台</div>
        </div>
        <div className="space-y-4">
          <label className="block">
            <span className="label mb-1.5">用户名</span>
            <input className="input" value={username} onChange={(e) => setUsername(e.target.value)} autoFocus />
          </label>
          <label className="block">
            <span className="label mb-1.5">密码</span>
            <input type="password" className="input" value={password} onChange={(e) => setPassword(e.target.value)} />
          </label>
          {error && <div className="rounded-md border border-[#ef4444]/30 bg-[#ef4444]/10 px-3 py-2 text-xs text-[#fca5a5]">{error}</div>}
          <button type="submit" disabled={loading} className="btn btn-primary w-full justify-center py-2">
            {loading ? '登录中…' : '登录'}
          </button>
          {firstRun && (
            <div className="text-center text-[11px] text-[#6f6f78]">默认账号 admin / admin123</div>
          )}
        </div>
      </form>
    </div>
  )
}
