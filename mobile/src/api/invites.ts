/**
 * DataSail 移动端 — 组织邀请域 API（X3）
 *
 * 路由核对来源（backend/app/routers/orgs.py，X3 分支）：
 *   - preview  GET  /api/invites/{token}          公开预览（无需登录，orgs.py preview_public_invite）
 *   - accept   POST /api/invites/{token}/accept   登录即可（orgs.py accept_public_invite）
 *
 * 与 forms.ts 同款约定：preview 用 auth:false（未登录可看，401 不触发全局登出）；
 * accept 默认带 Bearer，未登录时后端 401 → client 归一为 auth 类 ApiError，
 * 由 InviteAcceptScreen 转「去登录」引导。
 */

import {request} from './client';

/** 公开预览响应（只暴露展示字段；伪造/无效 token 统一 404） */
export interface InvitePreview {
  org_name: string;
  inviter: string;
  role: string;
  expires_at: string;
}

/** 接受邀请响应 → {org_id, my_role} */
export interface InviteAcceptResult {
  org_id: number;
  my_role: string;
}

/** 无需登录预览邀请。来源: routers/orgs.py @invites_router.get("/{token}") */
export function previewInvite(token: string): Promise<InvitePreview> {
  return request<InvitePreview>(`/api/invites/${encodeURIComponent(token)}`, {
    auth: false,
  });
}

/** 接受邀请入组（登录即可）。来源: routers/orgs.py @invites_router.post("/{token}/accept") */
export function acceptInvite(token: string): Promise<InviteAcceptResult> {
  return request<InviteAcceptResult>(
    `/api/invites/${encodeURIComponent(token)}/accept`,
    {method: 'POST'},
  );
}
