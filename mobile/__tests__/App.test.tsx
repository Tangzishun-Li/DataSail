/**
 * A3 单测：App 壳挂载导航后仍可渲染。
 * 导航库由 jest.setup.js 的「最小行为模拟器」整体替换（Screen 的 children()/
 * component 被真实调用，与真库语义一致），因此这里断言的是真实组件树：
 *   - booting：品牌文案 + 检查登录状态提示
 *   - anonymous：AuthStack 里的 Login 表单（服务器地址/用户名/密码/登录按钮）
 */
import React from 'react';
import ReactTestRenderer from 'react-test-renderer';
import App from '../App';
import {RootNavigator} from '../src/navigation/RootNavigator';

type JsonNode = {
  children?: JsonNode[] | string[];
  props?: {testID?: string; label?: string};
} | null | undefined;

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

function findTestId(
  node: JsonNode,
  testID: string,
): JsonNode {
  if (node == null || Array.isArray(node) === true) {
    return null;
  }
  if (node.props?.testID === testID) {
    return node;
  }
  if (Array.isArray(node.children)) {
    for (const c of node.children as JsonNode[]) {
      const hit = findTestId(c, testID);
      if (hit) {
        return hit;
      }
    }
  }
  return null;
}

async function textsOf(el: React.ReactElement): Promise<string[]> {
  let renderer!: ReactTestRenderer.ReactTestRenderer;
  await ReactTestRenderer.act(async () => {
    renderer = ReactTestRenderer.create(el);
  });
  // 等异步 bootstrap（resolveInitialAuthPhase）落定，避免卸载时撞 act 警告
  await ReactTestRenderer.act(async () => {
    await new Promise<void>(res => setTimeout(res, 0));
  });
  const texts: string[] = [];
  collectText(renderer.toJSON() as unknown as JsonNode, texts);
  await ReactTestRenderer.act(async () => {
    await ReactTestRenderer.act(async () => {
      renderer.unmount();
    });
  });
  return texts;
}

describe('App 壳（导航模拟器下的真实树）', () => {
  // 此处验证的是无数据时的界面。使用确定的空响应，避免在组件卸载后继续重试真实服务器。
  const originalFetch = globalThis.fetch;
  beforeEach(() => {
    globalThis.fetch = jest.fn(async () => ({
      ok: false,
      status: 404,
      json: async () => ({detail: '暂无数据'}),
    })) as unknown as typeof fetch;
  });
  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it('默认启动渲染品牌文案；bootstrap 完成后落在登录表单（默认无 token）', async () => {
    const texts = await textsOf(<App />);
    expect(texts).toContain('DataSail');
    // 默认 AsyncStorage 无 token → resolveInitialAuthPhase 落 anonymous → 登录表单
    const joined = texts.join('\n');
    expect(joined).toContain('服务器地址');
    expect(joined).toContain('登 录');
  });

  it('anonymous 阶段经 RootNavigator 渲染出登录表单字段', async () => {
    let renderer!: ReactTestRenderer.ReactTestRenderer;
    await ReactTestRenderer.act(async () => {
      renderer = ReactTestRenderer.create(
        <RootNavigator initialPhase="anonymous" />,
      );
    });
    const texts: string[] = [];
    collectText(renderer.toJSON() as unknown as JsonNode, texts);
    const joined = texts.join('\n');
    expect(joined).toContain('DataSail'); // 登录屏品牌区
    expect(joined).toContain('服务器地址');
    expect(joined).toContain('用户名');
    expect(joined).toContain('密码');
    expect(texts.some(t => t.includes('登'))).toBe(true); // 「登 录」按钮
    await ReactTestRenderer.act(async () => {
      renderer.unmount();
    });
  });

  it('authenticated 阶段渲染四 Tab：B1/C1 实屏（工作台宫格/监控 chips/流程域）+ 我的', async () => {
    let renderer!: ReactTestRenderer.ReactTestRenderer;
    await ReactTestRenderer.act(async () => {
      renderer = ReactTestRenderer.create(
        <RootNavigator initialPhase="authenticated" />,
      );
    });
    const texts: string[] = [];
    collectText(renderer.toJSON() as unknown as JsonNode, texts);
    const joined = texts.join('\n');
    // 底部 Tab 标签
    expect(joined).toContain('流程');
    expect(joined).toContain('我的');
    // M1 接管回归：流程 Tab 已由 C1 真实屏接管，占位文案不得再出现（INTEG-M 合并双方断言）
    expect(joined).not.toContain('C1 卡');
    // B1 已接管（2026-08-24）：工作台=统计宫格，监控=筛选 chips；
    // 宫格数值/运行列表依赖后端数据，测试环境无后端 → 兜底「--」与空态可见
    expect(joined).toContain('流程数');
    expect(joined).toContain('待处理通知');
    expect(joined).toContain('全部'); // 监控屏「全部」chip
    expect(joined).toContain('--'); // 四宫格空数据兜底（B1 验收项）
    await ReactTestRenderer.act(async () => {
      renderer.unmount();
    });
  });
});
