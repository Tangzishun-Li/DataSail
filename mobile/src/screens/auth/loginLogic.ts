/**
 * DataSail 移动端 — 登录状态机（纯逻辑，A3）
 *
 * 从 LoginScreen 抽出的可测核心：登录表单校验 + 登录响应分流。
 * 屏幕组件只做渲染与事件转发，全部分支判定在这里，单测直接打本文件。
 *
 * 后端契约（backend/app/routers/auth.py）：
 *   - 成功        TokenResponse {access_token, token_type, must_change_password}  auth.py:254-258
 *   - 需 2FA      TwoFARequiredResponse {need_2fa:true, temp_token, username}    auth.py:223-228
 *   - 强制2FA策略  403 {code:'2fa_required', temp_token(purpose=2fa_setup)}       auth.py:231-249
 *                  （手机端首版不做 TOTP 绑定流程 → 归为 needs2faSetup 提示去 Web 端）
 *   - 锁定        423 + retry_after_seconds（ApiError.retryAfterSeconds 承载）    auth.py:163-170
 */

import type {TwoFARequiredResponse, UserOut} from '../../api/types';
import type {ApiError} from '../../api/client';

/** 登录表单字段 */
export interface LoginFormValues {
  serverUrl: string;
  username: string;
  password: string;
}

/** 表单校验错误（字段 → 文案）；空对象 = 全部通过 */
export type LoginFormErrors = Partial<Record<keyof LoginFormValues, string>>;

export function validateLoginForm(v: LoginFormValues): LoginFormErrors {
  const errors: LoginFormErrors = {};
  const url = v.serverUrl.trim();
  if (!url) {
    errors.serverUrl = '请填写服务器地址';
  } else if (!/^https?:\/\/.+/i.test(url)) {
    errors.serverUrl = '地址需以 http:// 或 https:// 开头';
  }
  if (!v.username.trim()) {
    errors.username = '请填写用户名';
  }
  if (!v.password) {
    errors.password = '请填写密码';
  }
  return errors;
}

/** 2FA 验证码本地预检：6-8 位数字字母（TOTP 6 位 / 备份码 8 位） */
export function validate2faCode(code: string): string | null {
  const c = code.trim();
  if (!c) {
    return '请输入验证码';
  }
  if (!/^[0-9A-Za-z]{6,8}$/.test(c)) {
    return '验证码应为 6-8 位数字或字母';
  }
  return null;
}

/* ---------------- 登录结果分流 ---------------- */

export type LoginStep =
  | /** 密码正确且无需 2FA：携带正式 token */ {
      kind: 'success';
      token: string;
      mustChangePassword: boolean;
    }
  /** 密码正确但启用了 TOTP：进入第二步输验证码 */
  | {kind: 'needs2fa'; tempToken: string; username: string}
  /** 强制 2FA 策略拦截且用户未绑定：引导去 Web 端绑定（auth.py:231-249） */
  | {kind: 'needs2faSetup'}
  /** 其余失败：带用户可读文案 */
  | {kind: 'error'; message: string};

/** 判定登录响应是「需 2FA」分支（need_2fa 字面量 true 是唯一判据） */
export function isTwoFARequired(
  res: unknown,
): res is TwoFARequiredResponse {
  return (
    typeof res === 'object' &&
    res !== null &&
    (res as {need_2fa?: unknown}).need_2fa === true
  );
}

/**
 * 把 login() 的 resolve/reject 结果归一为状态迁移指令。
 * err 传入 ApiError 实例时按 kind 细分网络/凭据/锁定文案。
 */
export function reduceLoginOutcome(
  res: unknown,
  err: ApiError | null,
): LoginStep {
  if (err) {
    // 强制 2FA 策略：403 + code=2fa_required（client.ts toApiError 取 detail 到 message）
    if (err.status === 403 && /2fa_required/i.test(err.message)) {
      return {kind: 'needs2faSetup'};
    }
    if (err.kind === 'network') {
      return {kind: 'error', message: err.message};
    }
    if (err.kind === 'server') {
      return {
        kind: 'error',
        message: `服务器开小差了（${err.status ?? ''}），请稍后重试`,
      };
    }
    // auth 类：凭据错 / 账号禁用 / 锁定（423 携带剩余秒数）
    if (err.retryAfterSeconds && err.retryAfterSeconds > 0) {
      const min = Math.ceil(err.retryAfterSeconds / 60);
      return {
        kind: 'error',
        message: `尝试次数过多，账号已锁定，约 ${min} 分钟后可重试`,
      };
    }
    return {kind: 'error', message: err.message};
  }
  if (isTwoFARequired(res)) {
    return {
      kind: 'needs2fa',
      tempToken: res.temp_token,
      username: res.username,
    };
  }
  const r = res as {access_token?: unknown; must_change_password?: unknown};
  if (typeof r?.access_token === 'string' && r.access_token) {
    return {
      kind: 'success',
      token: r.access_token,
      mustChangePassword: r.must_change_password === true,
    };
  }
  return {kind: 'error', message: '登录响应异常，请稍后重试'};
}

/** 启动分流：由 RootNavigator 的 bootstrap 消费（token 有无 → 初始路由） */
export type AuthPhase =
  | 'booting' /* 读 storage + me() 校验中 */
  | 'anonymous' /* 无 token 或校验失效 → AuthStack */
  | 'authenticated'; /* 校验通过 → MainTabs */

export function nextAuthPhase(token: string | null, meOk: boolean): AuthPhase {
  return token && meOk ? 'authenticated' : 'anonymous';
}

/** 设置页最小版展示用：UserOut → 昵称回退用户名 */
export function displayUsername(user: UserOut | null): string {
  return user?.nickname?.trim() || user?.username || '';
}
