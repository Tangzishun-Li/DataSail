import { useEffect, useMemo, useState } from 'react'
import { authApi, getMe, usersApi } from '../api/client'
import { ConfirmDialog, Modal, Segmented, Toggle } from '../components/ui'
import EmptyState from '../components/EmptyState'
import { LoadError, TableSkeleton } from '../components/Skeleton'
import { copyText } from '../lib/clipboard'
import { fmtRelative, fmtTime } from '../lib/time'
import { StaggerRows } from '../lib/motion'
import { passwordRuleText, validatePasswordPolicy } from '../lib/passwordPolicy'
import { toast } from '../lib/toast'
import type { BatchImportResult, PasswordPolicy, User, UserAssetCounts } from '../types'

/* ---------- Run22-D 表头排序（纯前端，仿 Run20-F MonitorPage SortKey/SortDir + Run21-A ResultTable 三态循环） ---------- */
type UserSortKey = 'id' | 'username' | 'is_admin' | 'is_active' | 'last_login_at' | 'created_at'
type UserSortDir = 'asc' | 'desc'

/** 排序列取值：数值列返回 number（布尔转 0/1）、时间列返回 ISO 串或 null（空值恒排最后） */
const sortValue = (u: User, key: UserSortKey): string | number | null => {
  switch (key) {
    case 'id':
      return u.id
    case 'username':
      return u.username
    case 'is_admin':
      return u.is_admin ? 1 : 0
    case 'is_active':
      return u.is_active ? 1 : 0
    case 'last_login_at':
      return u.last_login_at ?? null
    case 'created_at':
      return u.created_at ?? null
  }
}

/** 可排序表头：点击 升序→降序→取消 循环（null=未排序）；当前列 ▲/▼ 指示 + aria-label 供冒烟断言 */
function SortHeader({
  col,
  label,
  sort,
  onToggle,
  testId,
}: {
  col: UserSortKey
  label: string
  sort: { key: UserSortKey; dir: UserSortDir } | null
  onToggle: (c: UserSortKey) => void
  testId?: string
}) {
  const active = sort?.key === col
  const dir = active ? sort!.dir : null
  const sortLabel = active ? `，当前${dir === 'asc' ? '升序' : '降序'}` : ''
  const sortTitle = !active
    ? `按${label}排序`
    : dir === 'asc'
      ? `按${label}排序（当前升序，再次点击降序）`
      : `按${label}排序（当前降序，再次点击取消）`
  return (
    <th data-testid={testId}>
      <button
        type="button"
        onClick={() => onToggle(col)}
        aria-label={`按${label}排序${sortLabel}`}
        title={sortTitle}
        className={`flex w-full cursor-pointer select-none items-center gap-1 transition-colors ${
          active ? 'text-[var(--text-2)]' : 'hover:text-[var(--text-2)]'
        }`}
      >
        {label}
        {active && (
          <span
            aria-label={`排序指示：按${label}${dir === 'asc' ? '升序' : '降序'}`}
            className="text-[9px] leading-none text-[var(--accent)]"
          >
            {dir === 'asc' ? '▲' : '▼'}
          </span>
        )}
      </button>
    </th>
  )
}

/* Run23-D 多选：行首复选框（遵循全站「无原生 checkbox」约定，与 SchedulesPage K3 同款设计令牌自绘） */
function RowCheck({ checked, onChange, title, testId }: { checked: boolean; onChange: () => void; title?: string; testId?: string }) {
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={checked}
      aria-label={title}
      title={title}
      data-testid={testId}
      onClick={(e) => {
        e.stopPropagation()
        onChange()
      }}
      className={`flex h-[16px] w-[16px] shrink-0 items-center justify-center rounded-[5px] border transition-all duration-150 ${
        checked
          ? 'border-[var(--accent)] bg-[var(--accent)] shadow-[0_0_8px_color-mix(in_srgb,var(--accent)_40%,transparent)]'
          : 'border-[var(--border-strong)] bg-transparent hover:border-[var(--accent)]'
      }`}
    >
      {checked && (
        <svg width="10" height="10" viewBox="0 0 16 16" fill="none" stroke="white" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
          <path d="M3 8.5l3.2 3.2L13 4.5" />
        </svg>
      )}
    </button>
  )
}

export default function UsersPage() {
  const [users, setUsers] = useState<User[]>([])
  const [form, setForm] = useState({ username: '', password: '', is_admin: false })
  /** Run46-D：密码复杂度策略（/auth/me 回显；建号/重置表单按当前生效策略动态提示与拦截） */
  const [passwordPolicy, setPasswordPolicy] = useState<PasswordPolicy>({
    password_min_length: 8,
    password_require_complex: false,
  })
  /** Run46-D：建号密码即时校验（红字提示；不满足策略禁用提交） */
  const createPwdError = form.password ? validatePasswordPolicy(passwordPolicy, form.password) : null
  // 行内操作：重置密码 / 确认禁用
  const [resetTarget, setResetTarget] = useState<User | null>(null)
  const [resetPwd, setResetPwd] = useState('')
  /** Run46-D：重置密码即时校验（弹窗内红字提示；不满足策略禁用重置按钮） */
  const resetPwdError = resetPwd ? validatePasswordPolicy(passwordPolicy, resetPwd) : null
  const [disableTarget, setDisableTarget] = useState<User | null>(null)
  /** Run30-A 行内删除：确认弹窗目标（级联后果说明后二次确认） */
  const [deleteTarget, setDeleteTarget] = useState<User | null>(null)
  /** Run36-A 行内强制下线：确认弹窗目标（踢掉目标用户全部登录会话） */
  const [revokeTarget, setRevokeTarget] = useState<User | null>(null)
  /** Run42-A 行内重置两步验证：确认弹窗目标 + 二次确认输入（清除 TOTP + 清空会话） */
  const [reset2faTarget, setReset2faTarget] = useState<User | null>(null)
  const [reset2faConfirm, setReset2faConfirm] = useState('')
  /** Run50-C 资产移交：弹窗目标（源用户）/ 目标用户 id / 资产计数预览 / 请求中 */
  const [transferSource, setTransferSource] = useState<User | null>(null)
  const [transferTargetId, setTransferTargetId] = useState<number | ''>('')
  const [transferCounts, setTransferCounts] = useState<UserAssetCounts | null>(null)
  const [transferBusy, setTransferBusy] = useState(false)
  /** Run23-D 批量启停：多选集合 / 批量请求中 / 批量禁用确认弹窗 */
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [batchBusy, setBatchBusy] = useState(false)
  const [batchDisableOpen, setBatchDisableOpen] = useState(false)
  /** Run46-B 导出 CSV：请求中禁用「导出 CSV」按钮防重复点击 */
  const [exporting, setExporting] = useState(false)
  const me = getMe()
  /** D2：列表加载态 / 加载失败态 */
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  /** F1：用户名/昵称搜索——≥1 字符即前端过滤（username+nickname 子串匹配，大小写不敏感），Esc 清空 */
  const [query, setQuery] = useState('')
  /** Run24-E 维度筛选：角色（全部/管理员/普通用户）× 状态（全部/启用/停用）——纯前端，与搜索 AND 叠加 */
  type RoleFilter = 'all' | 'admin' | 'user'
  type StatusFilter = 'all' | 'active' | 'disabled'
  const [roleFilter, setRoleFilter] = useState<RoleFilter>('all')
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  /** 是否处于检索/筛选态（空态「无匹配用户」提示与清除按钮的判断依据） */
  const filtering = query.trim() !== '' || roleFilter !== 'all' || statusFilter !== 'all'
  /** 清除搜索与全部筛选（Run24-E 空态「清除搜索和筛选」按钮用） */
  const clearFilter = () => {
    setQuery('')
    setRoleFilter('all')
    setStatusFilter('all')
  }
  /** filtered 链：query 搜索 → 角色 → 状态（AND 叠加），再进排序 */
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return users.filter((u) => {
      if (q && !(u.username.toLowerCase().includes(q) || (u.nickname ?? '').toLowerCase().includes(q))) return false
      if (roleFilter === 'admin' && !u.is_admin) return false
      if (roleFilter === 'user' && u.is_admin) return false
      if (statusFilter === 'active' && !u.is_active) return false
      if (statusFilter === 'disabled' && u.is_active) return false
      return true
    })
  }, [users, query, roleFilter, statusFilter])

  /** Run22-D 表头排序：点击循环 升序→降序→取消（null=未排序），纯前端不动后端 */
  const [sort, setSort] = useState<{ key: UserSortKey; dir: UserSortDir } | null>(null)
  const onSortToggle = (key: UserSortKey) => {
    setSort((s) => {
      if (!s || s.key !== key) return { key, dir: 'asc' }
      if (s.dir === 'asc') return { key, dir: 'desc' }
      return null
    })
  }
  /* 排序派生行：副本排序不改原始 rows（Array.sort 稳定 → 等值保持原序）；数值按数值比、
   * 字符串 localeCompare('zh-CN')（ISO 时间串按字符串比即时间序）、空值恒排最后。 */
  const sortedRows = useMemo(() => {
    if (!sort) return filtered
    const { key, dir } = sort
    const sign = dir === 'asc' ? 1 : -1
    return [...filtered].sort((a, b) => {
      const va = sortValue(a, key)
      const vb = sortValue(b, key)
      const aEmpty = va === null || va === undefined
      const bEmpty = vb === null || vb === undefined
      if (aEmpty && bEmpty) return 0
      if (aEmpty) return 1
      if (bEmpty) return -1
      const cmp =
        typeof va === 'number' && typeof vb === 'number'
          ? va - vb
          : String(va).localeCompare(String(vb), 'zh-CN')
      return cmp * sign
    })
  }, [filtered, sort])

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

  /** Run46-D：加载当前生效密码策略（/auth/me 回显；管理员同样可读） */
  useEffect(() => {
    let cancelled = false
    authApi
      .me()
      .then((u) => {
        if (cancelled) return
        setPasswordPolicy({
          password_min_length: u.password_min_length,
          password_require_complex: u.password_require_complex === true,
        })
      })
      .catch(() => {
        // 策略加载失败不阻断页面：表单仍可用（按默认 8 位提示），后端最终裁决
      })
    return () => {
      cancelled = true
    }
  }, [])

  const create = async (e: React.FormEvent) => {
    e.preventDefault()
    // Run46-D：前端先按当前生效策略拦截（与后端 422 detail 同口径，后端为最终裁决）
    const policyErr = validatePasswordPolicy(passwordPolicy, form.password)
    if (policyErr) {
      toast.error(policyErr)
      return
    }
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
    if (!resetTarget) return
    // Run46-D：重置密码同样受当前生效策略约束（与后端 422 同口径）
    const policyErr = validatePasswordPolicy(passwordPolicy, resetPwd)
    if (policyErr) {
      toast.error(policyErr)
      return
    }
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

  /** Run23-D 多选：全选本页（当前过滤+排序视图） ↔ 清空 */
  const allSelected = sortedRows.length > 0 && selected.size === sortedRows.length
  const toggleAll = () => setSelected(allSelected ? new Set() : new Set(sortedRows.map((u) => u.id)))
  const toggleOne = (id: number) =>
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  /** 防自锁提示：选中集合含当前管理员自己 → 批量禁用按钮置灰并说明原因 */
  const selectedHasSelf = me != null && [...selected].some((id) => id === me.id)

  /** Run30-A 删除可用性：自己与「最后一名管理员」不可删（按钮直接不渲染，后端 400 兜底）。 */
  const adminCount = users.filter((u) => u.is_admin).length
  const canDeleteUser = (u: User) => u.id !== me?.id && !(u.is_admin && adminCount <= 1)

  /** Run30-A 删除用户：级联其流程/数据源/API Key/定时任务/分享/测试用例，运行历史与审计保留 */
  const deleteUser = async () => {
    if (!deleteTarget) return
    try {
      await usersApi.remove(deleteTarget.id)
      toast.success(`已删除用户「${deleteTarget.username}」及其关联资源`)
      setSelected((prev) => {
        const next = new Set(prev)
        next.delete(deleteTarget.id)
        return next
      })
      setDeleteTarget(null)
      load()
    } catch (err: any) {
      toast.error(err.message || '删除失败')
    }
  }

  /** Run36-A 强制下线：token_version+1，目标用户全部已签发 token 立即失效（含未过期） */
  const revokeSessions = async () => {
    if (!revokeTarget) return
    try {
      await usersApi.revokeSessions(revokeTarget.id)
      toast.success(`已将「${revokeTarget.username}」强制下线，其全部登录会话已失效`)
      setRevokeTarget(null)
      load()
    } catch (err: any) {
      toast.error(err.message || '强制下线失败')
    }
  }

  /** Run42-A 重置两步验证：清除 TOTP + 清空全部会话（幂等，恢复单步登录），输入用户名二次确认 */
  const reset2fa = async () => {
    if (!reset2faTarget || reset2faConfirm !== reset2faTarget.username) return
    try {
      const r = await usersApi.reset2fa(reset2faTarget.id)
      toast.success(
        r.was_enabled
          ? `已重置「${reset2faTarget.username}」的两步验证，其全部登录会话已下线`
          : `「${reset2faTarget.username}」原本未开启两步验证，已确认无 2FA 残留`
      )
      setReset2faTarget(null)
      setReset2faConfirm('')
      load()
    } catch (err: any) {
      toast.error(err.message || '重置两步验证失败')
    }
  }

  /** Run50-C 资产移交：打开弹窗即拉取源用户可移交资产计数预览（与移交响应同口径） */
  const openTransfer = async (u: User) => {
    setTransferSource(u)
    setTransferTargetId('')
    setTransferCounts(null)
    try {
      const r = await usersApi.assets(u.id)
      setTransferCounts(r.counts)
    } catch (err: any) {
      toast.error(err.message || '资产计数加载失败')
    }
  }

  /** Run50-C 执行移交：目标用户下拉选择 + 计数预览二次确认后提交，成功 toast + 刷新列表 */
  const doTransfer = async () => {
    if (!transferSource || transferTargetId === '' || transferBusy) return
    setTransferBusy(true)
    try {
      const r = await usersApi.transfer(transferSource.id, Number(transferTargetId))
      const c = r.counts
      const parts = [
        c.flows > 0 ? `流程 ${c.flows}` : '',
        c.datasources > 0 ? `数据源 ${c.datasources}` : '',
        c.keys > 0 ? `Key ${c.keys}` : '',
        c.schedules > 0 ? `调度 ${c.schedules}` : '',
        c.webhooks > 0 ? `Webhook ${c.webhooks}` : '',
        c.shares > 0 ? `分享 ${c.shares}` : '',
        c.testcases > 0 ? `用例 ${c.testcases}` : '',
        c.files > 0 ? `文件 ${c.files}` : '',
      ].filter(Boolean)
      const targetName = users.find((x) => x.id === Number(transferTargetId))?.username ?? String(transferTargetId)
      if (parts.length === 0) {
        toast.success(`「${transferSource.username}」无可移交资产，已确认（0 项）`)
      } else {
        toast.success(`已将「${transferSource.username}」的 ${parts.join('、')} 移交给「${targetName}」`, 6000)
      }
      setTransferSource(null)
      setTransferTargetId('')
      setTransferCounts(null)
      load()
    } catch (err: any) {
      toast.error(err.message || '移交失败')
    } finally {
      setTransferBusy(false)
    }
  }

  /** 批量禁用/启用：一次请求提交全部 id，后端逐条校验返回 {updated, skipped}（防自锁后端兜底） */
  const batchSetActive = async (enable: boolean) => {
    if (batchBusy) return
    setBatchBusy(true)
    setBatchDisableOpen(false)
    const ids = [...selected]
    try {
      const r = enable ? await usersApi.batchEnable(ids) : await usersApi.batchDisable(ids)
      const verb = enable ? '启用' : '禁用'
      const skipNote =
        r.skipped.length > 0
          ? `，跳过 ${r.skipped.length} 个（${r.skipped.map((s) => `#${s.id} ${s.reason}`).join('、')}）`
          : ''
      if (r.updated > 0) toast.success(`已批量${verb} ${r.updated} 个用户${skipNote}`)
      else toast.error(`未${verb}任何用户${skipNote}`)
    } catch (err: any) {
      toast.error(err.message || '批量操作失败')
    } finally {
      setBatchBusy(false)
      setSelected(new Set())
      load()
    }
  }

  /* ---------- Run43-D 批量导入（CSV 建号 + 一次性密码回显） ---------- */
  const [importOpen, setImportOpen] = useState(false)
  const [importText, setImportText] = useState('')
  const [importBusy, setImportBusy] = useState(false)
  /** 最近一次导入结果：明文密码仅保存在本 state（组件内存），关闭弹窗即丢弃，不再显示 */
  const [importResult, setImportResult] = useState<BatchImportResult | null>(null)

  /** CSV 行（每行一条：用户名,昵称,是否管理员；容忍空行与中文逗号） */
  interface ImportRow {
    username: string
    nickname: string
    is_admin: boolean
  }

  const parseCsv = (text: string): ImportRow[] =>
    text
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter((l) => l !== '')
      .map((line) => {
        const [u, n, a] = line.split(/[,，]/).map((s) => s.trim())
        return {
          username: u ?? '',
          nickname: n ?? '',
          is_admin: ['1', 'true', 'yes', '是'].includes((a ?? '').toLowerCase()),
        }
      })

  /** 前端预览校验（与后端 batch-import 同款规则的子集；后端为准，此处仅用于逐行高亮） */
  const rowError = (r: ImportRow): string => {
    if (!r.username) return '用户名不能为空'
    if (r.username.length > 64) return '用户名过长（最多 64 字符）'
    if (r.nickname.length > 64) return '昵称过长（最多 64 字符）'
    return ''
  }

  const importRows = useMemo(() => parseCsv(importText), [importText])
  const importValidCount = importRows.filter((r) => !rowError(r)).length

  const doBatchImport = async () => {
    if (importBusy || importValidCount === 0) return
    setImportBusy(true)
    try {
      const res = await usersApi.batchImport(
        importRows.map((r) => ({ username: r.username, nickname: r.nickname, is_admin: r.is_admin }))
      )
      setImportResult(res)
      setImportOpen(false)
      setImportText('')
      const failNote =
        res.errors.length > 0
          ? `，失败 ${res.errors.length} 行：${res.errors.map((e) => `第${e.row}行 ${e.reason}`).join('；')}`
          : ''
      if (res.created.length > 0) toast.success(`批量导入成功 ${res.created.length} 个用户${failNote}`, 6000)
      else toast.error(`批量导入未创建任何用户${failNote}`, 6000)
      load()
    } catch (err: any) {
      toast.error(err.message || '批量导入失败')
    } finally {
      setImportBusy(false)
    }
  }

  const copyImportPwd = async (u: { username: string; password: string }) => {
    if (await copyText(u.password)) toast.success(`已复制「${u.username}」的初始密码`)
    else toast.error('复制失败，请手动选择复制')
  }

  /** Run46-B 导出 CSV：沿用当前筛选态（搜索词/角色/状态），blob + a[download] 触发下载；
   *  导出中禁用按钮防重复点击；失败 toast。 */
  const exportCsv = async () => {
    if (exporting) return
    setExporting(true)
    try {
      const res = await usersApi.exportCsv({
        keyword: query.trim() || undefined,
        role: roleFilter === 'all' ? undefined : roleFilter,
        status: statusFilter === 'all' ? undefined : statusFilter,
      })
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      const now = new Date()
      const pad = (n: number) => String(n).padStart(2, '0')
      a.download = `users_${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}.csv`
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
    } catch (err: any) {
      toast.error(err.message || '导出失败')
    } finally {
      setExporting(false)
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
        {/* Run46-B 导出 CSV 入口：沿用当前筛选态导出，导出中禁用防重复点击（页面本就仅管理员可访问） */}
        {me?.is_admin && (
          <button
            onClick={exportCsv}
            disabled={exporting}
            className="btn px-4"
            title="导出当前筛选条件下的用户列表为 CSV（UTF-8 BOM，Excel 可直接打开）"
            data-testid="btn-export-csv"
          >
            {exporting ? '导出中…' : '导出 CSV'}
          </button>
        )}
        {/* Run43-D 批量导入入口（页面本就仅管理员可访问；此处按角色再兜一道） */}
        {me?.is_admin && (
          <button
            onClick={() => setImportOpen(true)}
            className="btn px-4"
            title="粘贴 CSV 批量创建用户（密码由系统生成，导入后一次性展示）"
            data-testid="btn-batch-import"
          >
            批量导入
          </button>
        )}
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
        {/* Run46-D：建号密码按当前生效策略动态提示 + 即时红字校验（不满足禁用提交） */}
        <div>
          <input
            className="input"
            type="password"
            placeholder={`初始密码（${passwordRuleText(passwordPolicy)}）`}
            value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })}
            required
            minLength={6}
            data-testid="run46d-create-password"
          />
          {createPwdError && (
            <div className="mt-1 text-xs text-red-400" role="alert" data-testid="run46d-create-password-error">
              {createPwdError}
            </div>
          )}
        </div>
        <span className="flex items-center gap-2 whitespace-nowrap text-[13px] text-[var(--text-2)]">
          <Toggle checked={form.is_admin} onChange={(v) => setForm({ ...form, is_admin: v })} title="设为管理员" />
          管理员
        </span>
        <button type="submit" className="btn btn-primary" disabled={!!createPwdError} data-testid="run46d-create-submit">
          创建用户
        </button>
      </form>

      {loading && users.length === 0 ? (
        <TableSkeleton rows={6} cols={6} />
      ) : loadError && users.length === 0 ? (
        <LoadError message={`用户列表加载失败：${loadError}`} onRetry={load} />
      ) : (
        <>
          {/* Run24-E 维度筛选：角色 + 状态（Segmented 与 Run23-A 同款）；搜索/筛选/排序/批量启停叠加共存 */}
          {users.length > 0 && (
            <div className="mb-3 flex flex-wrap items-center gap-3">
              <Segmented<RoleFilter>
                value={roleFilter}
                onChange={setRoleFilter}
                testIdPrefix="user-role"
                options={[
                  { value: 'all', label: '全部' },
                  { value: 'admin', label: '管理员' },
                  { value: 'user', label: '普通用户' },
                ]}
              />
              <Segmented<StatusFilter>
                value={statusFilter}
                onChange={setStatusFilter}
                testIdPrefix="user-status"
                options={[
                  { value: 'all', label: '全部' },
                  { value: 'active', label: '启用' },
                  { value: 'disabled', label: '停用' },
                ]}
              />
              <div className="relative ml-auto">
                <svg
                  className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
                  width="12"
                  height="12"
                  viewBox="0 0 16 16"
                  fill="none"
                >
                  <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.5" />
                  <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
                <input
                  className={`input w-64 pl-7 ${query ? 'pr-7' : ''}`}
                  placeholder="搜索用户名 / 昵称"
                  aria-label="搜索用户名 / 昵称"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Escape') setQuery('')
                  }}
                />
                {query && (
                  <button
                    type="button"
                    onClick={() => setQuery('')}
                    title="清空搜索"
                    aria-label="清空搜索"
                    className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                  >
                    <svg width="9" height="9" viewBox="0 0 9 9" fill="none">
                      <path d="M2 2L7 7M7 2L2 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                    </svg>
                  </button>
                )}
              </div>
            </div>
          )}
          <div className="card ds-fade-in overflow-x-auto rounded-[14px]">
            {/* Run23-D 批量工具栏：选中后出现（含自己时禁用按钮置灰，空选择时不渲染即天然禁用） */}
            {selected.size > 0 && (
              <div
                data-testid="batch-toolbar"
                className="flex flex-wrap items-center gap-2 border-b border-[var(--border)] px-4 py-2.5"
              >
                <span className="text-[12px] text-[var(--text-2)]">
                  已选 <span className="tnum font-medium text-[var(--text)]">{selected.size}</span> 项
                </span>
                {/* Run24-E：当前筛选范围内可操作数（全选/批量动作的作用域提示） */}
                <span className="text-[12px] text-[var(--text-3)]" data-testid="batch-scope-count">
                  当前筛选范围内 {sortedRows.length} 个用户
                </span>
                <button
                  onClick={() => setBatchDisableOpen(true)}
                  disabled={batchBusy || selectedHasSelf}
                  className="btn btn-danger px-2 py-1 text-[11px]"
                  title={
                    selectedHasSelf
                      ? '选中的账号包含你自己，不能禁用自己'
                      : '对选中的用户批量禁用，禁用后其登录立即失效'
                  }
                  data-testid="btn-batch-disable"
                >
                  批量禁用
                </button>
                <button
                  onClick={() => batchSetActive(true)}
                  disabled={batchBusy}
                  className="btn btn-ok px-2 py-1 text-[11px]"
                  title="对选中的用户批量启用，恢复其登录权限"
                  data-testid="btn-batch-enable"
                >
                  批量启用
                </button>
                <button
                  onClick={() => setSelected(new Set())}
                  disabled={batchBusy}
                  className="btn btn-ghost ml-auto px-2 py-1 text-[11px]"
                >
                  取消选择
                </button>
              </div>
            )}
            <table className="tbl">
              <thead>
                <tr>
                  <th className="w-10">
                    <RowCheck
                      checked={allSelected}
                      onChange={toggleAll}
                      title={allSelected ? '取消全选' : '全选本页'}
                      testId="user-check-all"
                    />
                  </th>
                  <SortHeader col="id" label="ID" sort={sort} onToggle={onSortToggle} />
                  <SortHeader col="username" label="用户名" sort={sort} onToggle={onSortToggle} />
                  <SortHeader col="is_admin" label="角色" sort={sort} onToggle={onSortToggle} />
                  <SortHeader col="is_active" label="状态" sort={sort} onToggle={onSortToggle} />
                  <SortHeader col="last_login_at" label="最近登录" sort={sort} onToggle={onSortToggle} testId="run29c-sort-last-login" />
                  <SortHeader col="created_at" label="创建时间" sort={sort} onToggle={onSortToggle} />
                  <th className="text-right">操作</th>
                </tr>
              </thead>
              <tbody key={sortedRows.map((u) => u.id).join(',')}>
                {/* Run33-F T3 行级联入场：key 随过滤结果变化，筛选/搜索后整组行重挂载重播 */}
                <StaggerRows base={40}>
                {sortedRows.map((u) => {
                const isSelf = me?.id === u.id
                return (
                  <tr key={u.id} className={isSelf ? 'group bg-[var(--bg2)]/60' : 'group odd:bg-white/[0.02]'}>
                    <td>
                      <RowCheck
                        checked={selected.has(u.id)}
                        onChange={() => toggleOne(u.id)}
                        title={selected.has(u.id) ? `取消选择「${u.username}」` : `选择「${u.username}」`}
                        testId={`user-check-${u.id}`}
                      />
                    </td>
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
                        {/* Run42-A / Run45-D 两步验证徽标：双态展示（已开启=蓝 / 未开启=灰），
                            管理员据此识别可重置对象与策略覆盖缺口 */}
                        <span
                          className={`badge ${u.totp_enabled ? 'badge-blue' : 'opacity-60'}`}
                          data-testid={`user-2fa-${u.id}`}
                          title={u.totp_enabled ? '已开启两步验证' : '未开启两步验证'}
                        >
                          {u.totp_enabled ? '2FA 已开启' : '2FA 未开启'}
                        </span>
                      </span>
                    </td>
                    {/* Run29-C 最近登录：相对时间（title 悬浮完整绝对时间）；从未登录灰色「从未登录」（空值排序列恒垫底，Run22-D 既有语义）
                        Run30-D 时间下方小字显示登录来源 IP（NULL 显示「—」），管理员可识别异地/异常登录 */}
                    <td data-testid={`run29c-last-login-${u.id}`} className="tnum text-[var(--text-2)]">
                      {u.last_login_at ? (
                        <span title={fmtTime(u.last_login_at)} className="cursor-help">
                          {fmtRelative(u.last_login_at)}
                        </span>
                      ) : (
                        <span className="text-[var(--text-3)]">从未登录</span>
                      )}
                      <div
                        data-testid={`run30d-last-login-ip-${u.id}`}
                        className="mt-0.5 text-[11px] text-[var(--text-3)]"
                        title={u.last_login_ip ? `登录来源 IP：${u.last_login_ip}` : '从未记录登录 IP'}
                      >
                        {u.last_login_ip || '—'}
                      </div>
                    </td>
                    <td className="text-[var(--text-2)]">{fmtTime(u.created_at, '-')}</td>
                    <td className="text-right">
                      <div className="flex justify-end gap-1 opacity-0 transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100">
                        {/* Run36-A 强制下线：踢掉该用户全部登录会话（旧 token 立即 401，重新登录恢复） */}
                        <button
                          onClick={() => setRevokeTarget(u)}
                          className="btn btn-ghost px-2 py-1 text-[11px]"
                          data-testid={`btn-revoke-${u.id}`}
                          title="强制下线该用户的全部登录会话（其已签发的 token 立即失效）"
                        >
                          强制下线
                        </button>
                        <button
                          onClick={() => {
                            setResetTarget(u)
                            setResetPwd('')
                          }}
                          className="btn btn-ghost px-2 py-1 text-[11px]"
                        >
                          重置密码
                        </button>
                        {/* Run50-C 移交资产：把该用户全部资产转给目标用户（离职/换人交接，仅管理员页面） */}
                        <button
                          onClick={() => openTransfer(u)}
                          className="btn btn-ghost px-2 py-1 text-[11px]"
                          data-testid={`btn-transfer-${u.id}`}
                          title={`把「${u.username}」的流程/数据源/API Key/调度/分享等全部资产移交给另一用户（离职/换人交接）`}
                        >
                          移交资产
                        </button>
                        {/* Run42-A 重置两步验证：清除 TOTP + 清空会话（仅已开启 2FA 的用户渲染） */}
                        {u.totp_enabled && (
                          <button
                            onClick={() => {
                              setReset2faTarget(u)
                              setReset2faConfirm('')
                            }}
                            className="btn btn-ghost px-2 py-1 text-[11px]"
                            data-testid={`btn-reset-2fa-${u.id}`}
                            title="清除该用户的两步验证并下线其全部登录会话（用户丢失验证器设备时恢复登录）"
                          >
                            重置两步验证
                          </button>
                        )}
                        {/* Run30-A 删除：自己与最后管理员行不渲染（后端 400 兜底）；danger 色 + 级联确认弹窗 */}
                        {canDeleteUser(u) && (
                          <button
                            onClick={() => setDeleteTarget(u)}
                            className="btn btn-danger px-2 py-1 text-[11px]"
                            data-testid={`btn-delete-user-${u.id}`}
                            title="删除用户及其全部关联资源（不可恢复）"
                          >
                            删除
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                )
              })}
              </StaggerRows>
              {users.length === 0 && (
                <tr>
                  <td colSpan={8}>
                    <EmptyState
                      bare
                      compact
                      dataTestId="users-empty"
                      title="暂无用户"
                      description="管理员可创建用户并分配角色；普通用户仅能看到自己创建的资源。"
                      action={
                        <button
                          onClick={() => {
                            document.querySelector('form')?.scrollIntoView({ behavior: 'smooth', block: 'center' })
                            document.querySelector<HTMLInputElement>('form input')?.focus()
                          }}
                          className="btn btn-primary"
                          data-testid="btn-create-user"
                        >
                          去创建用户
                        </button>
                      }
                    />
                  </td>
                </tr>
              )}
              {/* Run24-E：检索/筛选无匹配 → 「无匹配用户」+ 一键清除（区别于「暂无用户」全局空态；仅当确实有用户但被筛空时显示） */}
              {filtered.length === 0 && filtering && users.length > 0 && (
                <tr>
                  <td colSpan={8}>
                    <EmptyState
                      bare
                      compact
                      dataTestId="users-empty-filtered"
                      title="没有匹配的用户"
                      description={`${
                        query.trim()
                          ? `没有用户名或昵称匹配「${query.trim()}」的用户`
                          : '当前筛选条件下没有用户'
                      }${
                        roleFilter !== 'all' || statusFilter !== 'all'
                          ? `（筛选：${
                              roleFilter === 'admin' ? '管理员' : roleFilter === 'user' ? '普通用户' : '全部角色'
                            }、${
                              statusFilter === 'active' ? '启用' : statusFilter === 'disabled' ? '停用' : '全部状态'
                            }）`
                          : ''
                      }，换个关键词或筛选条件试试。`}
                      action={
                        <button onClick={clearFilter} className="btn btn-primary" data-testid="btn-clear-filter">
                          清除搜索和筛选
                        </button>
                      }
                    />
                  </td>
                </tr>
              )}
            </tbody>
          </table>
          </div>
        </>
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
              {/* Run46-D：重置密码同样按当前生效策略即时校验（不满足禁用重置） */}
              <button
                onClick={resetPassword}
                disabled={!!resetPwdError}
                className="btn btn-primary"
                data-testid="run46d-reset-submit"
              >
                重置
              </button>
            </>
          }
        >
          <label className="block">
            {/* Run46-D：规则提示随当前生效策略动态渲染 */}
            <span className="label mb-1.5">新密码（{passwordRuleText(passwordPolicy)}）</span>
            <input
              type="password"
              className="input"
              value={resetPwd}
              onChange={(e) => setResetPwd(e.target.value)}
              autoFocus
              minLength={6}
              data-testid="run46d-reset-password"
            />
          </label>
          {resetPwdError && (
            <div className="mt-1.5 text-xs text-red-400" role="alert" data-testid="run46d-reset-password-error">
              {resetPwdError}
            </div>
          )}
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

      {/* Run23-D 批量禁用确认 */}
      {batchDisableOpen && (
        <ConfirmDialog
          title="批量禁用用户"
          message={`确定禁用选中的 ${selected.size} 个用户？禁用后其将无法登录，已签发的登录态也会立即失效。`}
          confirmText={`禁用 ${selected.size} 个`}
          danger
          onConfirm={() => batchSetActive(false)}
          onClose={() => setBatchDisableOpen(false)}
        />
      )}

      {/* Run30-A 删除确认：明示级联后果（不可恢复），复用防自锁确认弹窗模式 */}
      {deleteTarget && (
        <ConfirmDialog
          title="删除用户"
          message={`删除「${deleteTarget.username}」后不可恢复：其拥有的流程、数据源、API Key、定时任务、分享与测试用例将一并删除；运行历史与审计日志会保留。确定删除？`}
          confirmText="删除"
          danger
          onConfirm={deleteUser}
          onClose={() => setDeleteTarget(null)}
        />
      )}

      {/* Run36-A 强制下线确认：明示影响范围（全部会话立即失效，需重新登录） */}
      {revokeTarget && (
        <ConfirmDialog
          title="强制下线"
          message={`强制下线「${revokeTarget.username}」后，其全部已登录会话将立即失效（已签发的登录态即使未过期也会被拒绝），需要重新登录。确定强制下线？`}
          confirmText="强制下线"
          danger
          onConfirm={revokeSessions}
          onClose={() => setRevokeTarget(null)}
        />
      )}

      {/* Run42-A 重置两步验证确认：输入目标用户名二次确认（安全敏感操作，防误触/防越权他人账号） */}
      {reset2faTarget && (
        <Modal
          title={`重置两步验证 — ${reset2faTarget.username}`}
          onClose={() => {
            setReset2faTarget(null)
            setReset2faConfirm('')
          }}
          footer={
            <>
              <button
                onClick={() => {
                  setReset2faTarget(null)
                  setReset2faConfirm('')
                }}
                className="btn"
              >
                取消
              </button>
              <button
                onClick={reset2fa}
                disabled={reset2faConfirm !== reset2faTarget.username}
                className="btn btn-danger"
                data-testid="btn-reset-2fa-confirm"
              >
                重置两步验证
              </button>
            </>
          }
        >
          <p className="mb-2 text-[12px] leading-relaxed text-[var(--text-2)]">
            将清除「{reset2faTarget.username}」的两步验证并下线其全部登录会话：该用户下次登录不再要求验证码（建议尽快重新绑定），已签发的登录态立即失效。此操作立即生效。
          </p>
          <label className="block">
            <span className="label mb-1.5">输入目标用户名以确认</span>
            <input
              className="input"
              value={reset2faConfirm}
              onChange={(e) => setReset2faConfirm(e.target.value)}
              data-testid="reset-2fa-confirm-input"
              autoFocus
              placeholder={reset2faTarget.username}
            />
          </label>
        </Modal>
      )}

      {/* Run50-C 资产移交弹窗：目标用户下拉 + 资产计数预览 + 二次确认文案（离职/换人交接） */}
      {transferSource && (
        <Modal
          title={`移交资产 — ${transferSource.username}`}
          onClose={() => {
            if (transferBusy) return
            setTransferSource(null)
            setTransferTargetId('')
            setTransferCounts(null)
          }}
          width={520}
          footer={
            <>
              <button
                onClick={() => {
                  setTransferSource(null)
                  setTransferTargetId('')
                  setTransferCounts(null)
                }}
                className="btn"
                disabled={transferBusy}
              >
                取消
              </button>
              <button
                onClick={doTransfer}
                disabled={transferBusy || transferTargetId === ''}
                className="btn btn-danger"
                data-testid="btn-transfer-confirm"
              >
                {transferBusy ? '移交中…' : '确认移交'}
              </button>
            </>
          }
        >
          <p className="mb-2 text-[12px] leading-relaxed text-[var(--text-2)]">
            将把「{transferSource.username}」的全部资产移交给目标用户（离职/换人交接）：
            流程（含测试用例 / Webhook / 调度）、数据源、API Key、文件与分享。仅变更归属，
            调度触发计划与 Key 绑定保持不变；移交后源用户将无法再访问这些资源。
          </p>
          <label className="block">
            <span className="label mb-1.5">目标用户（启用中）</span>
            <select
              className="input w-full"
              value={transferTargetId}
              onChange={(e) => setTransferTargetId(e.target.value === '' ? '' : Number(e.target.value))}
              disabled={transferBusy}
              data-testid="transfer-target-select"
            >
              <option value="">请选择接收资产的用户…</option>
              {users
                .filter((x) => x.id !== transferSource.id)
                .map((x) => (
                  <option key={x.id} value={x.id} disabled={!x.is_active}>
                    {x.username}
                    {x.is_active ? '' : '（已停用，不可接收）'}
                  </option>
                ))}
            </select>
          </label>
          <div className="mt-3 rounded-lg border border-[var(--border)] bg-[var(--bg-inset)]/50 p-2.5">
            <div className="mb-1 text-[11px] text-[var(--text-3)]" data-testid="transfer-preview-title">
              将移交的资产计数（共{' '}
              {transferCounts
                ? Object.values(transferCounts).reduce((a, b) => a + b, 0)
                : '—'}{' '}
              项）
            </div>
            {transferCounts ? (
              <div className="flex flex-wrap gap-x-3 gap-y-1 text-[12px] text-[var(--text-2)]" data-testid="transfer-preview-counts">
                <span>流程 {transferCounts.flows}</span>
                <span>数据源 {transferCounts.datasources}</span>
                <span>Key {transferCounts.keys}</span>
                <span>调度 {transferCounts.schedules}</span>
                <span>Webhook {transferCounts.webhooks}</span>
                <span>分享 {transferCounts.shares}</span>
                <span>用例 {transferCounts.testcases}</span>
                <span>文件 {transferCounts.files}</span>
              </div>
            ) : (
              <div className="text-[12px] text-[var(--text-3)]">资产计数加载中…</div>
            )}
            {transferCounts &&
              Object.values(transferCounts).every((v) => v === 0) && (
                <div className="mt-1 text-[12px] text-[var(--text-3)]">
                  该用户当前无可移交资产，确认后返回 0 项（非错误）。
                </div>
              )}
          </div>
          <p className="mt-3 rounded-md border border-[rgba(245,158,11,0.4)] bg-[rgba(245,158,11,0.08)] p-2 text-[12px] leading-relaxed text-[var(--text-warn)]">
            此操作立即生效且不可撤销：移交后「{transferSource.username}」将无法访问上述资源，
            目标用户获得完整使用权。请确认接收人无误后再移交。
          </p>
        </Modal>
      )}

      {/* Run43-D 批量导入弹窗：多行文本域粘贴 CSV → 逐行预览（错误高亮）→ 确认导入 */}
      {importOpen && (
        <Modal
          title="批量导入用户"
          onClose={() => setImportOpen(false)}
          width={620}
          footer={
            <>
              <button onClick={() => setImportOpen(false)} className="btn">
                取消
              </button>
              <button
                onClick={doBatchImport}
                disabled={importBusy || importValidCount === 0}
                className="btn btn-primary"
                data-testid="btn-import-confirm"
              >
                {importBusy ? '导入中…' : `确认导入 ${importValidCount} 个`}
              </button>
            </>
          }
        >
          <p className="mb-2 text-[12px] leading-relaxed text-[var(--text-2)]">
            每行一条，格式：<code className="font-mono">用户名,昵称,是否管理员</code>
            （是否管理员填 1/0 或留空）。密码由系统为每个账号生成随机初始密码，导入成功后在弹窗中一次性展示；空密码账号首次登录需强制改密。
          </p>
          <textarea
            className="input h-40 w-full resize-y font-mono text-[12px]"
            placeholder={'zhangsan,张三,\nlisi,李四,1\nwangwu,王五,'}
            value={importText}
            onChange={(e) => setImportText(e.target.value)}
            data-testid="import-csv-input"
          />
          {importRows.length > 0 && (
            <div className="mt-3 max-h-52 overflow-y-auto rounded-lg border border-[var(--border)] bg-[var(--bg-inset)]/50 p-2">
              <div className="mb-1 flex items-center justify-between text-[11px] text-[var(--text-3)]">
                <span>解析预览（共 {importRows.length} 行）</span>
                <span data-testid="import-preview-count">
                  可导入 <span className="font-medium text-[var(--text-ok)]">{importValidCount}</span>
                  {importValidCount < importRows.length && (
                    <span className="text-[var(--text-danger)]"> / 错误 {importRows.length - importValidCount}</span>
                  )}
                </span>
              </div>
              {importRows.map((r, i) => {
                const err = rowError(r)
                return (
                  <div
                    key={i}
                    data-testid={`import-preview-row-${i + 1}`}
                    data-state={err ? 'error' : 'ok'}
                    className={`flex items-center gap-2 rounded px-2 py-1 text-[12px] ${
                      err ? 'bg-[rgba(239,68,68,0.08)] text-[var(--text-danger)]' : 'text-[var(--text-2)]'
                    }`}
                  >
                    <span className="tnum shrink-0 text-[var(--text-3)]">#{i + 1}</span>
                    <span className="shrink-0 font-medium text-[var(--text)]">{r.username || '（空用户名）'}</span>
                    {r.nickname && <span className="truncate text-[var(--text-3)]">{r.nickname}</span>}
                    {r.is_admin && <span className="badge badge-green shrink-0">管理员</span>}
                    <span className="ml-auto shrink-0">{err || '✓'}</span>
                  </div>
                )
              })}
            </div>
          )}
        </Modal>
      )}

      {/* Run43-D 一次性明文密码展示：仅创建成功那一刻的响应持有明文，关闭即丢弃不再显示 */}
      {importResult && importResult.created.length > 0 && (
        <Modal
          title="批量导入成功 — 请记录初始密码"
          onClose={() => setImportResult(null)}
          width={560}
          footer={
            <button
              onClick={() => setImportResult(null)}
              className="btn btn-primary"
              data-testid="btn-import-passwords-done"
            >
              我已保存，关闭
            </button>
          }
        >
          <p className="mb-2 rounded-md border border-[rgba(245,158,11,0.4)] bg-[rgba(245,158,11,0.08)] p-2 text-[12px] leading-relaxed text-[var(--text-warn)]">
            以下为新建 {importResult.created.length} 个账号的初始密码，仅本次展示，关闭后无法再次查看（服务端只存哈希）。请立即复制并安全转交。
          </p>
          <div className="max-h-56 overflow-y-auto rounded-lg border border-[var(--border)] bg-[var(--bg-inset)]/50 p-2">
            {importResult.created.map((u) => (
              <div
                key={u.id}
                data-testid={`import-pwd-${u.username}`}
                className="flex items-center gap-2 rounded px-2 py-1.5 text-[12px] hover:bg-[var(--bg-hover)]"
              >
                <span className="w-32 shrink-0 truncate font-medium text-[var(--text)]">{u.username}</span>
                <code className="flex-1 break-all rounded bg-[var(--bg-panel)] px-2 py-0.5 font-mono text-[var(--text)]">
                  {u.password}
                </code>
                <button
                  onClick={() => copyImportPwd(u)}
                  className="btn btn-ghost shrink-0 px-2 py-0.5 text-[11px]"
                  data-testid={`btn-import-copy-${u.username}`}
                  title="复制初始密码"
                >
                  复制
                </button>
              </div>
            ))}
          </div>
          {importResult.errors.length > 0 && (
            <div className="mt-3 rounded-md border border-[var(--border)] p-2">
              <div className="mb-1 text-[11px] font-medium text-[var(--text-danger)]">
                失败 {importResult.errors.length} 行（未创建）：
              </div>
              {importResult.errors.map((e) => (
                <div key={e.row} className="text-[11px] leading-relaxed text-[var(--text-2)]" data-testid="import-error-row">
                  第{e.row}行：{e.reason}
                </div>
              ))}
            </div>
          )}
        </Modal>
      )}
    </div>
  )
}
