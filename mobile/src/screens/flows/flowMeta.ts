/**
 * DataSail 移动端 — 流程域纯逻辑映射（C1，screens/flows 私有）
 *
 * 节点类型中文徽标对照 frontend/src/types.ts:893-915 NODE_META（桌面端事实
 * 契约；移动端只取 label/category 两项做只读摘要）；运行状态文案与徽标色
 * 对照 StatusBadge.badgeToneForStatus 的色调口径。全部纯函数，单测直打。
 */

import type {FlowNodeRef} from '../../api/types';

/** 节点类型 → 中文名（缺省兜底「其他」）。来源: frontend/src/types.ts:894-914 */
export const NODE_TYPE_LABEL: Record<string, string> = {
  start: '开始',
  sql_source: '数据查询',
  http_source: 'HTTP 请求',
  csv_source: 'CSV 数据',
  excel_source: 'Excel 数据',
  constant: '常量数据',
  join: '表连接',
  union: '集合运算',
  transform: '数据转换',
  script: '脚本',
  branch: '条件分支',
  chart: '图表',
  validate: '数据校验',
  window: '窗口函数',
  subflow: '子流程',
  notify: '消息推送',
  output: '输出',
  note: '便签',
  form_source: '表单数据',
};

/** 节点分类 → 分组名。来源: frontend/src/types.ts:28 NodeCategory + :917-921 */
export const NODE_CATEGORY_LABEL: Record<string, string> = {
  input: '输入',
  process: '处理',
  output: '输出',
};

/** 节点类型 → 分类（NODE_META.category；未知类型按「处理」归类展示）。 */
export const NODE_CATEGORY_OF: Record<string, string> = {
  start: 'input',
  sql_source: 'input',
  http_source: 'input',
  csv_source: 'input',
  excel_source: 'input',
  constant: 'input',
  form_source: 'input',
  join: 'process',
  union: 'process',
  transform: 'process',
  script: 'process',
  branch: 'process',
  validate: 'process',
  window: 'process',
  subflow: 'process',
  notify: 'process',
  note: 'process',
  chart: 'output',
  output: 'output',
};

/** 节点摘要行：名称（用户 label）+ 类型徽标文案。 */
export interface FlowNodeSummary {
  id: string;
  label: string;
  /** 类型中文名（如「数据查询」） */
  typeLabel: string;
  /** 分组中文名（输入/处理/输出） */
  categoryLabel: string;
}

/** DSL.nodes → 摘要行列表（label 缺省回退节点 id，同桌面画布行为）。 */
export function summarizeNodes(nodes: FlowNodeRef[] | null | undefined): FlowNodeSummary[] {
  if (!Array.isArray(nodes)) {
    return [];
  }
  return nodes.map(n => ({
    id: String(n.id ?? ''),
    label: String(n.label || n.id || ''),
    typeLabel: NODE_TYPE_LABEL[n.type] ?? '其他',
    categoryLabel: NODE_CATEGORY_LABEL[NODE_CATEGORY_OF[n.type] ?? ''] ?? '处理',
  }));
}

/**
 * 运行状态 → 中文徽标文案。
 * 状态口径来源: backend/app/routers/runs.py:203（ok/error/rate_limited）
 * + flows.py:1129（cancelled）+ runner L2 先落 running 行。
 */
export function runStatusLabel(status: string | null | undefined): string {
  switch ((status ?? '').toLowerCase()) {
    case 'ok':
      return '成功';
    case 'error':
      return '失败';
    case 'running':
      return '运行中';
    case 'cancelled':
    case 'canceled':
      return '已取消';
    case 'rate_limited':
      return '限流';
    default:
      return status ? String(status) : '未知';
  }
}

/** 运行耗时：ms → 人读文案（<1s 显示毫秒，≥1s 一位小数秒；空 = —）。 */
export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) {
    return '—';
  }
  if (ms < 1000) {
    return `${Math.round(ms)} ms`;
  }
  return `${(ms / 1000).toFixed(1)} s`;
}

/** 触发结果横幅文案：HTTP 成功但业务失败（K2）→ 失败文案。 */
export function runResultBanner(res: {
  error: string | null;
}): {ok: boolean; text: string} {
  if (res.error) {
    return {ok: false, text: `运行失败：${res.error}`};
  }
  return {ok: true, text: '运行成功'};
}
