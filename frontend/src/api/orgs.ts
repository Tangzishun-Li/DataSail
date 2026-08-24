// orgspace P3-G：组织 API 层（00 文档 §6 字段级契约先行——P3-F 落地后如有出入以 F 实现微调，形状以 00 文档为准）
// 端点前缀 /api/orgs；错误统一 {detail}（client.ts ApiError 已解析）；X-Org-Id 头由 client.ts 统一注入，本层不感知。
import { api } from './client'

/** 角色字面量冻结（01 轨道文本 API 契约）：owner/admin/editor/viewer 全小写 */
export type OrgRole = 'owner' | 'admin' | 'editor' | 'viewer'

export const ORG_ROLES: OrgRole[] = ['owner', 'admin', 'editor', 'viewer']

export const ROLE_LABELS: Record<OrgRole, string> = {
  owner: '所有者',
  admin: '管理员',
  editor: '编辑者',
  viewer: '只读',
}

/** 邀请可选角色：owner 所有权不经邀请流转（后端 422 拒绝），下拉里不出现 */
export const INVITE_ROLE_OPTIONS: OrgRole[] = ['admin', 'editor', 'viewer']

/** 组织列表项（GET /api/orgs 行；列表口径无 created_by/created_at） */
export interface OrgSummary {
  id: number
  name: string
  slug: string
  description: string
  my_role: OrgRole | null
}

/** 组织详情（GET/PATCH /api/orgs/{id}，_org_out 口径） */
export interface OrgInfo extends OrgSummary {
  created_by: number
  created_at: string | null
}

/** 成员行（GET /api/orgs/{id}/members，_member_out 口径） */
export interface OrgMemberItem {
  id: number
  user: { id: number; username: string; nickname: string }
  role: OrgRole
  joined_at: string | null
}

/** 邀请行（GET/POST /api/orgs/{id}/invites，_invite_out 口径；invite_url 仅创建响应携带且只出现一次） */
export interface OrgInviteItem {
  id: number
  org_id: number
  role: OrgRole
  status: 'pending' | 'accepted' | 'revoked' | 'expired'
  created_by: number
  inviter: string
  expires_at: string
  accepted_by: number | null
  created_at: string | null
  invite_url?: string
}

function body(data: unknown): RequestInit {
  return { method: 'POST', body: JSON.stringify(data) }
}

/** orgsApi：页面专用薄封装（orgs.ts 属主为 P3-F，本文件按 §6 契约先行；INTEG-P3 时与 F 实现合流取一） */
export const orgsApi = {
  /** 登录即可建组 → 创建者自动成为 owner（201 返回 _org_out） */
  create: (name: string, description = '') =>
    api<OrgInfo>('/api/orgs', body({ name, description })),
  /** 我参与的组织列表 → { orgs: [...] } */
  list: () => api<{ orgs: OrgSummary[] }>('/api/orgs'),
  /** 成员可见详情（含 my_role）；非成员 404 */
  get: (orgId: number) => api<OrgInfo>(`/api/orgs/${orgId}`),
  /** owner/admin 改名 / 改描述 */
  update: (orgId: number, patch: { name?: string; description?: string }) =>
    api<OrgInfo>(`/api/orgs/${orgId}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  /** 成员列表 */
  members: (orgId: number) => api<OrgMemberItem[]>(`/api/orgs/${orgId}/members`),
  /** owner/admin 改成员角色；不能动 owner（403）、非法角色 422 */
  updateMemberRole: (orgId: number, memberId: number, role: Exclude<OrgRole, 'owner'>) =>
    api<OrgMemberItem>(`/api/orgs/${orgId}/members/${memberId}`, {
      method: 'PATCH',
      body: JSON.stringify({ role }),
    }),
  /** owner/admin 移除成员；不能移除 owner（403）→ 204 */
  removeMember: (orgId: number, memberId: number) =>
    api<void>(`/api/orgs/${orgId}/members/${memberId}`, { method: 'DELETE' }),
  /** owner/admin 发邀请 → 201 含一次性 invite_url */
  createInvite: (orgId: number, role: Exclude<OrgRole, 'owner'>, expiresHours?: number) =>
    api<OrgInviteItem>(`/api/orgs/${orgId}/invites`, {
      ...body(expiresHours ? { role, expires_hours: expiresHours } : { role }),
    }),
  /** 邀请列表（owner/admin；展示口径含惰性过期判定 effective_status） */
  invites: (orgId: number) => api<OrgInviteItem[]>(`/api/orgs/${orgId}/invites`),
  /** 撤销邀请 → 204 */
  revokeInvite: (orgId: number, inviteId: number) =>
    api<void>(`/api/orgs/${orgId}/invites/${inviteId}`, { method: 'DELETE' }),
}
