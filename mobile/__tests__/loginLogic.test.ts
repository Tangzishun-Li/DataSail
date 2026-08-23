/**
 * A3 单测：登录状态机纯逻辑（validateLoginForm / validate2faCode /
 * reduceLoginOutcome / nextAuthPhase / displayUsername）。
 */
import {
  displayUsername,
  isTwoFARequired,
  nextAuthPhase,
  reduceLoginOutcome,
  validate2faCode,
  validateLoginForm,
} from '../src/screens/auth/loginLogic';
import type {UserOut} from '../src/api/types';

describe('validateLoginForm', () => {
  it('全空：三个字段都报必填', () => {
    const errs = validateLoginForm({
      serverUrl: '',
      username: '',
      password: '',
    });
    expect(errs.serverUrl).toContain('请填写');
    expect(errs.username).toBeTruthy();
    expect(errs.password).toBeTruthy();
  });

  it('地址缺协议头：拦截 http(s):// 之外的形式', () => {
    const errs = validateLoginForm({
      serverUrl: '192.168.1.5:8000',
      username: 'a',
      password: 'b',
    });
    expect(errs.serverUrl).toContain('http');
    expect(errs.username).toBeUndefined();
    expect(errs.password).toBeUndefined();
  });

  it('合法输入：零错误', () => {
    const errs = validateLoginForm({
      serverUrl: 'http://192.168.1.5:8000',
      username: ' admin ',
      password: 'x',
    });
    expect(Object.keys(errs)).toHaveLength(0);
  });
});

describe('validate2faCode', () => {
  it('空码报错；6 位数字通过；8 位备份码通过；过长/带符号拒绝', () => {
    expect(validate2faCode('')).toContain('请输入');
    expect(validate2faCode('123456')).toBeNull();
    expect(validate2faCode('abcd1234')).toBeNull();
    expect(validate2faCode('12345')).toContain('6-8 位');
    expect(validate2faCode('1234567890')).toContain('6-8 位');
    expect(validate2faCode('12 456')).toContain('6-8 位');
  });
});

describe('isTwoFARequired / reduceLoginOutcome', () => {
  const TOKEN_RES = {
    access_token: 'jwt-1',
    token_type: 'bearer',
    must_change_password: false,
  };
  const TWOFA_RES = {
    need_2fa: true as const,
    temp_token: 'tmp-1',
    username: 'admin',
  };

  it('need_2fa 字面量判据', () => {
    expect(isTwoFARequired(TWOFA_RES)).toBe(true);
    expect(isTwoFARequired(TOKEN_RES)).toBe(false);
  });

  it('成功分支：取 access_token 与改密标志', () => {
    const step = reduceLoginOutcome(
      {...TOKEN_RES, must_change_password: true},
      null,
    );
    expect(step).toEqual({
      kind: 'success',
      token: 'jwt-1',
      mustChangePassword: true,
    });
  });

  it('需 2FA 分支：携带临时票据与用户名', () => {
    expect(reduceLoginOutcome(TWOFA_RES, null)).toEqual({
      kind: 'needs2fa',
      tempToken: 'tmp-1',
      username: 'admin',
    });
  });

  it('强制 2FA 策略（403 code=2fa_required）→ 引导去 Web 端绑定', () => {
    const err = {
      name: 'ApiError',
      message: '2fa_required',
      kind: 'client',
      status: 403,
    } as any;
    expect(reduceLoginOutcome(null, err)).toEqual({kind: 'needs2faSetup'});
  });

  it('网络错透传文案；服务端错带状态提示', () => {
    const net = {
      name: 'ApiError',
      message: '无法连接服务器，请检查服务器地址',
      kind: 'network',
    } as any;
    expect(reduceLoginOutcome(null, net).kind).toBe('error');
    expect(reduceLoginOutcome(null, net)).toMatchObject({
      message: '无法连接服务器，请检查服务器地址',
    });

    const srv = {
      name: 'ApiError',
      message: 'boom',
      kind: 'server',
      status: 502,
    } as any;
    expect(reduceLoginOutcome(null, srv)).toMatchObject({
      message: expect.stringContaining('502'),
    });
  });

  it('凭据错误透传后端 detail；423 锁定换算分钟', () => {
    const cred = {
      name: 'ApiError',
      message: '用户名或密码错误',
      kind: 'auth',
      status: 401,
    } as any;
    expect(reduceLoginOutcome(null, cred)).toEqual({
      kind: 'error',
      message: '用户名或密码错误',
    });

    const locked = {
      name: 'ApiError',
      message: '尝试次数过多',
      kind: 'auth',
      status: 423,
      retryAfterSeconds: 300,
    } as any;
    expect(reduceLoginOutcome(null, locked)).toEqual({
      kind: 'error',
      message: expect.stringContaining('约 5 分钟'),
    });
  });

  it('未知响应形状兜底为异常文案', () => {
    expect(reduceLoginOutcome({weird: true}, null).kind).toBe('error');
  });
});

describe('nextAuthPhase / displayUsername', () => {
  it('token 有效→authenticated；无 token 或校验失败→anonymous', () => {
    expect(nextAuthPhase('t', true)).toBe('authenticated');
    expect(nextAuthPhase(null, true)).toBe('anonymous');
    expect(nextAuthPhase('t', false)).toBe('anonymous');
  });

  it('昵称优先、回退用户名、空值空串', () => {
    const u = {
      id: 1,
      username: 'admin',
      nickname: '管理员',
      email: null,
      is_admin: true,
      is_active: true,
      created_at: null,
      last_login_at: null,
      last_login_ip: null,
      totp_enabled: false,
      require_2fa: false,
      password_min_length: 8,
      password_require_complex: true,
    } as UserOut;
    expect(displayUsername(u)).toBe('管理员');
    expect(displayUsername({...u, nickname: null})).toBe('admin');
    expect(displayUsername({...u, nickname: '   '})).toBe('admin');
    expect(displayUsername(null)).toBe('');
  });
});
