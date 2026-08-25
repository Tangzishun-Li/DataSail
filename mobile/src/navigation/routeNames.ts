/**
 * DataSail 移动端 — 导航路由名（A3 冻结，各屏消费）
 *
 * 冻结来源：docs/iterations/android-app/02-轨道文本.md §4.3：
 *   Login / MainTabs(Tabs: Dashboard|Flows|Monitor|Settings)
 *   栈名：FlowDetail({flowId}) / FlowRun({flowId}) / FormFill({token}) / FormSuccess({token})
 * M1 各卡（C1/B1/D1）只允许 import 本文件消费名字，不得另造字符串字面量。
 */

/** AuthStack */
export const ROUTE_LOGIN = 'Login';

/** MainTabs 容器路由名（RootNavigator 栈层） */
export const ROUTE_MAIN_TABS = 'MainTabs';

/** 底部四 Tab 名（架构 §3：工作台/流程/监控/我的） */
export const TAB_DASHBOARD = 'Dashboard';
export const TAB_FLOWS = 'Flows';
export const TAB_MONITOR = 'Monitor';
export const TAB_SETTINGS = 'Settings';

/** 独立栈路由（公开流 / 二级栈，M1 挂载） */
export const ROUTE_FLOW_DETAIL = 'FlowDetail'; // params: {flowId: string}
export const ROUTE_FLOW_RUN = 'FlowRun'; // params: {flowId: string}
export const ROUTE_FORM_FILL = 'FormFill'; // params: {token: string}
export const ROUTE_FORM_SUCCESS = 'FormSuccess'; // params: {token: string}

/** X3：组织邀请接受屏（根栈独立路由，深链 datasail://invite/{token} 挂载） */
export const ROUTE_INVITE_ACCEPT = 'InviteAccept'; // params: {token: string}
