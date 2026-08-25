/**
 * DataSail 移动端 — 基础设施公共出口（A2）
 *
 * 各屏统一 `import {request, ApiError, ...} from '../api'`；
 * 领域模块（flows/monitor/forms…）由后续卡在此追加 re-export。
 */

export {
  ApiError,
  authEvents,
  configureClient,
  request,
  NETWORK_TIMEOUT_MSG,
  NETWORK_UNREACHABLE_MSG,
} from './client';
export type {ApiErrorKind} from './client';
export {
  DEFAULT_BASE_URL,
  getBaseUrl,
  getCurrentOrgId,
  getToken,
  setBaseUrl,
  setCurrentOrgId,
  setToken,
} from '../storage/secureStore';
export type {Org, OrgMemberItem, OrgRole, OrgSummary} from './orgs';
export {INVITE_ROLE_OPTIONS, ORG_ROLES, orgsApi, ROLE_LABELS} from './orgs';
