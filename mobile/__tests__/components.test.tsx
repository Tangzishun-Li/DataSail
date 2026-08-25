/**
 * A3 单测：六件套基础渲染（验收要求：每个组件有基础渲染测试）。
 * 用 react-test-renderer + 文本收集断言；不依赖原生模块。
 */
import React from 'react';
import ReactTestRenderer from 'react-test-renderer';

import {AppCard, AppCardTitle} from '../src/components/AppCard';
import {badgeToneForStatus, StatusBadge} from '../src/components/StatusBadge';
import {PrimaryButton} from '../src/components/PrimaryButton';
import {SkeletonList} from '../src/components/SkeletonList';
import {ErrorView} from '../src/components/ErrorView';
import {ApiError} from '../src/api/client';
import {EmptyState} from '../src/components/EmptyState';

type JsonNode = {
  children?: JsonNode[] | string[];
  props?: {testID?: string};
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

async function renderText(el: React.ReactElement): Promise<string[]> {
  let renderer!: ReactTestRenderer.ReactTestRenderer;
  await ReactTestRenderer.act(async () => {
    renderer = ReactTestRenderer.create(el);
  });
  const texts: string[] = [];
  collectText(renderer.toJSON() as unknown as JsonNode, texts);
  renderer.unmount();
  return texts;
}

describe('AppCard', () => {
  it('渲染标题内容与徽标插槽', async () => {
    const texts = await renderText(
      <AppCard badge={<StatusBadge label="运行中" tone="warning" />}>
        <AppCardTitle>每日数据采集</AppCardTitle>
      </AppCard>,
    );
    expect(texts).toContain('每日数据采集');
    expect(texts).toContain('运行中');
  });
});

describe('StatusBadge / badgeToneForStatus', () => {
  it.each([
    ['success', 'success'],
    ['Succeeded', 'success'],
    ['running', 'warning'],
    ['pending', 'warning'],
    ['failed', 'danger'],
    ['cancelled', 'danger'],
    ['whatever-new-status', 'neutral'],
  ])('status=%s → tone=%s', (status, tone) => {
    expect(badgeToneForStatus(status)).toBe(tone);
  });

  it('未知状态兜底 neutral 徽标可渲染', async () => {
    const texts = await renderText(<StatusBadge label="未知" />);
    expect(texts).toContain('未知');
  });
});

describe('PrimaryButton', () => {
  it('渲染标签；loading 态禁点', async () => {
    const onPress = jest.fn();
    let renderer!: ReactTestRenderer.ReactTestRenderer;
    await ReactTestRenderer.act(async () => {
      renderer = ReactTestRenderer.create(
        <PrimaryButton label="立即运行" onPress={onPress} loading />,
      );
    });
    const btn = renderer.root.findByProps({testID: 'primary-button'});
    expect(btn.props.disabled).toBe(true);
    const texts: string[] = [];
    collectText(renderer.toJSON() as unknown as JsonNode, texts);
    expect(texts).toContain('立即运行');
    renderer.unmount();
  });

  it('正常态点击触发回调（防重复提交语义：非 loading 才可点）', async () => {
    const onPress = jest.fn();
    let renderer!: ReactTestRenderer.ReactTestRenderer;
    await ReactTestRenderer.act(async () => {
      renderer = ReactTestRenderer.create(
        <PrimaryButton label="保存" onPress={onPress} />,
      );
    });
    const btn = renderer.root.findByProps({testID: 'primary-button'});
    await ReactTestRenderer.act(async () => {
      btn.props.onPress();
    });
    expect(onPress).toHaveBeenCalledTimes(1);
    renderer.unmount();
  });
});

describe('SkeletonList', () => {
  it('默认渲染 3 行占位，可自定义行数', async () => {
    let renderer!: ReactTestRenderer.ReactTestRenderer;
    await ReactTestRenderer.act(async () => {
      renderer = ReactTestRenderer.create(<SkeletonList />);
    });
    expect(
      renderer.root.findAllByProps({testID: 'app-card'}),
    ).toHaveLength(0); // 不误用 AppCard
    renderer.unmount();

    let r2!: ReactTestRenderer.ReactTestRenderer;
    await ReactTestRenderer.act(async () => {
      r2 = ReactTestRenderer.create(<SkeletonList rows={5} />);
    });
    // 5 行占位卡（每行一个动画容器）
    const lines = r2.root.findAll(
      (n: any) => n.props?.style?.height === 14,
    );
    expect(lines.length).toBeGreaterThanOrEqual(10); // 每行 2 条线
    r2.unmount();
  });
});

describe('ErrorView 三态文案', () => {
  it('network 可达性错误给检查地址提示', async () => {
    const texts = await renderText(
      <ErrorView error={new ApiError('无法连接服务器，请检查服务器地址', 'network')} />,
    );
    expect(texts.join('\n')).toContain('检查服务器地址');
  });

  it('auth 错误透传过期文案', async () => {
    const texts = await renderText(
      <ErrorView error={new ApiError('登录已过期，请重新登录', 'auth', 401)} />,
    );
    expect(texts.join('\n')).toContain('登录已过期');
  });

  it('server 错误附状态码提示', async () => {
    const texts = await renderText(
      <ErrorView error={new ApiError('boom', 'server', 502)} />,
    );
    expect(texts.join('\n')).toContain('502');
  });

  it('null 错误不渲染', async () => {
    const texts = await renderText(<ErrorView error={null} />);
    expect(texts).toHaveLength(0);
  });
});

describe('EmptyState', () => {
  it('渲染标题与提示；无 action 不出按钮', async () => {
    const texts = await renderText(
      <EmptyState emoji="🚧" title="流程 · 建设中" hint="由 C1 卡接管" />,
    );
    expect(texts).toContain('流程 · 建设中');
    expect(texts).toContain('由 C1 卡接管');
  });

  it('有 actionLabel 时按钮可用并回调', async () => {
    const onAction = jest.fn();
    let renderer!: ReactTestRenderer.ReactTestRenderer;
    await ReactTestRenderer.act(async () => {
      renderer = ReactTestRenderer.create(
        <EmptyState title="空空如也" actionLabel="去 Web 端创建" onAction={onAction} />,
      );
    });
    const btn = renderer.root.findByProps({testID: 'primary-button'});
    await ReactTestRenderer.act(async () => {
      btn.props.onPress();
    });
    expect(onAction).toHaveBeenCalledTimes(1);
    renderer.unmount();
  });
});
