import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { authApi, setToken } from '../api/client'

export default function LoginPage() {
  const [username, setUsername] = useState('admin')
  const [password, setPassword] = useState('admin123')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const navigate = useNavigate()

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setLoading(true)
    setError('')
    try {
      const { access_token } = await authApi.login(username, password)
      setToken(access_token)
      navigate('/flows')
    } catch (err: any) {
      setError(err.message || '登录失败')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="flex h-full items-center justify-center bg-gray-100">
      <form onSubmit={submit} className="w-96 rounded-xl bg-white p-8 shadow-lg">
        <div className="mb-6 text-center">
          <div className="text-2xl font-bold text-gray-800">DataSail 数帆</div>
          <div className="mt-1 text-sm text-gray-400">面向数据库处理的低代码平台</div>
        </div>
        <div className="space-y-4">
          <label className="block">
            <span className="mb-1 block text-sm font-medium text-gray-600">用户名</span>
            <input
              className="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-sm font-medium text-gray-600">密码</span>
            <input
              type="password"
              className="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>
          {error && <div className="rounded bg-red-50 px-3 py-2 text-xs text-red-600">{error}</div>}
          <button
            type="submit"
            disabled={loading}
            className="w-full rounded-lg bg-blue-600 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
          >
            {loading ? '登录中…' : '登录'}
          </button>
          <div className="text-center text-xs text-gray-400">默认账号 admin / admin123</div>
        </div>
      </form>
    </div>
  )
}
