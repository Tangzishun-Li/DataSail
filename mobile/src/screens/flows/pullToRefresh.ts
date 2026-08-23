/**
 * DataSail 移动端 — 下拉刷新绑定（C1，screens/flows 私有）
 *
 * 把 useApiQuery 的 refetch 适配成 RefreshControl 的 refreshing 态：
 * 列表页标配下拉刷新手势（架构 §5.2 第 4 条），不堆手动刷新按钮。
 */

import {useCallback, useEffect, useRef, useState} from 'react';

/**
 * @param refetch useApiQuery 返回的重拉函数
 * @returns refreshing 给 RefreshControl；onRefresh 触发一次重拉并自动复位
 */
export function usePullToRefresh(refetch: () => void): {
  refreshing: boolean;
  onRefresh: () => void;
} {
  const [refreshing, setRefreshing] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current) {
        clearTimeout(timerRef.current);
      }
    };
  }, []);

  const onRefresh = useCallback(() => {
    setRefreshing(true);
    try {
      refetch();
    } finally {
      // 手势刷新是即发即忘：给转圈一个最短可视周期后复位
      timerRef.current = setTimeout(() => setRefreshing(false), 600);
    }
  }, [refetch]);

  return {refreshing, onRefresh};
}
