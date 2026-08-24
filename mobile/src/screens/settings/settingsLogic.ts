/**
 * DataSail 移动端 — 设置页状态机（纯逻辑，B2）
 *
 * 从 SettingsScreen 抽出的可测核心（与 A3 loginLogic 同一模式）：
 * 服务器地址校验 / 改地址后果分流 / me+meta 展示归并。
 * 后端契约核对来源：
 *   - GET /api/meta               backend/app/routers/meta.py:78-82
 *     → {name, version, environment}，公开端点无需登录
 *   - GET /api/me/notify-preferences  backend/app/routers/me.py:138-146
 *     → {quiet_start_min, quiet_end_min}（分钟数或 null）
 */

import type {UserOut} from '../../api/types';

/** App 版本展示值：与 mobile/package.json version 同步维护 */
export const APP_VERSION = '1.4.0-alpha';

/** 开源许可行文案（关于区固定行） */
export const LICENSE_LINE = '开源许可：MIT License';

/* ---------------- 服务器地址 ---------------- */

/** 地址格式校验：非空且以 http:// 或 https:// 开头（与登录页同规则）。 */
export function validateBaseUrl(raw: string): string | null {
  const url = raw.trim();
  if (!url) {
    return '请填写服务器地址';
  }
  if (!/^https?:\/\/.+/i.test(url)) {
    return '地址需以 http:// 或 https:// 开头';
  }
  return null;
}

export interface ServerSwitchDecision {
  /** 是否需要清 token 回登录页 */
  shouldSignOut: boolean;
  /** Toast 文案；null = 不弹 */
  toast: string | null;
}

/**
 * 改服务器地址后的动作决策：
 * 地址没变 → 只提示「未变化」，原地不动；
 * 变了   → 旧 token 属于旧实例必然作废，清 token 回登录页 + Toast 说明。
 */
export function decideServerSwitch(
  nextRaw: string,
  current: string,
): ServerSwitchDecision {
  const next = nextRaw.trim();
  if (next === current.trim()) {
    return {shouldSignOut: false, toast: '服务器地址未变化'};
  }
  return {
    shouldSignOut: true,
    toast: '服务器已切换，请重新登录',
  };
}

/* ---------------- 账号区 / 关于区展示归并 ---------------- */

/** 账号区主标题：昵称回退用户名（空串 = 数据还没到/拿不到） */
export function accountTitle(user: UserOut | null): string {
  return user?.nickname?.trim() || user?.username || '';
}

const ROLE_ADMIN = '管理员';
const ROLE_MEMBER = '成员';

/** 角色徽标文案：is_admin → 管理员 */
export function roleLabel(user: UserOut | null): string {
  if (!user) {
    return '…';
  }
  return user.is_admin ? ROLE_ADMIN : ROLE_MEMBER;
}

/** 头像字符：昵称/用户名首字符大写（ASCII 场景）；无数据给占位「?」 */
export function avatarChar(user: UserOut | null): string {
  const t = accountTitle(user);
  const ch = t ? t.charAt(0) : '?';
  return ch.toUpperCase();
}

/** 免打扰时段只读展示。来源: routers/me.py:138-146（null 对 = 关闭） */
export function formatQuietHours(
  start: number | null,
  end: number | null,
): string {
  if (start === null || end === null) {
    return '未开启';
  }
  const fmt = (m: number): string =>
    `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
  return `${fmt(start)} - ${fmt(end)}${start > end ? '（跨天）' : ''}`;
}
