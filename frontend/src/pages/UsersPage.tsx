import { useEffect, useState } from 'react'
import { getMe, usersApi } from '../api/client'
import { ConfirmDialog, Modal, Toggle } from '../components/ui'
import { toast } from '../lib/toast'
import type { User } from '../types'

export default function UsersPage() {
  const [users, setUsers] = useState<User[]>([])
  const [form, setForm] = useState({ username: '', password: '', is_admin: false })
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [loading, setLoading] = useState(true)
  // 行内操作：重置密码 / 确认禁用
  const [resetTarget, setResetTarget] = useState<User | null>(null)
  const [resetPwd, setResetPwd] = useState('')
  const [disableTarget, setDisableTarget] = useState<User | null>(null)
  const me = getMe()

  const load = async () => {
    try {
      setUsers(await usersApi.list())
    } catch (err: any) {
      setError(err.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }
  useEffect(() => {
    load().catch((e: any) => setError(e.message))
  }, [])

  const flash = (msg: string) => {
    setNotice(msg)
    setTimeout(() => setNotice(''), 6000)
  }

  const create = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    try {
      await usersApi.create({
        username: form.username.trim(),
        password: form.password,
        is_admin: form.is_admin,
      })
      setForm({ username: '', password: '', is_admin: false })
      flash(`用户「${form.username.trim()}」创建成功`)
      load()
    } catch (err: any) {
      setError(err.message || '创建失败')
    }
  }

  const resetPassword = async () => {
    if (!resetTarget || resetPwd.length < 6) return
    try {
      await usersApi.patch(resetTarget.id, { password: resetPwd })
      flash(`已重置「${resetTarget.username}」的密码`)
      setResetTarget(null)
      setResetPwd('')
    } catch (err: any) {
      setError(err.message)
    }
  }

  const toggleAdmin = async (u: User) => {
    try {
      await usersApi.patch(u.id, { is_admin: !u.is_admin })
      toast('ok', u.is_admin ? `已取消「${u.username}」的管理员角色` : `已设为管理员「${u.username}」`)
      load()
    } catch (err: any) {
      toast('err', `操作失败：${err.message}`)
    }
  }

  const toggleActive = async (u: User) => {
    setDisableTarget(null)
    try {
      await usersApi.patch(u.id, { is_active: !u.is_active })
      toast('ok', u.is_active ? `已禁用「${u.username}」，其登录将立即失效` : `已启用「${u.username}」`)
      load()
    } catch (err: any) {
      toast('err', `操作失败：${err.message}`)
    }
  }

  return (
    <div className="mx-auto max-w-6xl p-6">
      <div className="page-head">
        <div>
          <h1 className="text-lg font-bold text-[#e4e4e7]">用户管理</h1>
          <p className="mt-0.5 text-xs text-[#6f6f78]">
            管理员可创建用户、重置密码、调整角色与启停账号。普通用户登录后仅能看到自己创建的资源（数据源 / 流程 / API Key / 定时任务）。
          </p>
        </div>
      </div>

      {notice && <div className="alert alert-success mb-4">{notice}</div>}
      {error && <div className="alert alert-error mb-4">{error}</div>}

      {loading ? (
        <div className="loading">加载中…</div>
      ) : (
        <>
      <form onSubmit={create} className="card mb-5 grid gap-3 p-4 sm:grid-cols-[1fr_1fr_auto_auto]">
        <input
          className="input"
          placeholder="用户名（必填）"
          value={form.username}
          onChange={(e) => setForm({ ...form, username: e.target.value })}
          required
        />
        <input
          className="input"
          type="password"
          placeholder="初始密码（至少 6 位）"
          value={form.password}
          onChange={(e) => setForm({ ...form, password: e.target.value })}
          required
          minLength={6}
        />
        <div className="flex items-center gap-2">
          <Toggle checked={form.is_admin} onChange={(v) => setForm({ ...form, is_admin: v })} title="设为管理员" />
          <span className="text-[13px] text-[#a1a1aa]">管理员</span>
        </div>
        <button type="submit" className="btn btn-primary">
          创建用户
        </button>
      </form>

      <div className="card overflow-x-auto">
        <table className="tbl">
          <thead>
            <tr>
              <th>ID</th>
              <th>用户名</th>
              <th>角色</th>
              <th>状态</th>
              <th>创建时间</th>
              <th className="text-right">操作</th>
            </tr>
          </thead>
          <tbody>
            {users.map((u) => {
              const isSelf = me?.id === u.id
              return (
                <tr key={u.id} className={isSelf ? 'bg-[#232327]/60' : ''}>
                  <td className="text-[#6f6f78]">#{u.id}</td>
                  <td className="max-w-[160px] truncate font-medium text-[#e4e4e7]" title={u.username}>
                    {u.username}
                    {isSelf && <span className="badge ml-2 bg-[#3b82f6]/20 text-[#93c5fd]">我</span>}
                  </td>
                  <td>
                    <button
                      onClick={() => toggleAdmin(u)}
                      disabled={isSelf}
                      title={isSelf ? '不能修改自己的角色' : u.is_admin ? '点击取消管理员' : '点击设为管理员'}
                      className={`badge cursor-pointer ${u.is_admin ? 'badge-green' : ''}`}
                    >
                      {u.is_admin ? '管理员' : '普通用户'}
                    </button>
                  </td>
                  <td>
                    <button
                      onClick={() => (u.is_active ? setDisableTarget(u) : toggleActive(u))}
                      disabled={isSelf}
                      title={isSelf ? '不能禁用自己' : u.is_active ? '点击禁用' : '点击启用'}
                      className={`badge cursor-pointer ${!u.is_active ? 'badge-red' : 'badge-green'}`}
                    >
                      {u.is_active ? '启用' : '已禁用'}
                    </button>
                  </td>
                  <td className="whitespace-nowrap text-[12px] tabular-nums text-[#a1a1aa]">{u.created_at ? new Date(u.created_at).toLocaleString() : '-'}</td>
                  <td className="text-right">
                    <button
                      onClick={() => {
                        setResetTarget(u)
                        setResetPwd('')
                      }}
                      className="btn btn-ghost px-2 py-1 text-[11px]"
                    >
                      重置密码
                    </button>
                  </td>
                </tr>
              )
            })}
            {users.length === 0 && (
              <tr>
                <td colSpan={6} className="py-12 text-center">
                  <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-full border border-[#3b82f6]/30 bg-[#3b82f6]/10">
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
                      <path d="M12 1.5a4.5 4.5 0 110 9 4.5 4.5 0 010-9" stroke="#60a5fa" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                      <path d="M3 21a9 9 0 0118 0" stroke="#60a5fa" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </div>
                  <div className="text-[13px] text-[#a1a1aa]">暂无用户</div>
                  <div className="mt-1 text-[11px] text-[#6f6f78]">用上方表单创建第一个用户。</div>
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
        </>
      )}

      {/* 重置密码（A4：Enter 直接提交） */}
      {resetTarget && (
        <Modal
          title={`重置密码 — ${resetTarget.username}`}
          onClose={() => setResetTarget(null)}
          footer={
            <>
              <button onClick={() => setResetTarget(null)} className="btn-dialog">
                取消
              </button>
              <button
                type="submit"
                form="reset-pwd-form"
                disabled={resetPwd.length < 6}
                className="btn-dialog btn-dialog-primary"
              >
                重置
              </button>
            </>
          }
        >
          <form
            id="reset-pwd-form"
            onSubmit={(e) => {
              e.preventDefault()
              resetPassword()
            }}
          >
            <label className="block">
              <span className="label mb-1.5">新密码（至少 6 位）</span>
              <input
                type="password"
                className="input"
                value={resetPwd}
                onChange={(e) => setResetPwd(e.target.value)}
                autoFocus
                minLength={6}
              />
            </label>
          </form>
        </Modal>
      )}

      {/* 禁用确认 */}
      {disableTarget && (
        <ConfirmDialog
          title="禁用用户"
          message={`禁用「${disableTarget.username}」后其将无法登录，已签发的登录态也会立即失效。确定禁用？`}
          confirmText="禁用"
          danger
          onConfirm={() => toggleActive(disableTarget)}
          onClose={() => setDisableTarget(null)}
        />
      )}
    </div>
  )
}
