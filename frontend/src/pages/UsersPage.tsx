import { useEffect, useState } from 'react'
import { getMe, usersApi } from '../api/client'
import { ConfirmDialog, Modal, Toggle } from '../components/ui'
import EmptyState from '../components/EmptyState'
import { LoadError, TableSkeleton } from '../components/Skeleton'
import { fmtTime } from '../lib/time'
import { toast } from '../lib/toast'
import type { User } from '../types'

export default function UsersPage() {
  const [users, setUsers] = useState<User[]>([])
  const [form, setForm] = useState({ username: '', password: '', is_admin: false })
  // 行内操作：重置密码 / 确认禁用
  const [resetTarget, setResetTarget] = useState<User | null>(null)
  const [resetPwd, setResetPwd] = useState('')
  const [disableTarget, setDisableTarget] = useState<User | null>(null)
  const me = getMe()
  /** D2：列表加载态 / 加载失败态 */
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')

  const load = async () => {
    setLoading(true)
    setLoadError('')
    try {
      setUsers(await usersApi.list())
    } catch (err: any) {
      setLoadError(err.message)
    } finally {
      setLoading(false)
    }
  }
  useEffect(() => {
    load()
  }, [])

  const create = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      await usersApi.create({
        username: form.username.trim(),
        password: form.password,
        is_admin: form.is_admin,
      })
      setForm({ username: '', password: '', is_admin: false })
      toast.success(`用户「${form.username.trim()}」创建成功`)
      load()
    } catch (err: any) {
      toast.error(err.message || '创建失败')
    }
  }

  const resetPassword = async () => {
    if (!resetTarget || resetPwd.length < 6) return
    try {
      await usersApi.patch(resetTarget.id, { password: resetPwd })
      toast.success(`已重置「${resetTarget.username}」的密码`)
      setResetTarget(null)
      setResetPwd('')
    } catch (err: any) {
      toast.error(err.message)
    }
  }

  const toggleAdmin = async (u: User) => {
    try {
      await usersApi.patch(u.id, { is_admin: !u.is_admin })
      toast.success(u.is_admin ? `已取消「${u.username}」的管理员` : `已设为「${u.username}」管理员`)
      load()
    } catch (err: any) {
      toast.error(err.message)
    }
  }

  const toggleActive = async (u: User) => {
    try {
      await usersApi.patch(u.id, { is_active: !u.is_active })
      setDisableTarget(null)
      toast.success(u.is_active ? `已禁用「${u.username}」，其登录将立即失效` : `已启用「${u.username}」`)
      load()
    } catch (err: any) {
      toast.error(err.message)
    }
  }

  return (
    <div className="mx-auto max-w-6xl p-6">
      {/* 页面标题区：标题 + 说明 */}
      <div className="page-head">
        <div>
          <h1 className="text-[20px] font-bold tracking-tight text-[var(--text)]">用户管理</h1>
          <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-[var(--text-3)]">
            管理员可创建用户、重置密码、调整角色与启停账号。普通用户登录后仅能看到自己创建的资源（数据源 / 流程 / API Key / 定时任务）。
          </p>
        </div>
      </div>

      {/* 新建用户：T2 控件（Toggle 管理员开关） */}
      <form onSubmit={create} className="card mb-5 grid items-center gap-3 rounded-[14px] p-4 sm:grid-cols-[1fr_1fr_auto_auto]">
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
        <span className="flex items-center gap-2 whitespace-nowrap text-[13px] text-[var(--text-2)]">
          <Toggle checked={form.is_admin} onChange={(v) => setForm({ ...form, is_admin: v })} title="设为管理员" />
          管理员
        </span>
        <button type="submit" className="btn btn-primary">
          创建用户
        </button>
      </form>

      {loading && users.length === 0 ? (
        <TableSkeleton rows={6} cols={6} />
      ) : loadError && users.length === 0 ? (
        <LoadError message={`用户列表加载失败：${loadError}`} onRetry={load} />
      ) : (
        <div className="card ds-fade-in overflow-x-auto rounded-[14px]">
          <table className="tbl">
            <thead>
              <tr>
                <th>ID</th>
                <th>用户名</th>
                <th>角色</th>
                <th>状态</th>
                <th>最后登录</th>
                <th>创建时间</th>
                <th className="text-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {users.map((u) => {
                const isSelf = me?.id === u.id
                return (
                  <tr key={u.id} className={isSelf ? 'group bg-[var(--bg2)]/60' : 'group odd:bg-white/[0.02]'}>
                    <td className="tnum font-mono text-[var(--text-3)]">#{u.id}</td>
                    <td className="font-medium text-[var(--text)]">
                      {u.username}
                      {isSelf && (
                        <span className="badge badge-blue ds-fade-in ml-2">我</span>
                      )}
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
                      <span
                        className="inline-flex items-center gap-2"
                        title={isSelf ? '不能禁用自己' : u.is_active ? '点击禁用' : '点击启用'}
                      >
                        <span className={isSelf ? 'pointer-events-none opacity-40' : ''}>
                          <Toggle checked={u.is_active} onChange={() => (u.is_active ? setDisableTarget(u) : toggleActive(u))} />
                        </span>
                        <span className="text-[11px] text-[var(--text-2)]">{u.is_active ? '启用' : '已禁用'}</span>
                      </span>
                    </td>
                    {/* W2 用户零登录追踪：未登录显示「—」（fmtTime 默认占位） */}
                    <td className="tnum text-[var(--text-2)]">{fmtTime(u.last_login_at)}</td>
                    <td className="text-[var(--text-2)]">{fmtTime(u.created_at, '-')}</td>
                    <td className="text-right">
                      <div className="flex justify-end opacity-0 transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100">
                        <button
                          onClick={() => {
                            setResetTarget(u)
                            setResetPwd('')
                          }}
                          className="btn btn-ghost px-2 py-1 text-[11px]"
                        >
                          重置密码
                        </button>
                      </div>
                    </td>
                  </tr>
                )
              })}
              {users.length === 0 && (
                <tr>
                  <td colSpan={7}>
                    <EmptyState
                      bare
                      compact
                      title="暂无用户"
                      description="管理员可创建用户并分配角色；普通用户仅能看到自己创建的资源。"
                      action={
                        <button
                          onClick={() => {
                            document.querySelector('form')?.scrollIntoView({ behavior: 'smooth', block: 'center' })
                            document.querySelector<HTMLInputElement>('form input')?.focus()
                          }}
                          className="btn btn-primary"
                        >
                          去创建用户
                        </button>
                      }
                    />
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {/* 重置密码 */}
      {resetTarget && (
        <Modal
          title={`重置密码 — ${resetTarget.username}`}
          onClose={() => setResetTarget(null)}
          footer={
            <>
              <button onClick={() => setResetTarget(null)} className="btn">
                取消
              </button>
              <button onClick={resetPassword} disabled={resetPwd.length < 6} className="btn btn-primary">
                重置
              </button>
            </>
          }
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
