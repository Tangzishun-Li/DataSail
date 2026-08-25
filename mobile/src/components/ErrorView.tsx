/**
 * DataSail 移动端 — 通用组件六件套（A3）
 *
 * ErrorView：错误三态统一组件（架构 §5.2 第 6 条）——
 *   network → 提示检查服务器地址 + 重试
 *   auth    → 未授权提示（跳登录由导航层处理）
 *   server/client → msg + 重试
 */

import React from 'react';
import {StyleSheet, Text, View} from 'react-native';

import {ApiError} from '../api/client';
import {PrimaryButton} from './PrimaryButton';
import {colors, spacing, type as typeToken} from '../theme';

export interface ErrorViewProps {
  /** 归一化 API 错误；也接受任意 Error/字符串 */
  error: ApiError | Error | string | null;
  /** 重试回调；不传则不渲染重试按钮 */
  onRetry?: () => void;
}

/** 错误 → 用户文案（导出供单测与屏幕复用） */
export function errorMessageOf(
  error: ApiError | Error | string | null,
): {title: string; hint?: string} {
  if (!error) {
    return {title: ''};
  }
  if (typeof error === 'string') {
    return {title: error};
  }
  if (error instanceof ApiError) {
    switch (error.kind) {
      case 'network':
        return {
          title: error.isUnreachable ? error.message : error.message,
          hint: error.isUnreachable
            ? '请到「我的」页检查服务器地址是否正确'
            : undefined,
        };
      case 'auth':
        return {title: error.message || '登录已过期，请重新登录'};
      case 'server':
        return {
          title: error.message,
          hint: `服务端错误（${error.status ?? '?'}），请稍后重试`,
        };
      default:
        return {title: error.message};
    }
  }
  return {title: error.message};
}

export function ErrorView({
  error,
  onRetry,
}: ErrorViewProps): React.JSX.Element | null {
  const {title, hint} = errorMessageOf(error);
  if (!title) {
    return null;
  }
  return (
    <View style={styles.box} testID="error-view">
      <Text style={styles.emoji}>⚠️</Text>
      <Text style={styles.title}>{title}</Text>
      {hint ? <Text style={styles.hint}>{hint}</Text> : null}
      {onRetry ? (
        <View style={styles.retry}>
          <PrimaryButton label="重试" onPress={onRetry} />
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  box: {
    alignItems: 'center',
    paddingVertical: spacing.xl,
    paddingHorizontal: spacing.lg,
  },
  emoji: {
    fontSize: 34,
    marginBottom: spacing.md,
  },
  title: {
    ...typeToken.body,
    color: colors.text,
    textAlign: 'center',
  },
  hint: {
    ...typeToken.caption,
    color: colors.textSub,
    marginTop: spacing.sm,
    textAlign: 'center',
  },
  retry: {
    marginTop: spacing.lg,
    minWidth: 160,
  },
});
