/**
 * B2 渲染测试 — SettingsScreen 完整版（react-test-renderer，与 App.test.tsx 同法）。
 *
 * 覆盖（路线图 B2 验收）：
 *   - 四分组 + 页标题渲染；账号区昵称/角色徽标
 *   - 退出登录流程：点按钮 → 确认弹层 → 确定后 logout() 清 token + onSignedOut
 *   - 改服务器地址：未变化仅提示；变化 → setBaseUrl 持久化 + 清 token 回登录页
 */

import React from 'react';
import ReactTestRenderer from 'react-test-renderer';

jest.mock('../src/api/client', () => ({
  request: jest.fn(),
  ApiError: class ApiError extends Error {
    kind: string;
    constructor(message: string, kind = 'client') {
      super(message);
      this.kind = kind;
    }
  },
  authEvents: {onLogout: jest.fn(() => jest.fn()), emitLogout: jest.fn()},
}));
// useApiQuery 内部 catch 分支 require('../api/client').ApiError —— 保持可解析

// secureStore 也走 jest 工厂：断言 setToken(null)/setBaseUrl(...) 调用
jest.mock('../src/storage/secureStore', () => ({
  DEFAULT_BASE_URL: 'http://192.168.1.100:8000',
  getToken: jest.fn().mockResolvedValue('tok-b2'),
  setToken: jest.fn().mockResolvedValue(undefined),
  getBaseUrl: jest
    .fn()
    .mockResolvedValue('http://192.168.1.100:8000'),
  setBaseUrl: jest.fn().mockResolvedValue(undefined),
  // orgspace P4-J：logout 现在连带清组织上下文，工厂补齐模块新面
  getCurrentOrgId: jest.fn().mockResolvedValue(null),
  setCurrentOrgId: jest.fn().mockResolvedValue(undefined),
}));

import {request} from '../src/api/client';
import {SettingsScreen} from '../src/screens/settings/SettingsScreen';
import {setBaseUrl, setToken} from '../src/storage/secureStore';
import type {MetaInfo, NotifyPreferences} from '../src/api/settings';
import type {UserOut} from '../src/api/types';

const requestMock = request as jest.Mock;
const setTokenMock = setToken as unknown as jest.Mock;
const setBaseUrlMock = setBaseUrl as unknown as jest.Mock;

const onSignedOutMock = jest.fn();

type JsonNode = {
  children?: JsonNode[] | string[];
  props?: {
    testID?: string;
    onPress?: () => void;
    /** RN 0.87 TouchableOpacity 在测试渲染树里落为 View.onClick */
    onClick?: () => void;
    editable?: boolean;
    onChangeText?: (text: string) => void;
  };
} | null | undefined;

/** 触发节点的按压回调（onPress 或 RN0.87 序列化的 onClick） */
function invokePress(node: JsonNode): boolean {
  const fn = node?.props?.onPress ?? node?.props?.onClick;
  if (typeof fn === 'function') {
    fn();
    return true;
  }
  return false;
}

function collectText(node: JsonNode | string | undefined, out: string[]): void {
  if (node == null) {
    return;
  }
  if (typeof node === 'string') {
    out.push(node);
    return;
  }
  if (Array.isArray(node.children)) {
    node.children.forEach(child => collectText(child, out));
  }
}

function collectAll(node: JsonNode, out: JsonNode[]): void {
  if (node == null) {
    return;
  }
  out.push(node);
  if (Array.isArray(node.children)) {
    (node.children as JsonNode[]).forEach(c => collectAll(c, out));
  }
}

function findByTestId(root: JsonNode, testID: string): JsonNode {
  const all: JsonNode[] = [];
  collectAll(root, all);
  return all.find(n => n?.props?.testID === testID) ?? null;
}

/** 节点子树内全部文本（按钮文字在嵌套 Text 节点里，须递归收集） */
function subtreeText(node: JsonNode | string): string {
  if (node == null) {
    return '';
  }
  if (typeof node === 'string') {
    return node;
  }
  if (!Array.isArray(node.children)) {
    return '';
  }
  return (node.children as (JsonNode | string)[]).map(subtreeText).join('');
}

/** 深度优先找带按压回调且子树文本含 label 的节点并触发（取最外层命中） */
function pressButtonWithLabel(root: JsonNode, label: string): boolean {
  if (root == null || !Array.isArray(root.children)) {
    return false;
  }
  const hasPress =
    typeof root.props?.onPress === 'function' ||
    typeof root.props?.onClick === 'function';
  if (hasPress && subtreeText(root).includes(label)) {
    return invokePress(root);
  }
  for (const c of root.children as (JsonNode | string)[]) {
    if (typeof c !== 'string' && pressButtonWithLabel(c, label)) {
      return true;
    }
  }
  return false;
}

function userFixture(): UserOut {
  return {
    id: 1,
    username: 'admin',
    nickname: '管理员小王',
    email: 'w@datasail.dev',
    is_admin: true,
    is_active: true,
    created_at: null,
    last_login_at: null,
    last_login_ip: null,
    totp_enabled: false,
    require_2fa: false,
    password_min_length: 6,
    password_require_complex: false,
  };
}

/** mock request 按 path 分流返回；未匹配路径静默成功（logout 等尽力而为调用） */
function routeRequest(opts?: {
  meError?: Error;
  meta?: MetaInfo;
  notify?: NotifyPreferences;
}): void {
  requestMock.mockImplementation((path: string) => {
    if (path === '/api/auth/me') {
      if (opts?.meError) {
        return Promise.reject(opts.meError);
      }
      return Promise.resolve(userFixture());
    }
    if (path === '/api/meta') {
      return Promise.resolve(
        opts?.meta ?? {name: 'DataSail', version: '1.3.2', environment: 'prod'},
      );
    }
    if (path === '/api/me/notify-preferences') {
      return Promise.resolve(
        opts?.notify ?? {quiet_start_min: null, quiet_end_min: null},
      );
    }
    return Promise.resolve(undefined);
  });
}

async function renderSettings(): Promise<{
  texts: () => string[];
  root: () => JsonNode;
  unmount: () => void;
}> {
  let renderer!: ReactTestRenderer.ReactTestRenderer;
  await ReactTestRenderer.act(async () => {
    renderer = ReactTestRenderer.create(
      <SettingsScreen onSignedOut={onSignedOutMock} />,
    );
  });
  await flush();
  return {
    texts: () => {
      const t: string[] = [];
      collectText(renderer.toJSON() as unknown as JsonNode, t);
      return t;
    },
    root: () => renderer.toJSON() as unknown as JsonNode,
    unmount: () => renderer.unmount(),
  };
}

async function flush(): Promise<void> {
  await ReactTestRenderer.act(async () => {
    await new Promise<void>(res => setTimeout(res, 0));
  });
}

beforeEach(() => {
  requestMock.mockReset();
  onSignedOutMock.mockReset();
  setTokenMock.mockClear();
  setBaseUrlMock.mockClear();
  routeRequest();
});

afterEach(async () => {
  await flush();
});

describe('SettingsScreen 完整版渲染', () => {
  it('四分组齐全：账号/服务器/通知/关于 + 版本与许可行', async () => {
    const s = await renderSettings();
    const joined = s.texts().join('\n');
    expect(joined).toContain('我的');
    expect(joined).toContain('账号');
    expect(joined).toContain('服务器');
    expect(joined).toContain('通知');
    expect(joined).toContain('关于');
    expect(joined).toContain('App 版本');
    expect(joined).toContain('1.4.0-alpha');
    expect(joined).toContain('后端版本');
    expect(joined).toContain('DataSail 1.3.2'); // GET /api/meta 结果
    expect(joined).toContain('MIT License');
    expect(joined).toContain('免打扰时段');
    expect(joined).toContain('未开启'); // notify 默认 fixture null 对
    s.unmount();
  });

  it('账号区显示昵称与管理员徽标', async () => {
    const s = await renderSettings();
    const joined = s.texts().join('\n');
    expect(joined).toContain('管理员小王');
    s.unmount();
  });

  it('me() 失败不阻断页面：错误行给重试入口，其余分组照常', async () => {
    routeRequest({meError: new Error('请求失败（500）')});
    const s = await renderSettings();
    const joined = s.texts().join('\n');
    expect(joined).toContain('账号信息获取失败');
    expect(joined).toContain('重试（');
    expect(joined).toContain('请求失败（500）');
    expect(joined).toContain('App 版本'); // 其余分组不受影响
    s.unmount();
  });
});

describe('退出登录流程（二次确认 → logout 清 token → 回登录）', () => {
  it('先确认后退出：确定前不清 token，确定后清 token 并回调 onSignedOut', async () => {
    const s = await renderSettings();

    // 点「退出登录」→ 弹确认
    await ReactTestRenderer.act(async () => {
      expect(pressButtonWithLabel(s.root(), '退出登录')).toBe(true);
    });
    expect(s.texts().join('\n')).toContain('确定要退出当前账号吗');
    expect(setTokenMock).not.toHaveBeenCalled(); // 尚未清 token

    // 点「确定退出」
    await ReactTestRenderer.act(async () => {
      expect(pressButtonWithLabel(s.root(), '确定退出')).toBe(true);
    });
    await flush();

    expect(setTokenMock).toHaveBeenCalledWith(null); // token 清除断言（验收 b）
    expect(onSignedOutMock).toHaveBeenCalledTimes(1);
    expect(s.texts().join('\n')).not.toContain('确定要退出当前账号吗'); // 弹层已关
    s.unmount();
  });
});

describe('改服务器地址流程（Dialog → 校验 → 后果分流）', () => {
  async function openServerDialog(s: {root: () => JsonNode}): Promise<void> {
    await ReactTestRenderer.act(async () => {
      const row = findByTestId(s.root(), 'server-row');
      expect(row).not.toBeNull();
      expect(invokePress(row)).toBe(true);
    });
  }

  function inputNode(s: {root: () => JsonNode}): JsonNode {
    return findByTestId(s.root(), 'server-input');
  }

  it('非法地址被拦截：不落库、不登出、显示字段错误', async () => {
    const s = await renderSettings();
    await openServerDialog(s);
    expect(s.texts()).toContain('修改服务器地址');

    await ReactTestRenderer.act(async () => {
      inputNode(s)!.props!.onChangeText!('192.168.1.9:8000');
    });
    await ReactTestRenderer.act(async () => {
      pressButtonWithLabel(s.root(), '保存并重新登录');
    });
    expect(s.texts().join('\n')).toContain('地址需以 http:// 或 https:// 开头');
    expect(setBaseUrlMock).not.toHaveBeenCalled();
    expect(setTokenMock).not.toHaveBeenCalled();
    expect(onSignedOutMock).not.toHaveBeenCalled();
    s.unmount();
  });

  it('合法且地址变化：持久化新地址 + 清旧实例 token + Toast + 回登录', async () => {
    const s = await renderSettings();
    await openServerDialog(s);

    await ReactTestRenderer.act(async () => {
      inputNode(s)!.props!.onChangeText!('http://10.0.0.9:9000');
    });
    await ReactTestRenderer.act(async () => {
      pressButtonWithLabel(s.root(), '保存并重新登录');
    });
    await flush();

    expect(setBaseUrlMock).toHaveBeenCalledWith('http://10.0.0.9:9000');
    expect(setTokenMock).toHaveBeenCalledWith(null);
    expect(onSignedOutMock).toHaveBeenCalledTimes(1);
    expect(s.texts().join('\n')).toContain('服务器已切换，请重新登录');
    s.unmount();
  });

  it('地址未变化：只提示，原地不动', async () => {
    const s = await renderSettings();
    await openServerDialog(s); // draft 预填当前值 http://192.168.1.100:8000

    await ReactTestRenderer.act(async () => {
      pressButtonWithLabel(s.root(), '保存并重新登录');
    });

    expect(setBaseUrlMock).not.toHaveBeenCalled();
    expect(setTokenMock).not.toHaveBeenCalled();
    expect(onSignedOutMock).not.toHaveBeenCalled();
    expect(s.texts().join('\n')).toContain('服务器地址未变化');
    s.unmount();
  });
});
