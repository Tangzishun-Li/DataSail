// 组织空间 API 层（orgspace P3-F）——契约对齐 docs/iterations/orgspace/00-完整架构设计.md §6（字段级冻结）。
// 实现核对基准：backend/app/routers/orgs.py（INTEG-P2 合并版，字段名逐一对齐 _org_out/_member_out/_invite_out/changes）。
//
// X-Org-Id 上下文由 api/client.ts 统一注入，业务代码不感知；本模块只负责类型 + 端点封装。
import { ApiError, api, getApiBase, getCurrentOrgId, getToken } from './client'

/* ---------------- 类型（与后端序列化形状一一对应） ---------------- */

/** 角色字面量冻结：owner/admin/editor/viewer（全小写，01 轨道文本红线） */
export type OrgRole = 'owner' | 'admin' | 'editor' | 'viewer'

/** 邀请可选角色：owner 所有权不经邀请流转（后端 422 拒绝），下拉里不出现（P3-G） */
export const INVITE_ROLE_OPTIONS: OrgRole[] = ['admin', 'editor', 'viewer']

/** 角色全集与中文标签（P3-G 页面下拉/徽标用） */
export const ORG_ROLES: OrgRole[] = ['owner', 'admin', 'editor', 'viewer']

export const ROLE_LABELS: Record<OrgRole, string> = {
  owner: '所有者',
  admin: '管理员',
  editor: '编辑者',
  viewer: '只读',
}

/** 组织（GET /api/orgs 列表项不含 created_at；详情含——两处都按可选处理） */
export interface Org {
  id: number
  name: string
  slug: string
  description: string
  /** 我在该组织内的角色；非成员为 null */
  my_role: OrgRole | null
  created_by: number
  created_at?: string | null
}

/** P3-G 别名：列表行口径（= Org，结构同型） */
export type OrgSummary = Org

/** P3-G 别名：详情口径（= Org，created_at 可选） */
export type OrgInfo = Org

/** 成员行（GET /api/orgs/{id}/members、PATCH 成员角色响应同构） */
export interface OrgMemberItem {
  id: number
  user: { id: number; username: string; nickname: string }
  role: OrgRole
  joined_at: string | null
}

export type InviteStatus = 'pending' | 'accepted' | 'revoked' | 'expired'

/** 邀请列表项；invite_url 仅创建响应返回（明文 token 只出现一次） */
export interface OrgInviteItem {
  id: number
  org_id: number
  role: OrgRole
  status: InviteStatus
  created_by: number
  inviter: string
  expires_at: string
  accepted_by: number | null
  created_at: string | null
  invite_url?: string
}

/** 改动记录行（GET /api/orgs/{id}/changes）；actor_id=0 匿名哨兵后端已转 null */
export interface ChangeLogItem {
  id: number
  actor_id: number | null
  actor_username: string | null
  actor_nickname: string | null
  entity_type: string
  entity_id: number
  action: string
  summary: string
  diff: unknown
  created_at: string | null
}

/** 公开邀请预览（GET /api/invites/{token}，无需登录，只暴露展示字段） */
export interface InvitePreview {
  org_name: string
  inviter: string
  role: OrgRole
  expires_at: string
}

/* ---------------- 端点封装（路径/方法/权限对照 §6 表格） ---------------- */

/**
 * 邀请二维码 PNG → Blob（X3）。
 *
 * 不走 api()：它固定 res.json() 解析；本端点回 image/png。手写 fetch 对齐
 * api() 的鉴权语义（Bearer + X-Org-Id 头），错误形状同样抛 ApiError(detail)。
 */
export async function fetchInviteQrcodeBlob(orgId: number, inviteId: number, token: string): Promise<Blob> {
  const headers: Record<string, string> = {}
  const token0 = getToken()
  if (token0) headers['Authorization'] = `Bearer ${token0}`
  const orgIdCtx = getCurrentOrgId()
  if (orgIdCtx != null) headers['X-Org-Id'] = String(orgIdCtx)
  const res = await fetch(
    `${getApiBase()}/api/orgs/${orgId}/invites/${inviteId}/qrcode.png?token=${encodeURIComponent(token)}`,
    { headers },
  )
  if (!res.ok) {
    let detail = res.statusText
    try {
      detail = (await res.json()).detail || detail
    } catch {
      /* 非 JSON 错误体，用 statusText */
    }
    throw new ApiError(res.status, detail)
  }
  return res.blob()
}

export const orgsApi = {
  /** 登录即可建组，创建者自动成为 owner → 201 Org（含 my_role='owner'） */
  create: (name: string, description = '') =>
    api<Org>('/api/orgs', { method: 'POST', body: JSON.stringify({ name, description }) }),

  /** 我参与的组织列表 → {orgs: [...]} */
  list: () => api<{ orgs: Org[] }>('/api/orgs'),

  /** 组织详情（成员可见，非成员 404）→ 含 my_role */
  get: (orgId: number) => api<Org>(`/api/orgs/${orgId}`),

  /** owner/admin 改名/改描述（部分更新，只提交出现的键）→ Org */
  update: (orgId: number, body: { name?: string; description?: string }) =>
    api<Org>(`/api/orgs/${orgId}`, { method: 'PATCH', body: JSON.stringify(body) }),

  /** 仅 owner 可删；confirm 必须等于组织名（query 参数二次确认）→ 204 */
  remove: (orgId: number, confirmName: string) =>
    api<void>(`/api/orgs/${orgId}?confirm=${encodeURIComponent(confirmName)}`, { method: 'DELETE' }),

  /* ---- 成员管理 ---- */

  /** 成员列表（成员可见）*/
  listMembers: (orgId: number) => api<OrgMemberItem[]>(`/api/orgs/${orgId}/members`),

  /** owner/admin 改成员角色 → Member 行 */
  updateMemberRole: (orgId: number, memberId: number, role: OrgRole) =>
    api<OrgMemberItem>(`/api/orgs/${orgId}/members/${memberId}`, {
      method: 'PATCH',
      body: JSON.stringify({ role }),
    }),

  /** owner/admin 移除成员（不能动 owner）→ 204 */
  removeMember: (orgId: number, memberId: number) =>
    api<void>(`/api/orgs/${orgId}/members/${memberId}`, { method: 'DELETE' }),

  /* ---- 邀请管理（owner/admin）---- */

  /** 发邀请 → 201 含一次性 invite_url（相对路径 /invite/{token}） */
  createInvite: (orgId: number, role: Exclude<OrgRole, 'owner'>, expiresHours = 168) =>
    api<OrgInviteItem>(`/api/orgs/${orgId}/invites`, {
      method: 'POST',
      body: JSON.stringify({ role, expires_hours: expiresHours }),
    }),

  /** 邀请列表（含惰性过期后的展示口径 status） */
  listInvites: (orgId: number) => api<OrgInviteItem[]>(`/api/orgs/${orgId}/invites`),

  /** 撤销邀请 → 204 */
  revokeInvite: (orgId: number, inviteId: number) =>
    api<void>(`/api/orgs/${orgId}/invites/${inviteId}`, { method: 'DELETE' }),

  /* ---- 公开邀请预览 / 接受 ---- */

  /** 无需登录预览（无效 token 统一 404）*/
  previewInvite: (token: string) => api<InvitePreview>(`/api/invites/${encodeURIComponent(token)}`),

  /** 接受邀请（登录即可）→ {org_id, my_role}*/
  acceptInvite: (token: string) =>
    api<{ org_id: number; my_role: OrgRole }>(`/api/invites/${encodeURIComponent(token)}/accept`, {
      method: 'POST',
    }),

  /* ---- 改动记录 ---- */

  /** 改动记录流（成员可见；entity_type 非法值后端 422）*/
  listChanges: (
    orgId: number,
    params: { entity_type?: string; actor_id?: number; limit?: number } = {},
  ) => {
    const qs = new URLSearchParams()
    if (params.entity_type) qs.set('entity_type', params.entity_type)
    if (params.actor_id !== undefined) qs.set('actor_id', String(params.actor_id))
    if (params.limit !== undefined) qs.set('limit', String(params.limit))
    const query = qs.toString()
    return api<{ items: ChangeLogItem[] }>(
      `/api/orgs/${orgId}/changes${query ? `?${query}` : ''}`,
    )
  },
}
