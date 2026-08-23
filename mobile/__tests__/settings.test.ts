/**
 * B2 单测 — 设置页纯逻辑 + API 路径（settingsLogic.ts / settings.ts）。
 *
 * 覆盖（路线图 B2 验收）：
 *   - 地址格式校验：http(s):// 开头才放行
 *   - 改地址后果分流：未变化原地提示；变化 → 清 token 回登录页决策
 *   - me/meta 展示归并：昵称回退用户名、角色徽标、头像字符
 *   - 免打扰时段格式化（null 对 = 未开启；跨天标注）
 *   - settings.ts 请求路径与方法与 backend 源码一致
 */

import {
  accountTitle,
  avatarChar,
  decideServerSwitch,
  formatQuietHours,
  LICENSE_LINE,
  APP_VERSION,
  roleLabel,
  validateBaseUrl,
} from '../src/screens/settings/settingsLogic';
import {getMeta, getNotifyPreferences} from '../src/api/settings';
import type {UserOut} from '../src/api/types';

jest.mock('../src/api/client', () => ({
  request: jest.fn(),
}));

import {request} from '../src/api/client';
const requestMock = request as jest.Mock;

function user(overrides: Partial<UserOut> = {}): UserOut {
  return {
    id: 1,
    username: 'admin',
    nickname: null,
    email: null,
    is_admin: true,
    is_active: true,
    created_at: null,
    last_login_at: null,
    last_login_ip: null,
    totp_enabled: false,
    require_2fa: false,
    password_min_length: 6,
    password_require_complex: false,
    ...overrides,
  };
}

describe('validateBaseUrl 地址格式校验', () => {
  it('合法：http:// 与 https:// 开头', () => {
    expect(validateBaseUrl('http://192.168.1.100:8000')).toBeNull();
    expect(validateBaseUrl('https://datasail.example.com')).toBeNull();
    expect(validateBaseUrl('  http://10.0.0.2:8000  ')).toBeNull();
  });

  it('非法：空串 / 缺协议 / ftp 等一律拒绝并给文案', () => {
    expect(validateBaseUrl('')).toBe('请填写服务器地址');
    expect(validateBaseUrl('   ')).toBe('请填写服务器地址');
    expect(validateBaseUrl('192.168.1.5:8000')).toBe(
      '地址需以 http:// 或 https:// 开头',
    );
    expect(validateBaseUrl('ftp://x')).toBe('地址需以 http:// 或 https:// 开头');
    expect(validateBaseUrl('https://')).toBe(
      '地址需以 http:// 或 https:// 开头',
    );
  });
});

describe('decideServerSwitch 改地址后果分流', () => {
  it('地址未变化：不登出，仅提示', () => {
    const d = decideServerSwitch(' http://a:8000 ', 'http://a:8000');
    expect(d.shouldSignOut).toBe(false);
    expect(d.toast).toBe('服务器地址未变化');
  });

  it('地址变化：清 token 回登录页 + Toast 说明', () => {
    const d = decideServerSwitch('http://b:9000', 'http://a:8000');
    expect(d.shouldSignOut).toBe(true);
    expect(d.toast).toContain('重新登录');
  });

  it('空白差异不算变化；大小写差异算变化', () => {
    expect(decideServerSwitch('http://a:8000', 'http://a:8000 ').shouldSignOut).toBe(false);
    expect(decideServerSwitch('HTTP://a:8000', 'http://a:8000').shouldSignOut).toBe(true);
  });
});

describe('账号区展示归并', () => {
  it('昵称优先回退用户名，空数据给空串', () => {
    expect(accountTitle(user({nickname: '老王'}))).toBe('老王');
    expect(accountTitle(user({nickname: '  '}))).toBe('admin');
    expect(accountTitle(null)).toBe('');
  });

  it('角色徽标：is_admin → 管理员，普通用户 → 成员', () => {
    expect(roleLabel(user({is_admin: true}))).toBe('管理员');
    expect(roleLabel(user({is_admin: false}))).toBe('成员');
    expect(roleLabel(null)).toBe('…');
  });

  it('头像字符取首字符大写；无数据给 ?', () => {
    expect(avatarChar(user({nickname: 'wang'}))).toBe('W');
    expect(avatarChar(user({nickname: null, username: 'admin'}))).toBe('A');
    expect(avatarChar(null)).toBe('?');
  });
});

describe('formatQuietHours 免打扰只读展示', () => {
  it('null 对 = 未开启', () => {
    expect(formatQuietHours(null, null)).toBe('未开启');
    expect(formatQuietHours(null, 420)).toBe('未开启');
  });

  it('分钟数 → HH:MM 区间', () => {
    expect(formatQuietHours(22 * 60, 7 * 60)).toBe('22:00 - 07:00（跨天）');
    expect(formatQuietHours(12 * 60 + 30, 13 * 60)).toBe('12:30 - 13:00');
  });

  it('版本/许可常量与 package.json 口径一致', () => {
    expect(APP_VERSION).toBe('1.4.0-alpha');
    expect(LICENSE_LINE).toContain('MIT');
  });
});

describe('settings.ts 契约（路径对照 backend 源码）', () => {
  beforeEach(() => {
    requestMock.mockReset();
  });

  it('getMeta → GET /api/meta（meta.py:78-82）', async () => {
    requestMock.mockResolvedValue({
      name: 'DataSail',
      version: '1.3.2',
      environment: 'prod',
    });
    await expect(getMeta()).resolves.toEqual({
      name: 'DataSail',
      version: '1.3.2',
      environment: 'prod',
    });
    expect(requestMock).toHaveBeenCalledWith('/api/meta');
  });

  it('getNotifyPreferences → GET /api/me/notify-preferences（me.py:138-146）', async () => {
    requestMock.mockResolvedValue({quiet_start_min: 1320, quiet_end_min: 420});
    await expect(getNotifyPreferences()).resolves.toEqual({
      quiet_start_min: 1320,
      quiet_end_min: 420,
    });
    expect(requestMock).toHaveBeenCalledWith('/api/me/notify-preferences');
  });
});
