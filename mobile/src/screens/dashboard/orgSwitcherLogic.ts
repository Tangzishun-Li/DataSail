/**
 * DataSail 移动端 — 组织切换纯逻辑（orgspace P4-J）
 *
 * 与视图解耦便于单测（同 loginLogic/dashboardLogic 模式）：
 * 选项装配 / 展示名与角色徽标解析 / 切换后果裁决。
 * 存储副作用（setCurrentOrgId）由 OrgSwitcher 注入执行——本文件零 IO。
 * 契约来源：00 文档 §6 GET /api/orgs → {orgs:[...]}；§7 切组织=改存储+刷新。
 */

import type {Org, OrgRole} from '../../api/orgs';

/** 切换器单个可选项（个人空间 + 我参与的组织） */
export interface OrgOption {
  /** null = 个人空间（恒在首位，对齐 Web OrgSwitcher） */
  orgId: number | null;
  name: string;
  role: OrgRole | null;
}

/** 触发一次上下文切换的最小动作集（OrgSwitcher 注入真实实现；测试注入 spy） */
export interface SwitchDeps {
  getCurrent: () => number | null;
  setCurrent: (orgId: number | null) => Promise<void>;
  onSwitched: () => void;
}

/** 装配下拉选项：个人空间恒首位，组织按 id 稳定排序（与 Web 端渲染顺序一致）。 */
export function buildOrgOptions(orgs: Org[]): OrgOption[] {
  const sorted = [...orgs].sort((a, b) => a.id - b.id);
  return [
    {orgId: null, name: '个人空间', role: null},
    ...sorted.map(o => ({orgId: o.id, name: o.name, role: o.my_role})),
  ];
}

/**
 * 当前上下文展示名。无列表数据/未登录兜底「组织 #id」
 * （对齐 Web currentLabel；个人空间恒显「个人空间」）。
 */
export function currentContextLabel(
  orgs: Org[],
  currentId: number | null,
): string {
  if (currentId === null) {
    return '个人空间';
  }
  return orgs.find(o => o.id === currentId)?.name ?? `组织 #${currentId}`;
}

/** 当前上下文的角色徽标文案；个人空间/角色缺失返回 null（不渲染徽标）。 */
export function currentContextRoleLabel(
  orgs: Org[],
  currentId: number | null,
): string | null {
  if (currentId === null) {
    return null;
  }
  const role = orgs.find(o => o.id === currentId)?.my_role;
  if (!role) {
    return null;
  }
  const labels: Record<OrgRole, string> = {
    owner: '所有者',
    admin: '管理员',
    editor: '编辑者',
    viewer: '只读',
  };
  return labels[role];
}

/**
 * 切换动作：同上下文直接关弹层不写存储；
 * 不同上下文先持久化再触发刷新回调（onSwitched 负责让已挂载的
 * useApiQuery 全量重拉——RN 无 window.location.reload()，等价语义）。
 */
export async function switchOrgContext(
  target: number | null,
  deps: SwitchDeps,
): Promise<void> {
  if (target === deps.getCurrent()) {
    deps.onSwitched();
    return;
  }
  await deps.setCurrent(target);
  deps.onSwitched();
}
