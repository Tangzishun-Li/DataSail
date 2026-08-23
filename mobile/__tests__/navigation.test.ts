/**
 * A3 单测：导航分流纯逻辑（resolveInitialAuthPhase / decideBackPress /
 * 路由名冻结值）。
 *
 * resolveInitialAuthPhase 依赖 storage + api/auth：AsyncStorage 用官方 mock
 * （jest.setup.js 已全局替换，直接用其内存实现读写），api/auth.me 用 jest.mock。
 */
import {decideBackPress} from '../src/navigation/backHandler';
import {resolveInitialAuthPhase} from '../src/navigation/authGate';
import AsyncStorage from '@react-native-async-storage/async-storage';
import {
  ROUTE_LOGIN,
  ROUTE_MAIN_TABS,
  ROUTE_FLOW_DETAIL,
  ROUTE_FORM_FILL,
  TAB_DASHBOARD,
  TAB_FLOWS,
  TAB_MONITOR,
  TAB_SETTINGS,
} from '../src/navigation/routeNames';

jest.mock('../src/api/auth', () => ({
  me: jest.fn(),
  login: jest.fn(),
  logout: jest.fn(),
  verify2fa: jest.fn(),
  persistLoginSession: jest.fn(),
}));
const {me} = require('../src/api/auth') as {me: jest.Mock};

beforeEach(() => {
  me.mockReset();
  AsyncStorage.clear();
});

describe('resolveInitialAuthPhase（启动分流）', () => {
  it('无 token → anonymous（不发 me()）', async () => {
    await expect(resolveInitialAuthPhase()).resolves.toBe('anonymous');
    expect(me).not.toHaveBeenCalled();
  });

  it('有 token 且 me() 成功 → authenticated', async () => {
    await AsyncStorage.setItem('datasail_token', 'jwt-good');
    me.mockResolvedValue({id: 1, username: 'admin'});
    await expect(resolveInitialAuthPhase()).resolves.toBe('authenticated');
    expect(me).toHaveBeenCalledTimes(1);
  });

  it('有 token 但 me() 失效 → 清 token 回 anonymous', async () => {
    await AsyncStorage.setItem('datasail_token', 'jwt-stale');
    me.mockRejectedValue(new Error('401'));
    await expect(resolveInitialAuthPhase()).resolves.toBe('anonymous');
    // 失效 token 已被清掉
    await expect(AsyncStorage.getItem('datasail_token')).resolves.toBeNull();
  });
});

describe('decideBackPress（Android 返回键策略）', () => {
  it('栈内可 pop → 消费为退栈；栈底 → 交系统（不误退 App）', () => {
    expect(decideBackPress({canGoBack: true, inMainTabs: true})).toBe('pop');
    expect(decideBackPress({canGoBack: true, inMainTabs: false})).toBe('pop');
    expect(decideBackPress({canGoBack: false, inMainTabs: true})).toBe(
      'system',
    );
    expect(decideBackPress({canGoBack: false, inMainTabs: false})).toBe(
      'system',
    );
  });
});

describe('路由名冻结（轨道文本 §4.3，编排者会逐字核对）', () => {
  it('Login / MainTabs / 四 Tab / 栈名原样', () => {
    expect(ROUTE_LOGIN).toBe('Login');
    expect(ROUTE_MAIN_TABS).toBe('MainTabs');
    expect(TAB_DASHBOARD).toBe('Dashboard');
    expect(TAB_FLOWS).toBe('Flows');
    expect(TAB_MONITOR).toBe('Monitor');
    expect(TAB_SETTINGS).toBe('Settings');
    expect(ROUTE_FLOW_DETAIL).toBe('FlowDetail');
    expect(ROUTE_FORM_FILL).toBe('FormFill');
  });
});
