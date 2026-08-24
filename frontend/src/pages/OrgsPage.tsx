// orgspace P3-G：我的组织页（00 文档 §11）——卡片网格（用户偏好 airy card grids 白底圆角单层卡）
// 布局：page-head（标题 + 新建按钮）→ 组织卡网格（名称 + 角色徽标 + 描述 + slug/创建时间）→ 新建组织对话框
// API：../api/orgs（§6 契约先行，P3-F 合流后形状以 00 文档为准）；本文件属主 P3-G
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ORG_ROLES, ROLE_LABELS, orgsApi } from '../api/orgs'
import type { OrgInfo, OrgRole, OrgSummary } from '../api/orgs'
import EmptyState from '../components/EmptyState'
import { MobilePageHeader } from '../components/MobilePageHeader'
import { LoadError, TableSkeleton } from '../components/Skeleton'
import { Modal } from '../components/ui'
import { useMediaQuery } from '../lib/mobile'
import { toast } from '../lib/toast'
import { useFetch } from '../lib/useFetch'

/** 角色徽标配色：owner 金 / admin 蓝 / editor 青 / viewer 灰（全站 chip 系视觉，不新造组件） */
export function roleBadgeCls(role: string): string {
  switch (role) {
    case 'owner':
      return 'bg-[var(--warn-soft)] text-[#f59e0b]'
    case 'admin':
      return 'bg-[var(--accent-soft)] text-[var(--text-info)]'
    case 'editor':
      return 'bg-[var(--ok-soft)] text-[var(--text-ok)]'
    default:
      return 'bg-[var(--bg3)] text-(--text-3)'
  }
}

/** 角色中文名（未知角色原样展示，防后端新增字面量前端白屏） */
export function roleLabel(role: string | null | undefined): string {
  if (!role) return '—'
  return (ORG_ROLES as string[]).includes(role) ? ROLE_LABELS[role as OrgRole] : role
}

/** 组织头像：名称首字符渐变色块（与顶栏 UserChip 同族视觉） */
function OrgAvatar({ name }: { name: string }) {
  const initial = (name?.[0] ?? '?').toUpperCase()
  return (
    <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-[#3b82f6] to-[#8b5cf6] text-[15px] font-semibold text-white shadow-[0_1px_4px_rgba(59,130,246,0.4)]">
      {initial}
    </span>
  )
}

/** 新建组织对话框：名称必填、描述可选；成功后 toast + 刷新列表 */
function CreateOrgDialog({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async () => {
    const trimmed = name.trim()
    if (!trimmed) {
      toast.error('请填写组织名称')
      return
    }
    setBusy(true)
    try {
      // 后端 create_org 内部按名称生成唯一 slug（冲突自动加后缀），前端不预校验
      const org = await orgsApi.create(trimmed, description.trim())
      toast.success(`已创建组织「${org.name}」，你是最初的所有者`)
      onCreated()
      onClose()
    } catch (err: any) {
      toast.error(`创建失败：${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal title="新建组织" onClose={onClose} width={420}>
      <div className="flex flex-col gap-3 px-1 pb-1">
        <label className="block">
          <span className="mb-1 block text-xs font-medium text-[var(--text-2)]">组织名称 *</span>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="例如：数据小组"
            maxLength={128}
            autoFocus
            data-testid="org-create-name"
            className="w-full rounded-[10px] border border-[var(--border)] bg-[var(--bg-input)] px-2.5 py-2 text-[13px] text-[var(--text)] outline-none transition-colors focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)]"
          />
        </label>
        <label className="block">
          <span className="mb-1 block text-xs font-medium text-[var(--text-2)]">描述（可选）</span>
          <textarea
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="一句话介绍这个组织的用途"
            maxLength={512}
            rows={3}
            data-testid="org-create-desc"
            className="w-full resize-none rounded-[10px] border border-[var(--border)] bg-[var(--bg-input)] px-2.5 py-2 text-[13px] text-[var(--text)] outline-none transition-colors focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)]"
          />
        </label>
        <p className="text-[11px] leading-relaxed text-[var(--text-3)]">
          创建后你自动成为该组织的所有者（owner），可以在成员页邀请其他人加入。
        </p>
      </div>
      <div className="mt-3 flex justify-end gap-2 border-t border-[var(--border)] pt-3">
        <button type="button" onClick={onClose} className="btn" disabled={busy}>
          取消
        </button>
        <button type="button" onClick={submit} disabled={busy || !name.trim()} data-testid="org-create-submit" className="btn btn-primary px-4">
          {busy ? '创建中…' : '创建'}
        </button>
      </div>
    </Modal>
  )
}

export default function OrgsPage() {
  const navigate = useNavigate()
  const isMobile = useMediaQuery('(max-width: 767px)')
  const [createOpen, setCreateOpen] = useState(false)
  const { data, error, loading, reload } = useFetch(() => orgsApi.list(), [])

  const orgs = useMemo<OrgSummary[]>(() => data?.orgs ?? [], [data])

  const openDetail = (id: number) => navigate(`/orgs/${id}`)

  return (
    <div className="mx-auto max-w-6xl p-6 max-md:p-3">
      {isMobile ? (
        <MobilePageHeader
          title="我的组织"
          subtitle="团队共享流程 / 数据源 / 表单的空间"
          actions={
            <button
              type="button"
              onClick={() => setCreateOpen(true)}
              aria-label="新建组织"
              data-testid="org-create-open-mobile"
              className="flex h-10 w-10 items-center justify-center rounded-[10px] text-[18px] leading-none text-[var(--text-2)] active:bg-[var(--bg-hover)]"
            >
              +
            </button>
          }
        />
      ) : (
        /* 页头：标题 + 说明 + 新建入口（与 ApiKeysPage page-head 同构） */
        <div className="page-head mb-4">
          <div>
            <h1 className="text-[20px] font-bold tracking-tight text-[var(--text)]">我的组织</h1>
            <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-[var(--text-3)]">
              组织是多人共享流程 / 数据源 / 表单的空间。在组织详情页管理成员、发出邀请；列表资源随顶栏组织上下文切换。
            </p>
          </div>
          <button onClick={() => setCreateOpen(true)} data-testid="org-create-open" className="btn btn-primary px-4">
            + 新建组织
          </button>
        </div>
      )}

      {/* 三态：加载骨架 / 失败重试 / 卡片网格或空态 */}
      {loading ? (
        <TableSkeleton rows={3} cols={2} />
      ) : error ? (
        <LoadError message={error} onRetry={() => void reload()} />
      ) : orgs.length === 0 ? (
        <EmptyState
          title="还没有加入任何组织"
          description="创建一个组织邀请同事，或通过别人分享的邀请链接加入。个人空间的资源始终只有自己可见。"
          action={
            <button onClick={() => setCreateOpen(true)} className="btn btn-primary px-4" data-testid="org-empty-create">
              + 新建组织
            </button>
          }
          dataTestId="orgs-empty"
        />
      ) : (
        <div className="grid grid-cols-1 gap-3 min-[520px]:grid-cols-2 lg:grid-cols-3" data-testid="orgs-grid">
          {orgs.map((org) => (
            <button
              key={org.id}
              type="button"
              onClick={() => openDetail(org.id)}
              data-testid={`org-card-${org.id}`}
              className="card card-hover flex flex-col gap-2.5 p-4 text-left"
              aria-label={`打开组织 ${org.name}`}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="flex min-w-0 items-center gap-2.5">
                  <OrgAvatar name={org.name} />
                  <div className="min-w-0">
                    <div className="truncate text-[14px] font-semibold text-[var(--text)]">{org.name}</div>
                    <div className="truncate font-mono text-[11px] text-[var(--text-3)]">{org.slug}</div>
                  </div>
                </div>
                {/* 我的角色：右上角徽标（name 左 + 徽标右，用户偏好口径） */}
                <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium ${roleBadgeCls(org.my_role ?? '')}`}>
                  {roleLabel(org.my_role)}
                </span>
              </div>
              <p className="line-clamp-2 min-h-[32px] text-[12px] leading-relaxed text-[var(--text-3)]">
                {org.description || '暂无描述'}
              </p>
              <div className="mt-auto flex items-center justify-between border-t border-[var(--border)] pt-2 text-[11px] text-[var(--text-3)]">
                <span>点击进入成员与邀请管理</span>
                <span aria-hidden>→</span>
              </div>
            </button>
          ))}
        </div>
      )}

      {createOpen && <CreateOrgDialog onClose={() => setCreateOpen(false)} onCreated={() => void reload()} />}
    </div>
  )
}

/** 兼容未来列表页复用（改动记录页等）：导出详情形状类型，避免各页重复声明 */
export type { OrgInfo, OrgRole, OrgSummary }
