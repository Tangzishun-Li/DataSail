/**
 * DataSail 移动端 — 流程域导航契约（C1，域内私有）
 *
 * 三屏全部通过本契约做导航回调注入：真实环境由 FlowsDomain 提供，
 * jest 直接传 noOpNav 或 spy 对象断言调用。屏幕不 import @react-navigation
 * （jest.setup.js 的模拟器不提供 useNavigation，见 C1 卡 comment 的接线决策）。
 * 路由语义对齐轨道文本 §4.3 冻结名（ROUTE_FLOW_DETAIL/ROUTE_FLOW_RUN）。
 */

import {ROUTE_FLOW_DETAIL, ROUTE_FLOW_RUN} from '../../navigation/routeNames';

/** 域内视图键 = 冻结路由名（不另造字符串字面量）。 */
export const VIEW_FLOWS_LIST = 'FlowsList';
export const VIEW_FLOW_DETAIL = ROUTE_FLOW_DETAIL;
export const VIEW_FLOW_RUN = ROUTE_FLOW_RUN;

export type FlowsViewKey =
  | typeof VIEW_FLOWS_LIST
  | typeof VIEW_FLOW_DETAIL
  | typeof VIEW_FLOW_RUN;

export interface FlowsNav {
  /** 进流程详情（对应冻结栈名 FlowDetail, params {flowId}） */
  openDetail(flowId: number): void;
  /** 进运行记录（对应冻结栈名 FlowRun, params {flowId}） */
  openRun(flowId: number): void;
  /** 二级返回 */
  back(): void;
}

/** 无操作兜底：jest 渲染 / 导航上下文缺失时不抛错。 */
export const noOpNav: FlowsNav = {
  openDetail: () => undefined,
  openRun: () => undefined,
  back: () => undefined,
};
