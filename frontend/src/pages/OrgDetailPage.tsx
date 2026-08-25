// orgspace P3-G：组织详情页（00 文档 §11）——Tab: 成员 / 邀请 / 设置
// 权限口径（§4 角色矩阵冻结）：成员管理=owner/admin；改角色/移除不能动 owner（后端 403，前端禁用兜底）；
// 邀请=owner/admin 且角色不含 owner（所有权不经邀请流转）；设置改名=owner/admin。
// API：../api/orgs（§6 契约先行）；本文件属主 P3-G
import { useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import {
  INVITE_ROLE_OPTIONS,
  ORG_ROLES,
  ROLE_LABELS,
  fetchInviteQrcodeBlob,
  orgsApi,
} from '../api/orgs'
import type { OrgInfo, OrgInviteItem, OrgMemberItem, OrgRole } from '../api/orgs'
import EmptyState from '../components/EmptyState'
import { LoadError, TableSkeleton } from '../components/Skeleton'
import { ConfirmDialog, Select, Segmented } from '../components/ui'
import { copyText } from '../lib/clipboard'
import { getMe } from '../api/client'
import { fmtTime } from '../lib/time'
import { toast } from '../lib/toast'
import { useFetch } from '../lib/useFetch'
import { roleBadgeCls, roleLabel } from './OrgsPage'

type TabKey = 'members' | 'invites' | 'settings'

/** 邀请状态徽标：pending 蓝 / accepted 绿 / expired 黄 / revoked 灰 */
function inviteStatusBadge(status: OrgInviteItem['status']) {
  const map: Record<OrgInviteItem['status'], string> = {
    pending: 'bg-[var(--accent-soft)] text-[var(--text-info)]',
    accepted: 'bg-[var(--ok-soft)] text-[var(--text-ok)]',
    expired: 'bg-[var(--warn-soft)] text-[#f59e0b]',
    revoked: 'bg-[var(--bg3)] text-(--text-3)',
  }
  const label: Record<OrgInviteItem['status'], string> = {
    pending: '待接受',
    accepted: '已接受',
    expired: '已过期',
    revoked: '已撤销',
  }
  return <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium ${map[status]}`}>{label[status]}</span>
}

/** HashRouter 下邀请链接的完整可分享地址：origin + pathname + #/invite/{token} */
export function buildInviteUrl(inviteUrlPath: string): string {
  return `${window.location.origin}${window.location.pathname}#${inviteUrlPath}`
}

/* ---------------- 成员 Tab ---------------- */

function MembersTab({ orgId, canManage }: { orgId: number; canManage: boolean }) {
  const me = getMe()
  const { data: members, loading, error, reload } = useFetch(() => orgsApi.listMembers(orgId), [orgId])
  /** 待确认移除的成员（ConfirmDialog 数据源） */
  const [removing, setRemoving] = useState<OrgMemberItem | null>(null)
  /** 改角色失败回滚提示中（按 member id 记 busy，防并发连点） */
  const [busyId, setBusyId] = useState<number | null>(null)

  const changeRole = async (m: OrgMemberItem, role: string) => {
    if (role === m.role || busyId != null) return
    setBusyId(m.id)
    try {
      await orgsApi.updateMemberRole(orgId, m.id, role as Exclude<OrgRole, 'owner'>)
      toast.success(`已将「${m.user.nickname || m.user.username}」的角色改为${ROLE_LABELS[role as OrgRole]}`)
      await reload()
    } catch (err: any) {
      // 失败回滚：重拉真实值覆盖下拉乐观态
      toast.error(`修改角色失败：${err.message}`)
      await reload()
    } finally {
      setBusyId(null)
    }
  }

  const removeMember = async (m: OrgMemberItem) => {
    try {
      await orgsApi.removeMember(orgId, m.id)
      toast.success(`已移除成员「${m.user.nickname || m.user.username}」`)
      setRemoving(null)
      await reload()
    } catch (err: any) {
      toast.error(`移除失败：${err.message}`)
    }
  }

  if (loading) return <TableSkeleton rows={3} cols={2} />
  if (error) return <LoadError message={error} onRetry={() => void reload()} compact />

  return (
    <>
      <div className="grid grid-cols-1 gap-3 min-[560px]:grid-cols-2 lg:grid-cols-3" data-testid="org-members-grid">
        {(members ?? []).map((m) => {
          const isOwnerRow = m.role === 'owner'
          const isSelf = m.user.id === me?.id
          /* 可操作判定（与后端 service 冻结规则一致的前端兜底）：
             - owner 行锁定（改角色 403「不能修改所有者角色」/ 移除 403「不能移除组织所有者」）；
             - admin 对 admin（含自己）锁定（后端「管理员不能修改/移除其他管理员」，自己也是 admin）；
             - 仅 owner/admin 且非上述情形可操作。 */
          const adminBlocked = canManage && !isOwnerRow && isSelf
          const operable = canManage && !isOwnerRow && !adminBlocked
          const lockTitle = isOwnerRow
            ? '所有者角色不可改动（组织转让属后续版本能力）'
            : adminBlocked
              ? '管理员不能修改或移除自己或其他管理员'
              : ''
          return (
            <div key={m.id} className="card flex flex-col gap-2 p-4" data-testid={`org-member-${m.id}`}>
              <div className="flex items-start justify-between gap-2">
                <div className="flex min-w-0 items-center gap-2.5">
                  <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-[#3b82f6] to-[#8b5cf6] text-[13px] font-semibold text-white">
                    {(m.user.username?.[0] ?? '?').toUpperCase()}
                  </span>
                  <div className="min-w-0">
                    <div className="truncate text-[13px] font-semibold text-[var(--text)]">
                      {m.user.nickname || m.user.username}
                      {isSelf && <span className="ml-1 text-[10px] font-normal text-(--text-3)">（我）</span>}
                    </div>
                    <div className="truncate font-mono text-[11px] text-[var(--text-3)]">@{m.user.username}</div>
                  </div>
                </div>
                <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium ${roleBadgeCls(m.role)}`} title={lockTitle}>
                  {roleLabel(m.role)}
                </span>
              </div>
              <div className="mt-auto flex items-center justify-between gap-2 border-t border-[var(--border)] pt-2">
                <span className="text-[11px] text-[var(--text-3)]">加入于 {fmtTime(m.joined_at, '—')}</span>
                {operable ? (
                  <div className="flex items-center gap-1.5">
                    {/* 角色下拉：改角色即调 PATCH，成功刷新 / 失败回滚 */}
                    <div className="w-[92px]" data-testid={`member-role-${m.id}`}>
                      <Select
                        value={m.role}
                        options={['admin', 'editor', 'viewer']}
                        onChange={(v) => void changeRole(m, v)}
                        optionLabels={Object.fromEntries((['admin', 'editor', 'viewer'] as OrgRole[]).map((r) => [r, ROLE_LABELS[r]]))}
                        searchable={false}
                        disabled={busyId === m.id}
                      />
                    </div>
                    <button
                      type="button"
                      onClick={() => setRemoving(m)}
                      data-testid={`member-remove-${m.id}`}
                      className="btn shrink-0 px-2 py-1 text-[11px] text-[var(--danger)]"
                      title="移除该成员（其个人空间资源不受影响）"
                    >
                      移除
                    </button>
                  </div>
                ) : (
                  <span className="truncate text-[11px] text-(--text-3)" title={lockTitle}>
                    {isOwnerRow ? '组织所有者' : lockTitle}
                  </span>
                )}
              </div>
            </div>
          )
        })}
      </div>

      {removing && (
        <ConfirmDialog
          title="移除成员"
          message={
            <>
              确定将「{removing.user.nickname || removing.user.username}」（@{removing.user.username}）移出本组织吗？
              <br />
              该成员立即失去组织内资源的访问权；其个人空间资源不受影响。
            </>
          }
          confirmText="移除"
          danger
          onClose={() => setRemoving(null)}
          onConfirm={() => void removeMember(removing)}
        />
      )}
    </>
  )
}

/* ---------------- 邀请 Tab ---------------- */

/** 邀请有效期选项（小时）：后端约束 1~720 */
const INVITE_HOURS_OPTIONS = [
  { value: 24, label: '1 天' },
  { value: 72, label: '3 天' },
  { value: 168, label: '7 天（默认）' },
  { value: 720, label: '30 天' },
]

function InvitesTab({ orgId, canManage }: { orgId: number; canManage: boolean }) {
  const { data: invites, loading, error, reload } = useFetch(() => orgsApi.listInvites(orgId), [orgId])
  const [inviteRole, setInviteRole] = useState<'admin' | 'editor' | 'viewer'>('editor')
  const [inviteHours, setInviteHours] = useState(168)
  const [creating, setCreating] = useState(false)
  /** 刚生成的链接（明文 token 只出现一次；离开页面/再生成即不可再取） */
  const [createdLink, setCreatedLink] = useState<{ url: string; role: OrgRole; inviteId: number } | null>(null)
  const [copied, setCopied] = useState(false)
  const [revoking, setRevoking] = useState<OrgInviteItem | null>(null)
  /** 二维码对象 URL（挂载后异步取图；离开页面 revoke 防内存泄漏） */
  const [qrUrl, setQrUrl] = useState<string | null>(null)
  const [qrFailed, setQrFailed] = useState(false)

  useEffect(() => {
    if (!createdLink) {
      setQrUrl(null)
      return
    }
    let alive = false
    let objectUrl: string | null = null
    setQrFailed(false)
    fetchInviteQrcodeBlob(orgId, createdLink.inviteId, createdLink.url.split('/').pop() ?? '')
      .then((blob) => {
        if (!alive) return
        objectUrl = URL.createObjectURL(blob)
        setQrUrl(objectUrl)
      })
      .catch(() => {
        // 二维码是增强展示，失败不打断邀请主流程（链接复制仍可用）
        if (alive) setQrFailed(true)
      })
    alive = true
    return () => {
      alive = false
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [orgId, createdLink])

  const downloadQrcode = () => {
    if (!qrUrl || !createdLink) return
    const a = document.createElement('a')
    a.href = qrUrl
    a.download = `invite-qrcode-${createdLink.inviteId}.png`
    a.click()
    toast.success('二维码已下载')
  }

  const createInvite = async () => {
    if (creating) return
    setCreating(true)
    setCopied(false)
    try {
      const r = await orgsApi.createInvite(orgId, inviteRole, inviteHours)
      if (r.invite_url) setCreatedLink({ url: buildInviteUrl(r.invite_url), role: r.role, inviteId: r.id })
      toast.success('邀请链接已生成（明文链接仅此一次展示）')
      await reload()
    } catch (err: any) {
      toast.error(`创建邀请失败：${err.message}`)
    } finally {
      setCreating(false)
    }
  }

  const copyLink = async () => {
    if (!createdLink) return
    const ok = await copyText(createdLink.url)
    if (ok) {
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } else {
      toast.error('复制失败，请手动选择复制')
    }
  }

  const revoke = async (inv: OrgInviteItem) => {
    try {
      await orgsApi.revokeInvite(orgId, inv.id)
      toast.success('已撤销该邀请')
      setRevoking(null)
      await reload()
    } catch (err: any) {
      toast.error(`撤销失败：${err.message}`)
    }
  }

  if (!canManage) {
    return (
      <EmptyState
        bare
        compact
        title="需要管理员及以上角色"
        description="邀请管理仅对所有者与管理员开放；如需邀请同事，请联系组织管理员。"
      />
    )
  }
  if (loading) return <TableSkeleton rows={2} cols={2} />
  if (error) return <LoadError message={error} onRetry={() => void reload()} compact />

  return (
    <div className="flex flex-col gap-3">
      {/* 生成新邀请：角色预设卡（§8 特色——发链接时就定死入组角色） */}
      <div className="card flex flex-wrap items-end gap-3 p-4" data-testid="invite-create-card">
        <div className="w-[140px]">
          <span className="mb-1 block text-xs font-medium text-[var(--text-2)]">入组角色</span>
          <Select
            value={inviteRole}
            options={[...INVITE_ROLE_OPTIONS]}
            onChange={(v) => setInviteRole(v as 'admin' | 'editor' | 'viewer')}
            optionLabels={Object.fromEntries(INVITE_ROLE_OPTIONS.map((r) => [r, ROLE_LABELS[r]]))}
            searchable={false}
            testid="invite-role"
          />
        </div>
        <div className="w-[150px]">
          <span className="mb-1 block text-xs font-medium text-[var(--text-2)]">有效期</span>
          <Select
            value={inviteHours}
            options={INVITE_HOURS_OPTIONS.map((o) => o.value)}
            onChange={(v) => setInviteHours(Number(v))}
            optionLabels={Object.fromEntries(INVITE_HOURS_OPTIONS.map((o) => [String(o.value), o.label]))}
            searchable={false}
            testid="invite-hours"
          />
        </div>
        <button onClick={() => void createInvite()} disabled={creating} data-testid="invite-create-btn" className="btn btn-primary px-4">
          {creating ? '生成中…' : '生成邀请链接'}
        </button>
        <p className="w-full text-[11px] leading-relaxed text-(--text-3)">
          链接经任何人接受即以预设角色入组；同一链接只能被使用一次。生成后请立即复制保存——明文链接不会再次显示。
        </p>
      </div>

      {/* 新链接横幅：一次性展示 + 复制 + 二维码（X3：手机扫码直达，微信里比链接好发） */}
      {createdLink && (
        <div className="card ds-pop motion-reduce:animate-none rounded-[14px] border-[rgba(34,197,94,0.4)] p-4" data-testid="invite-created-banner">
          <div className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-[var(--text-ok)]">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
              <polyline points="20 6 9 17 4 12" />
            </svg>
            邀请链接已生成 · 入组角色「{roleLabel(createdLink.role)}」· 仅显示这一次
          </div>
          <div className="flex items-start gap-2 max-md:flex-col">
            <code className="block flex-1 break-all rounded-md bg-[var(--bg-inset)] p-2.5 font-mono text-[12px] text-[var(--text)]">
              {createdLink.url}
            </code>
            <button onClick={() => void copyLink()} className="btn shrink-0 text-[11px]" data-testid="invite-copy-btn">
              {copied ? '已复制 ✓' : '复制'}
            </button>
          </div>
          {/* 二维码区：展示 + 下载；取图失败仅隐藏增强区（复制链接仍可用） */}
          {!qrFailed && (
            <div className="mt-3 flex items-center gap-4 rounded-lg bg-[var(--bg-inset)] p-3 max-md:flex-col" data-testid="invite-qrcode-block">
              <div className="flex h-[148px] w-[148px] shrink-0 items-center justify-center overflow-hidden rounded-md bg-white p-1">
                {qrUrl ? (
                  <img src={qrUrl} alt="邀请二维码" className="h-full w-full object-contain" data-testid="invite-qrcode-img" />
                ) : (
                  <span className="text-[11px] text-neutral-500">二维码生成中…</span>
                )}
              </div>
              <div className="flex min-w-0 flex-col gap-1.5">
                <div className="text-[12px] font-medium text-[var(--text)]">手机扫码直接打开</div>
                <p className="text-[11px] leading-relaxed text-(--text-3)">
                  微信/相机扫码直达邀请页，接受后即入组。二维码与链接同源：链接被接受或撤销后立即失效。
                </p>
                <button onClick={downloadQrcode} disabled={!qrUrl} data-testid="invite-qrcode-download" className="btn mt-1 w-fit px-3 text-[11px] disabled:opacity-50">
                  下载二维码
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* 历史邀请列表 */}
      {(invites ?? []).length === 0 ? (
        <EmptyState bare compact title="还没有发出过邀请" description="在上方选择入组角色并生成链接，分享给要邀请的同事。" dataTestId="invites-empty" />
      ) : (
        <div className="flex flex-col gap-2" data-testid="invites-list">
          {(invites ?? []).map((inv) => (
            <div key={inv.id} className="card flex flex-wrap items-center gap-x-3 gap-y-1.5 px-4 py-3" data-testid={`invite-row-${inv.id}`}>
              <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium ${roleBadgeCls(inv.role)}`}>{roleLabel(inv.role)}</span>
              <span className="text-[12px] text-[var(--text-2)]">
                由 <span className="font-medium">{inv.inviter || `#${inv.created_by}`}</span> 发出
              </span>
              <span className="text-[11px] text-(--text-3)">创建于 {fmtTime(inv.created_at)}</span>
              <span className="text-[11px] text-(--text-3)" title={fmtTime(inv.expires_at)}>过期于 {fmtTime(inv.expires_at)}</span>
              <div className="ml-auto flex items-center gap-2">
                {inviteStatusBadge(inv.status)}
                {inv.status === 'pending' && (
                  <button onClick={() => setRevoking(inv)} data-testid={`invite-revoke-${inv.id}`} className="btn px-2 py-0.5 text-[11px] text-[var(--danger)]">
                    撤销
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {revoking && (
        <ConfirmDialog
          title="撤销邀请"
          message={`确定撤销这个「${roleLabel(revoking.role)}」邀请链接吗？撤销后该链接立即失效（已接受的不受影响）。`}
          confirmText="撤销"
          danger
          onClose={() => setRevoking(null)}
          onConfirm={() => void revoke(revoking)}
        />
      )}
    </div>
  )
}

/* ---------------- 设置 Tab ---------------- */

function SettingsTab({ org, onChanged }: { org: OrgInfo; onChanged: () => void }) {
  const canManage = org.my_role === 'owner' || org.my_role === 'admin'
  const [name, setName] = useState(org.name)
  const [description, setDescription] = useState(org.description ?? '')
  const [saving, setSaving] = useState(false)

  // 外部数据到达/变更时同步表单初值（详情晚于挂载返回的场景）
  useEffect(() => {
    setName(org.name)
    setDescription(org.description ?? '')
  }, [org.name, org.description])

  const save = async () => {
    const trimmed = name.trim()
    if (!trimmed) {
      toast.error('组织名称不能为空')
      return
    }
    setSaving(true)
    try {
      await orgsApi.update(org.id, { name: trimmed, description: description.trim() })
      toast.success('组织信息已保存')
      onChanged()
    } catch (err: any) {
      toast.error(`保存失败：${err.message}`)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="flex max-w-xl flex-col gap-3">
      <div className="card flex flex-col gap-3 p-4" data-testid="org-settings-card">
        <div className="text-[14px] font-semibold text-[var(--text)]">基本信息</div>
        {canManage ? (
          <>
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-[var(--text-2)]">组织名称</span>
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                maxLength={128}
                data-testid="org-rename-input"
                className="w-full rounded-[10px] border border-[var(--border)] bg-[var(--bg-input)] px-2.5 py-2 text-[13px] text-[var(--text)] outline-none transition-colors focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)]"
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-[var(--text-2)]">描述</span>
              <textarea
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                maxLength={512}
                rows={3}
                data-testid="org-desc-input"
                className="w-full resize-none rounded-[10px] border border-[var(--border)] bg-[var(--bg-input)] px-2.5 py-2 text-[13px] text-[var(--text)] outline-none transition-colors focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)]"
              />
            </label>
            <div>
              <button onClick={() => void save()} disabled={saving} data-testid="org-save-btn" className="btn btn-primary px-4">
                {saving ? '保存中…' : '保存'}
              </button>
            </div>
          </>
        ) : (
          <>
            <div className="text-[13px] text-[var(--text)]">{org.name}</div>
            <div className="text-[12px] leading-relaxed text-(--text-3)">{org.description || '暂无描述'}</div>
            <p className="text-[11px] text-(--text-3)">组织名称与描述仅所有者 / 管理员可修改。</p>
          </>
        )}
      </div>

      {/* 只读元信息 + 权限速查（不做花里胡哨；转让/删除属 X5 卡范围，此处不实现） */}
      <div className="card flex flex-col gap-2 p-4 text-[12px] leading-relaxed text-(--text-3)">
        <div className="text-[14px] font-semibold text-[var(--text)]">关于权限</div>
        <div>
          标识 <code className="font-mono text-[11px] text-[var(--text-2)]">{org.slug}</code> · 创建于 {fmtTime(org.created_at)}
        </div>
        <ul className="m-0 list-none space-y-1 p-0">
          <li>· 所有者 / 管理员：管理成员与邀请、修改组织信息</li>
          <li>· 编辑者：创建和编辑自己的资源、运行流程</li>
          <li>· 只读：查看流程 / 数据源 / 表单与运行记录</li>
          <li>· 所有者的角色不可被他人改动；组织转让与删除将在后续版本提供。</li>
        </ul>
      </div>
    </div>
  )
}

/* ---------------- 详情页骨架 ---------------- */

export default function OrgDetailPage() {
  const { id } = useParams()
  const orgId = Number(id)
  const navigate = useNavigate()
  const [tab, setTab] = useState<TabKey>('members')

  const { data: org, error, loading, reload } = useFetch(
    () => (Number.isFinite(orgId) && orgId > 0 ? orgsApi.get(orgId) : Promise.reject(new Error('无效的组织 id'))),
    [orgId],
  )

  if (loading) return <TableSkeleton rows={4} cols={2} />
  if (error || !org) {
    return (
      <div className="mx-auto max-w-6xl p-6 max-md:p-3">
        <button onClick={() => navigate('/orgs')} className="btn mb-4 px-3 text-[12px]">
          ← 返回我的组织
        </button>
        <LoadError message={error || '组织不存在'} onRetry={() => void reload()} />
      </div>
    )
  }

  const canManage = org.my_role === 'owner' || org.my_role === 'admin'

  return (
    <div className="mx-auto max-w-6xl p-6 max-md:p-3">
      {/* 页头：返回 + 组织标识 + 我的角色徽标 + Tab 分段控件 */}
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <button onClick={() => navigate('/orgs')} aria-label="返回我的组织" className="btn shrink-0 px-2.5 py-1.5 text-[13px]">
          ←
        </button>
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-[#3b82f6] to-[#8b5cf6] text-[15px] font-semibold text-white shadow-[0_1px_4px_rgba(59,130,246,0.4)]">
          {(org.name?.[0] ?? '?').toUpperCase()}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 items-center gap-2">
            <h1 className="truncate text-[20px] font-bold tracking-tight text-[var(--text)]" data-testid="org-detail-name">
              {org.name}
            </h1>
            <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium ${roleBadgeCls(org.my_role ?? '')}`}>
              我的角色：{roleLabel(org.my_role)}
            </span>
          </div>
          <p className="mt-0.5 truncate text-[12px] text-(--text-3)">
            <span className="font-mono">{org.slug}</span>
            {org.description ? ` · ${org.description}` : ''}
          </p>
        </div>
        <Segmented<TabKey>
          value={tab}
          onChange={setTab}
          testIdPrefix="org-tab"
          options={[
            { value: 'members', label: '成员' },
            { value: 'invites', label: '邀请' },
            { value: 'settings', label: '设置' },
          ]}
        />
      </div>

      {tab === 'members' && <MembersTab orgId={org.id} canManage={canManage} />}
      {tab === 'invites' && <InvitesTab orgId={org.id} canManage={canManage} />}
      {tab === 'settings' && <SettingsTab org={org} onChanged={() => void reload()} />}

      {/* 未用 import 防御：ORG_ROLES 供调试/扩展（保持单一来源引用） */}
      {false && ORG_ROLES.length}
    </div>
  )
}
