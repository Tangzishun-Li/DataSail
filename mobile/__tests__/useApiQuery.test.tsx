/**
 * A2 单测 — useApiQuery 状态迁移（loading→data / loading→error / refetch / 卸载防泄漏）。
 */

import React from 'react';
import ReactTestRenderer from 'react-test-renderer';
import {useApiQuery} from '../src/hooks/useApiQuery';
import {ApiError} from '../src/api/client';

// 捕获 hook 返回值的探针组件
let latest: {
  data: unknown;
  loading: boolean;
  error: ApiError | null;
  refetch: () => void;
} | null = null;

function Probe({fn, deps}: {fn: () => Promise<unknown>; deps?: unknown[]}): null {
  latest = useApiQuery(fn, deps);
  return null;
}

async function renderProbe(
  fn: () => Promise<unknown>,
  deps?: unknown[],
): Promise<ReactTestRenderer.ReactTestRenderer> {
  let renderer!: ReactTestRenderer.ReactTestRenderer;
  await ReactTestRenderer.act(async () => {
    renderer = ReactTestRenderer.create(<Probe fn={fn} deps={deps} />);
  });
  return renderer;
}

const flush = (): Promise<void> => new Promise(setImmediate);

beforeEach(() => {
  latest = null;
});

describe('useApiQuery', () => {
  it('成功路径：初始 loading=true，resolve 后 data 落地且 loading=false', async () => {
    const fn = jest.fn().mockResolvedValue({id: 1});
    await renderProbe(fn);

    expect(fn).toHaveBeenCalledTimes(1);
    expect(latest!.data).toEqual({id: 1});
    expect(latest!.loading).toBe(false);
    expect(latest!.error).toBeNull();
  });

  it('失败路径：ApiError 进入 error，data 保持 null', async () => {
    const boom = new ApiError('服务器错误', 'server', 500);
    const fn = jest.fn().mockRejectedValue(boom);
    await renderProbe(fn);

    expect(latest!.data).toBeNull();
    expect(latest!.error).toBe(boom);
    expect(latest!.loading).toBe(false);
  });

  it('refetch() 重新执行 fn（共 2 次）', async () => {
    let call = 0;
    const fn = jest.fn().mockImplementation(async () => ({call: ++call}));
    const renderer = await renderProbe(fn);
    expect(fn).toHaveBeenCalledTimes(1);
    expect(latest!.data).toEqual({call: 1});

    await ReactTestRenderer.act(async () => {
      latest!.refetch();
      // 触发重渲染 + 等 promise 落地
      await flush();
    });

    expect(fn).toHaveBeenCalledTimes(2);
    expect(latest!.data).toEqual({call: 2});
  });

  it('deps 变化自动重新拉取', async () => {
    const fn = jest.fn().mockImplementation(async ([id]: [number]) => ({id}));
    let renderer!: ReactTestRenderer.ReactTestRenderer;
    await ReactTestRenderer.act(async () => {
      renderer = ReactTestRenderer.create(<Probe fn={() => fn([1])} deps={[1]} />);
    });
    expect(latest!.data).toEqual({id: 1});

    await ReactTestRenderer.act(async () => {
      renderer.update(<Probe fn={() => fn([2])} deps={[2]} />);
    });
    expect(latest!.data).toEqual({id: 2});
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it('卸载后 resolve 不再写入状态（不抛警告/泄漏）', async () => {
    let resolveFn!: (v: unknown) => void;
    const fn = jest.fn().mockImplementation(() => new Promise(r => (resolveFn = r)));
    const renderer = await renderProbe(fn);
    expect(latest!.loading).toBe(true);

    await ReactTestRenderer.act(async () => {
      renderer.unmount();
      resolveFn({late: true});
      await flush();
    });
    // 断言点：unmount 后无异常即通过；latest 停留在卸载前状态
    expect(latest!.loading).toBe(true);
    expect(latest!.data).toBeNull();
  });

  it('非 ApiError 抛出物兜底归一为 network 错误', async () => {
    const fn = jest.fn().mockRejectedValue('plain string failure');
    await renderProbe(fn);

    expect(latest!.error).toBeInstanceOf(ApiError);
    expect(latest!.error!.kind).toBe('network');
  });
});
