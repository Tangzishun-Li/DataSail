/**
 * DataSail 移动端 — 监控 Tab 角标（B1）
 *
 * 路线图 B1 需求 4：Tab3 图标 badge 显示未读数（只读展示，不做已读操作）。
 * 数据源：GET /api/notifications/unread-count
 * 来源: backend/app/routers/notifications.py:121-135（响应 {"count"}）。
 *
 * 挂载点：RootNavigator 的 Monitor Tab 图标右上角（A3 壳内的 B1 组件，
 * 经卡 comment 报备的最小接线编辑）。静默失败：拉不到就藏角标，不打扰。
 */

import React, {useEffect, useState} from 'react';
import {StyleSheet, Text, View} from 'react-native';

import {getUnreadCount} from '../../api/monitor';
import {colors, radius, spacing} from '../../theme';

/** 轮询间隔 60s（角标是弱信号，不值得更密） */
const POLL_MS = 60_000;

/** 未读数 hook：初始拉一次 + 每分钟轮询；错误静默（返回 null = 隐藏角标） */
export function useUnreadCount(): number | null {
  const [count, setCount] = useState<number | null>(null);
  useEffect(() => {
    let alive = true;
    const load = (): void => {
      getUnreadCount()
        .then(r => {
          if (alive) {
            setCount(r.count);
          }
        })
        .catch(() => {
          /* 网络失败保持上次值/隐藏，不弹错 */
        });
    };
    load();
    const timer = setInterval(load, POLL_MS);
    // node/jest 环境释放句柄（RN 原生定时器无 unref，no-op），防测试 worker 强杀告警
    if (typeof (timer as unknown as {unref?: () => void}).unref === 'function') {
      (timer as unknown as {unref: () => void}).unref();
    }
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);
  return count;
}

/**
 * Tab 图标右上角红色数字角标；count<=0 或未知时渲染 null。
 * >99 显示「99+」（防撑爆图标区）。
 */
export function MonitorTabBadge(): React.JSX.Element | null {
  const count = useUnreadCount();
  if (count === null || count <= 0) {
    return null;
  }
  return (
    <View style={styles.dot} testID="monitor-unread-badge">
      <Text style={styles.dotText}>{count > 99 ? '99+' : String(count)}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  dot: {
    position: 'absolute',
    top: -4,
    right: -10,
    backgroundColor: colors.danger,
    borderRadius: radius.badge,
    minWidth: 16,
    paddingHorizontal: spacing.xs,
    paddingVertical: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  dotText: {
    fontSize: 9.5,
    fontWeight: '700',
    color: '#ffffff',
  },
});
