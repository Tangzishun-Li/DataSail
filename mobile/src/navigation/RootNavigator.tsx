/**
 * DataSail 移动端 — 导航壳（A3，架构 §3）
 *
 * 结构：
 *   RootStack
 *     ├─ Auth      → AuthStack ─── Login
 *     └─ MainTabs  → 底部四 Tab：Dashboard | Flows | Monitor | Settings
 *
 * 登录态判定（架构 §3）：启动 getToken → me() 校验 → 有效进 MainTabs /
 * 失效清 token 进 AuthStack；运行期任意请求 401 → authEvents 订阅回调切回 AuthStack。
 * 路由名冻结：02-轨道文本.md §4.3（见 routeNames.ts）。
 */

import React, {useEffect, useRef, useState} from 'react';
import {StyleSheet, Text, View} from 'react-native';
import {NavigationContainer} from '@react-navigation/native';
import {createNativeStackNavigator} from '@react-navigation/native-stack';
import {createBottomTabNavigator} from '@react-navigation/bottom-tabs';

import {authEvents} from '../api/client';
import {EmptyState} from '../components/EmptyState';
import {colors, spacing} from '../theme';
import {resolveInitialAuthPhase} from './authGate';
import {
  ROUTE_LOGIN,
  ROUTE_MAIN_TABS,
  ROUTE_FORM_FILL,
  ROUTE_FORM_SUCCESS,
  ROUTE_INVITE_ACCEPT,
  TAB_DASHBOARD,
  TAB_FLOWS,
  TAB_MONITOR,
  TAB_SETTINGS,
} from './routeNames';
import {LoginScreen} from '../screens/auth/LoginScreen';
import {SettingsScreen} from '../screens/settings/SettingsScreen';
// C1 委托：流程域容器挂进「流程」Tab（screens/flows/** 属主，本文件只转发）
import {FlowsPlaceholder} from '../screens/PlaceholderScreens';
/* B1 接线（卡内已报备的最小跨属主编辑）：工作台/监控占位屏换实屏 + 监控角标 */
import {DashboardScreen} from '../screens/dashboard/DashboardScreen';
import {MonitorScreen} from '../screens/monitor/MonitorScreen';
import {MonitorTabBadge} from '../screens/monitor/MonitorTabBadge';
/* D1 接线：公开表单流两路由挂根栈（冷启动深链 /form/{token}） */
import {PublicFormFlow} from '../screens/forms/PublicFormFlow';
/* X3 接线：组织邀请接受屏挂根栈（冷启动深链 datasail://invite/{token}） */
import {InviteAcceptScreen} from '../screens/invites/InviteAcceptScreen';
import type {AuthPhase} from '../screens/auth/loginLogic';

/* ---------------- 类型 ---------------- */

/** AuthStack 参数表 */
export type AuthStackParamList = {
  [ROUTE_LOGIN]: undefined;
};

/** 根栈参数表（D1：公开表单流两路由挂根栈，不在 MainTabs 内；X3：邀请接受屏同） */
export type RootParamList = {
  Auth: undefined;
  [ROUTE_MAIN_TABS]: undefined;
  [ROUTE_FORM_FILL]: {token: string};
  [ROUTE_FORM_SUCCESS]: {token: string; responseId?: number};
  /** X3：深链 datasail://invite/{token} 的接受屏 */
  [ROUTE_INVITE_ACCEPT]: {token: string};
};

/** 底部四 Tab 参数表 */
export type MainTabParamList = {
  [TAB_DASHBOARD]: undefined;
  [TAB_FLOWS]: undefined;
  [TAB_MONITOR]: undefined;
  [TAB_SETTINGS]: undefined;
};

const RootStack = createNativeStackNavigator<RootParamList>();
const AuthNav = createNativeStackNavigator<AuthStackParamList>();
const Tabs = createBottomTabNavigator<MainTabParamList>();

export interface RootNavigatorProps {
  /** 测试注入：跳过真实 bootstrap（jest 环境无原生模块）；'form-flow'=公开表单流 */
  initialPhase?: NavigatorPhase;
  /**
   * D1：公开表单流参数（initialPhase='form-flow' 时必填）。
   * token 来自分享链接 /form/{token} 的深链/扫码入口。
   */
  initialFormToken?: string;
  /** X3：组织邀请流参数（initialPhase='invite-flow' 时必填）；token 来自 datasail://invite/{token} */
  initialInviteToken?: string;
}

/** 公开表单流阶段（AuthPhase 扩展，见 authGate 注释） */
export type NavigatorPhase = AuthPhase | 'form-flow' | 'invite-flow';

/* ---------------- 底部 Tab 元数据（首版文字符号图标，不引入图标库） ---------------- */

const TAB_META: Record<keyof MainTabParamList, {label: string; glyph: string}> =
  {
    [TAB_DASHBOARD]: {label: '工作台', glyph: '▦'},
    [TAB_FLOWS]: {label: '流程', glyph: '❏'},
    [TAB_MONITOR]: {label: '监控', glyph: '◉'},
    [TAB_SETTINGS]: {label: '我的', glyph: '☺'},
  };

function tabScreenOptions({
  route,
}: {
  route: {name: string};
}): {
  headerShown: boolean;
  tabBarActiveTintColor: string;
  tabBarInactiveTintColor: string;
  tabBarLabel: string;
  tabBarIcon: (p: {color: string; size: number}) => React.JSX.Element;
} {
  const meta = TAB_META[route.name as keyof MainTabParamList];
  return {
    headerShown: false,
    tabBarActiveTintColor: colors.primary,
    tabBarInactiveTintColor: colors.textSub,
    tabBarLabel: meta.label,
    tabBarIcon: ({color, size}) => (
      <View style={styles.tabGlyphBox}>
        <Text style={[styles.tabGlyph, {color, fontSize: size * 0.8}]}>
          {meta.glyph}
        </Text>
        {/* B1：监控 Tab 未读角标（只读展示，拉取失败静默隐藏） */}
        {route.name === TAB_MONITOR ? <MonitorTabBadge /> : null}
      </View>
    ),
  };
}

/* ---------------- 主组件 ---------------- */

export function RootNavigator({
  initialPhase,
  initialFormToken,
  initialInviteToken,
}: RootNavigatorProps): React.JSX.Element {
  const [phase, setPhase] = useState<NavigatorPhase>(
    initialPhase ?? 'booting',
  );
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // 启动分流：token 有无 + me() 校验（测试可注入跳过）
  useEffect(() => {
    if (initialPhase) {
      setPhase(initialPhase);
      return;
    }
    let alive = true;
    resolveInitialAuthPhase().then(p => {
      if (alive) {
        setPhase(p);
      }
    });
    return () => {
      alive = false;
    };
  }, [initialPhase]);

  // 401 全局拦截（架构 §3）：清登录态回 AuthStack（Toast 提示由各屏 ErrorView 承担文案）
  useEffect(() => {
    if (phase !== 'authenticated') {
      return;
    }
    const off = authEvents.onLogout(() => {
      if (mounted.current) {
        setPhase('anonymous');
      }
    });
    return off;
  }, [phase]);

  if (phase === 'booting') {
    return (
      <View style={styles.bootBox}>
        <EmptyState emoji="⏳" title="DataSail" hint="正在检查登录状态…" />
      </View>
    );
  }

  const onAuthenticated = () => setPhase('authenticated');
  const onSignedOut = () => setPhase('anonymous');

  // 每次渲染重建绑定组件：闭包捕获最新的 phase 切换回调
  const LoginBound = (): React.JSX.Element => (
    <LoginScreen onAuthenticated={onAuthenticated} />
  );
  const SettingsBound = (): React.JSX.Element => (
    <SettingsScreen onSignedOut={onSignedOut} />
  );

  /**
   * 公开表单流绑定（D1）：FormFill/FormSuccess 两路由共享一个 PublicFormFlow
   * 实例语义——token 从路由参数取；「完成」在公开流里没有上级页面可退，
   * 收尾动作交由启动入口（深链/扫码场景由入口页决定，首版回 AuthStack）。
   * 路由参数经 route.params 透传（轨道文本 §4.3 params:{token}）。
   */
  const makePublicFormFlow =
    (params: {token: string; responseId?: number} | undefined) =>
    (): React.JSX.Element => (
      <PublicFormFlow
        token={params?.token ?? initialFormToken ?? ''}
        onExit={() => setPhase('anonymous')}
      />
    );

  /** 公开流路由参数（真实导航由 route.params 注入；测试/首版走 prop） */
  const formFlowParams = initialFormToken
    ? {token: initialFormToken}
    : undefined;

  /**
   * 邀请接受屏绑定（X3）：datasail://invite/{token} 唤起后挂根栈独立路由。
   * 已登录 → 屏内一键接受，onAccepted 进主界面；未登录 → onGoLogin 切
   * AuthStack（登录完成由既有 LoginScreen 回调接管，回主界面后组织已生效）。
   */
  const makeInviteAccept =
    (params: {token: string} | undefined) =>
    (): React.JSX.Element => (
      <InviteAcceptScreen
        token={params?.token ?? initialInviteToken ?? ''}
        onAccepted={onAuthenticated}
        onGoLogin={onSignedOut}
      />
    );

  const inviteFlowParams = initialInviteToken
    ? {token: initialInviteToken}
    : undefined;

  return (
    <NavigationContainer>
      <RootStack.Navigator screenOptions={{headerShown: false}}>
        {phase === 'anonymous' ? (
          <RootStack.Screen name="Auth">
            {(): React.JSX.Element => (
              <AuthNav.Navigator>
                <AuthNav.Screen name={ROUTE_LOGIN} component={LoginBound} />
              </AuthNav.Navigator>
            )}
          </RootStack.Screen>
        ) : phase === 'form-flow' ? (
          /* D1：公开表单流（token 由深链/扫码入口注入 params；测试可走
             initialParams。挂根栈独立路由，不在 MainTabs 四 Tab 内） */
          <>
            <RootStack.Screen
              name={ROUTE_FORM_FILL}
              component={makePublicFormFlow(formFlowParams)}
            />
            <RootStack.Screen
              name={ROUTE_FORM_SUCCESS}
              component={makePublicFormFlow(formFlowParams)}
            />
          </>
        ) : phase === 'invite-flow' ? (
          /* X3：组织邀请流（datasail://invite/{token} 冷启动挂载，同公开流口径） */
          <RootStack.Screen
            name={ROUTE_INVITE_ACCEPT}
            component={makeInviteAccept(inviteFlowParams)}
          />
        ) : (
          <RootStack.Screen name={ROUTE_MAIN_TABS}>
            {(): React.JSX.Element => (
              <Tabs.Navigator screenOptions={tabScreenOptions}>
                <Tabs.Screen
                  name={TAB_DASHBOARD}
                  component={DashboardScreen}
                />
                <Tabs.Screen name={TAB_FLOWS} component={FlowsPlaceholder} />
                <Tabs.Screen
                  name={TAB_MONITOR}
                  component={MonitorScreen}
                />
                <Tabs.Screen name={TAB_SETTINGS} component={SettingsBound} />
              </Tabs.Navigator>
            )}
          </RootStack.Screen>
        )}
      </RootStack.Navigator>
    </NavigationContainer>
  );
}

const styles = StyleSheet.create({
  bootBox: {
    flex: 1,
    backgroundColor: colors.bg,
    justifyContent: 'center',
    paddingVertical: spacing.xl * 2,
  },
  tabGlyphBox: {
    alignItems: 'center',
    justifyContent: 'center',
  },
  tabGlyph: {
    fontWeight: '600',
  },
});

export default RootNavigator;
