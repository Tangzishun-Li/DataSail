/**
 * DataSail 移动端 — 轻量数据获取 hook（A2）
 *
 * 冻结签名：docs/iterations/android-app/02-轨道文本.md §4.1。
 * 自研 ~80 行，不上重框架（架构 §1）；卸载防泄漏（卡需求 5）。
 */

import {useCallback, useEffect, useRef, useState} from 'react';
import type {ApiError} from '../api/client';

export interface UseApiQueryResult<T> {
  data: T | null;
  loading: boolean;
  error: ApiError | null;
  refetch: () => void;
}

/**
 * useApiQuery<T>(fn, deps?) — 声明式把 Promise 绑到组件状态。
 *
 * @param fn 数据获取函数（每次渲染须稳定或被 useMemo 包裹；deps 变化自动重拉）
 * @param deps 可选依赖数组：浅比较变化即重新执行
 */
export function useApiQuery<T>(
  fn: () => Promise<T>,
  deps?: unknown[],
): UseApiQueryResult<T> {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<ApiError | null>(null);

  // 最新 fn 存 ref：refetch/重渲染始终调用最新闭包，避免陈旧捕获
  const fnRef = useRef(fn);
  useEffect(() => {
    fnRef.current = fn;
  });

  // 手动触发器（refetch 与 deps 变化共用）：值变化 → effect 重跑
  const [tick, setTick] = useState(0);
  const refetch = useCallback(() => {
    setTick(t => t + 1);
  }, []);

  // deps 序列化为比较键：undefined 时仅随 tick 重跑
  const depsKey = deps ? JSON.stringify(deps) : null;

  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    let cancelled = false;
    setLoading(true);
    setError(null);

    fnRef
      .current()
      .then(result => {
        if (!cancelled && mountedRef.current) {
          setData(result);
        }
      })
      .catch((e: unknown) => {
        if (cancelled || !mountedRef.current) {
          return;
        }
        setError(
          e instanceof Error
            ? (e as ApiError)
            : new (require('../api/client').ApiError)('请求失败', 'network'),
        );
      })
      .finally(() => {
        if (!cancelled && mountedRef.current) {
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
      mountedRef.current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tick, depsKey]);

  return {data, loading, error, refetch};
}
