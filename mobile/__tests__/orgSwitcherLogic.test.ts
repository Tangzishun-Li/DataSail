/**
 * orgspace P4-J 单测 — orgSwitcherLogic 纯逻辑（选项装配/展示名/切换裁决）。
 *
 * 零 IO：setCurrent/onSwitched 用 spy 注入，验证「同上下文不写存储、
 * 异上下文先持久化再刷新」的核心语义（00 文档 §7 切组织=改存储+刷新）。
 */

import type {Org} from '../src/api/orgs';
import {
  buildOrgOptions,
  currentContextLabel,
  currentContextRoleLabel,
  switchOrgContext,
  type SwitchDeps,
} from '../src/screens/dashboard/orgSwitcherLogic';

const ORGS: Org[] = [
  {id: 5, name: '市场组', slug: 'mkt', description: '', my_role: 'viewer', created_by: 1},
  {id: 2, name: '研发组', slug: 'dev', description: '流程共建', my_role: 'admin', created_by: 1},
];

function makeDeps(current: number | null): SwitchDeps & {
  setCurrent: jest.Mock;
  onSwitched: jest.Mock;
} {
  return {
    getCurrent: () => current,
    setCurrent: jest.fn().mockResolvedValue(undefined),
    onSwitched: jest.fn(),
  };
}

describe('buildOrgOptions 装配', () => {
  it('个人空间恒首位，组织按 id 稳定排序（乱序输入也稳定）', () => {
    const options = buildOrgOptions(ORGS);
    expect(options.map(o => o.orgId)).toEqual([null, 2, 5]);
    expect(options[0]).toMatchObject({name: '个人空间', role: null});
  });

  it('空组织列表只剩个人空间一项', () => {
    expect(buildOrgOptions([])).toEqual([
      {orgId: null, name: '个人空间', role: null},
    ]);
  });

  it('角色透传（my_role 原样进选项）', () => {
    const options = buildOrgOptions(ORGS);
    expect(options[1].role).toBe('admin');
    expect(options[2].role).toBe('viewer');
  });
});

describe('currentContextLabel / RoleLabel 展示解析', () => {
  it('null 恒显「个人空间」且无角色徽标', () => {
    expect(currentContextLabel(ORGS, null)).toBe('个人空间');
    expect(currentContextRoleLabel(ORGS, null)).toBeNull();
  });

  it('命中列表 → 组织名 + 角色中文徽标', () => {
    expect(currentContextLabel(ORGS, 5)).toBe('市场组');
    expect(currentContextRoleLabel(ORGS, 5)).toBe('只读');
    expect(currentContextRoleLabel(ORGS, 2)).toBe('管理员');
  });

  it('列表未命中（脏 id/已退组）兜底「组织 #id」且无角色', () => {
    expect(currentContextLabel([], 9)).toBe('组织 #9');
    expect(currentContextRoleLabel([], 9)).toBeNull();
  });
});

describe('switchOrgContext 切换裁决', () => {
  it('同上下文：不写存储只回调关闭', async () => {
    const deps = makeDeps(2);
    await switchOrgContext(2, deps);
    expect(deps.setCurrent).not.toHaveBeenCalled();
    expect(deps.onSwitched).toHaveBeenCalledTimes(1);
  });

  it('切到组织：先持久化再触发刷新（顺序即契约）', async () => {
    const deps = makeDeps(null);
    const order: string[] = [];
    deps.setCurrent.mockImplementation(async () => {
      order.push('set');
    });
    deps.onSwitched.mockImplementation(() => {
      order.push('refresh');
    });

    await switchOrgContext(5, deps);
    expect(deps.setCurrent).toHaveBeenCalledWith(5);
    expect(order).toEqual(['set', 'refresh']);
  });

  it('切回个人空间：持久化 null（清除存储）', async () => {
    const deps = makeDeps(5);
    await switchOrgContext(null, deps);
    expect(deps.setCurrent).toHaveBeenCalledWith(null);
    expect(deps.onSwitched).toHaveBeenCalledTimes(1);
  });

  it('存储抛异常时向上冒泡且不触发刷新（UI 侧自行关弹层兜底）', async () => {
    const deps = makeDeps(null);
    deps.setCurrent.mockRejectedValue(new Error('storage boom'));
    await expect(switchOrgContext(5, deps)).rejects.toThrow('storage boom');
    expect(deps.onSwitched).not.toHaveBeenCalled();
  });
});
