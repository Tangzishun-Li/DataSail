/**
 * DataSail 移动端 — 组织空间域 API（orgspace P4-J）
 *
 * 契约对齐 docs/iterations/orgspace/00-完整架构设计.md §6（字段级冻结）；
 * 实现核对基准：backend/app/routers/orgs.py（INTEG-P3 合并版）。
 * Web 端同构蓝本：frontend/src/api/orgs.ts（类型命名保持一致，便于三端对照）。
 *
 * X-Org-Id 上下文由 api/client.ts 统一注入（storage 持久 current_org_id），
 * 业务代码不感知；本模块只负责类型 + 端点封装。
 */

import {request} from './client';

/* ---------------- 类型（与后端 _org_out/_member_out/_invite_out 序列化一一对应） ---------------- */

/** 角色字面量冻结：owner/admin/editor/viewer（全小写，01 轨道文本红线） */
export type OrgRole = 'owner' | 'admin' | 'editor' | 'viewer';

/** 邀请可选角色：owner 所有权不经邀请流转（后端 422 拒绝），选项里不出现 */
export const INVITE_ROLE_OPTIONS: OrgRole[] = ['admin', 'editor', 'viewer'];

/** 角色全集与中文标签（切换器徽标等 UI 用，对齐 Web ROLE_LABELS） */
export const ORG_ROLES: OrgRole[] = ['owner', 'admin', 'editor', 'viewer'];

export const ROLE_LABELS: Record<OrgRole, string> = {
  owner: '所有者',
  admin: '管理员',
  editor: '编辑者',
  viewer: '只读',
};

/** 组织（GET /api/orgs 列表项不含 created_at；详情含——两处都按可选处理） */
export interface Org {
  id: number;
  name: string;
  slug: string;
  description: string;
  /** 我在该组织内的角色；非成员为 null */
  my_role: OrgRole | null;
  created_by: number;
  created_at?: string | null;
}

/** 列表行口径别名（= Org，与 Web 端 OrgSummary 同型） */
export type OrgSummary = Org;

/** 成员行（GET /api/orgs/{id}/members、PATCH 成员角色响应同构） */
export interface OrgMemberItem {
  id: number;
  user: {id: number; username: string; nickname: string};
  role: OrgRole;
  joined_at: string | null;
}

export type InviteStatus = 'pending' | 'accepted' | 'revoked' | 'expired';

/** 邀请列表项；invite_url 仅创建响应返回（明文 token 只出现一次） */
export interface OrgInviteItem {
  id: number;
  org_id: number;
  role: OrgRole;
  status: InviteStatus;
  created_by: number;
  inviter: string;
  expires_at: string;
  accepted_by: number | null;
  created_at: string | null;
  invite_url?: string;
}

/* ---------------- 端点封装（移动端首版消费面：列表+新建；其余随 UI 迭代启用） ---------------- */

export const orgsApi = {
  /** 我参与的组织列表。来源: routers/orgs.py list_my_orgs() → {orgs: [...]} */
  list: (): Promise<{orgs: OrgSummary[]}> => request<{orgs: OrgSummary[]}>('/api/orgs'),

  /**
   * 登录即可建组，创建者自动成为 owner → 201 Org（含 my_role='owner'）。
   * 来源: routers/orgs.py create_my_org()
   */
  create: (name: string, description = ''): Promise<Org> =>
    request<Org>('/api/orgs', {
      method: 'POST',
      body: JSON.stringify({name, description}),
    }),

  /** 组织详情（成员可见，非成员统一 404 不泄露存在性）。来源: get_org_detail() */
  get: (orgId: number): Promise<Org> => request<Org>(`/api/orgs/${orgId}`),

  /** 组织资源汇总视图（?type=&mine=）。来源: list_org_resources()——首版预留 */
  listResources: (
    orgId: number,
    params: {type?: string; mine?: boolean} = {},
  ): Promise<Record<string, unknown>> => {
    const qs = new URLSearchParams();
    if (params.type) {
      qs.set('type', params.type);
    }
    if (params.mine !== undefined) {
      qs.set('mine', params.mine ? 'true' : 'false');
    }
    const query = qs.toString();
    return request(`/api/orgs/${orgId}/resources${query ? `?${query}` : ''}`);
  },
};
