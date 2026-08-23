/**
 * DataSail 移动端 — 流程域三屏域容器（C1）
 *
 * 域内自持 native-stack（列表 → 详情 → 运行 三级栈，架构 §3），作为单个
 * 组件挂进 A3 的 TAB_FLOWS——不修改 navigation/**（轨道文本 §三所有权表：
 * navigation/** 属主 A3）。二级栈名复用冻结名 ROUTE_FLOW_DETAIL /
 * ROUTE_FLOW_RUN（§4.3），Android 物理返回键由嵌套栈天然 pop。
 *
 * 导航桥接：栈内首屏组件调用 useNavigation 拿到**本嵌套栈**的导航句柄，
 * 适配成 FlowsNav 契约下传。jest 环境（jest.setup.js 的导航模拟器不提供
 * useNavigation 导出）守卫降级为 noOpNav，三屏照常渲染可断言。
 */

import React from 'react';
import * as ReactNavigation from '@react-navigation/native';
import {createNativeStackNavigator} from '@react-navigation/native-stack';

import {ROUTE_FLOW_DETAIL, ROUTE_FLOW_RUN} from '../../navigation/routeNames';
import {noOpNav, type FlowsNav} from './nav';
import {FlowDetailScreen} from './FlowDetailScreen';
import {FlowRunScreen} from './FlowRunScreen';
import {FlowsListScreen} from './FlowsListScreen';

/* ---------------- 参数表与栈 ---------------- */

export type FlowsStackParamList = {
  /** 列表为嵌套栈首屏 */
  FlowsList: undefined;
  [ROUTE_FLOW_DETAIL]: {flowId: number};
  [ROUTE_FLOW_RUN]: {flowId: number};
};

const Stack = createNativeStackNavigator<FlowsStackParamList>();

/** 嵌套栈导航句柄的最小形状（只消费本域用到的两个方法）。 */
interface StackNavHandle {
  navigate: (name: string, params?: unknown) => void;
  goBack: () => void;
}

/**
 * 守卫式导航桥：真实环境返回嵌套栈导航适配器；
 * jest 模拟器缺 useNavigation 导出时降级 noOpNav（不抛错、可渲染）。
 * 经命名空间对象取 hook：模拟器缺该导出时为 undefined 而非导入错误。
 */
function useFlowsNavOrNoop(): FlowsNav {
  const navHook = (ReactNavigation as unknown as Record<string, unknown>)
    .useNavigation as ((...args: unknown[]) => StackNavHandle) | undefined;
  if (typeof navHook !== 'function') {
    return noOpNav;
  }
  // 本组件位于嵌套栈 Screen 内，navigate/goBack 都作用于该栈
  const nav = navHook();
  return {
    openDetail: (flowId: number) => nav.navigate(ROUTE_FLOW_DETAIL, {flowId}),
    openRun: (flowId: number) => nav.navigate(ROUTE_FLOW_RUN, {flowId}),
    back: () => nav.goBack(),
  };
}

/** 栈首屏绑定：拿导航句柄传给列表屏（卡片点击 → 详情）。 */
function ListBound(): React.JSX.Element {
  const nav = useFlowsNavOrNoop();
  return <FlowsListScreen nav={nav} />;
}

/** 二级屏路由参数读取：真实环境来自 navigate(params)。 */
function DetailBound({
  route,
}: {
  route?: {params?: {flowId?: number}};
}): React.JSX.Element {
  const nav = useFlowsNavOrNoop();
  return <FlowDetailScreen flowId={route?.params?.flowId ?? 0} nav={nav} />;
}

function RunBound({
  route,
}: {
  route?: {params?: {flowId?: number}};
}): React.JSX.Element {
  return <FlowRunScreen flowId={route?.params?.flowId ?? 0} />;
}

/** 嵌套栈 Screen children 收到的 props（只取 route.params）。 */
interface ScreenRouteProps {
  route?: {params?: {flowId?: number}};
}

/**
 * 域根组件：整体挂进 MainTabs 的「流程」Tab。
 * 屏幕用 children 函数形态以便把 route.params 显式传给受控 props。
 */
export function FlowsDomain(): React.JSX.Element {
  return (
    <Stack.Navigator
      initialRouteName="FlowsList"
      screenOptions={{headerShown: false}}>
      <Stack.Screen name="FlowsList" component={ListBound} />
      <Stack.Screen name={ROUTE_FLOW_DETAIL}>
        {(props?: ScreenRouteProps): React.JSX.Element => (
          <DetailBound route={props?.route} />
        )}
      </Stack.Screen>
      <Stack.Screen name={ROUTE_FLOW_RUN}>
        {(props?: ScreenRouteProps): React.JSX.Element => (
          <RunBound route={props?.route} />
        )}
      </Stack.Screen>
    </Stack.Navigator>
  );
}

export default FlowsDomain;
