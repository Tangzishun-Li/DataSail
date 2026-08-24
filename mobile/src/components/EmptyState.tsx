/**
 * DataSail 移动端 — 通用组件六件套（A3）
 *
 * EmptyState：空态引导（架构 §5.2 第 7 条）——插画区 + 一句话 + 主行动按钮。
 * A3 也用它做 M1 未接管 Tab 的占位屏（写明「由 C1/B1/B2 接管」）。
 */

import React from 'react';
import {StyleSheet, Text, View} from 'react-native';

import {PrimaryButton} from './PrimaryButton';
import {colors, spacing, type as typeToken} from '../theme';

export interface EmptyStateProps {
  /** 大号表情/符号占位（首版不引入图片资源） */
  emoji?: string;
  /** 一句话说明 */
  title: string;
  /** 次要说明 */
  hint?: string;
  /** 主行动按钮文案；不传则无按钮 */
  actionLabel?: string;
  onAction?: () => void;
}

export function EmptyState({
  emoji = '🗂️',
  title,
  hint,
  actionLabel,
  onAction,
}: EmptyStateProps): React.JSX.Element {
  return (
    <View style={styles.box} testID="empty-state">
      <Text style={styles.emoji}>{emoji}</Text>
      <Text style={styles.title}>{title}</Text>
      {hint ? <Text style={styles.hint}>{hint}</Text> : null}
      {actionLabel && onAction ? (
        <View style={styles.action}>
          <PrimaryButton label={actionLabel} onPress={onAction} />
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  box: {
    alignItems: 'center',
    paddingVertical: spacing.xl * 2,
    paddingHorizontal: spacing.lg,
  },
  emoji: {
    fontSize: 44,
    marginBottom: spacing.lg,
  },
  title: {
    ...typeToken.title,
    color: colors.text,
    textAlign: 'center',
  },
  hint: {
    ...typeToken.caption,
    color: colors.textSub,
    marginTop: spacing.sm,
    textAlign: 'center',
  },
  action: {
    marginTop: spacing.xl,
    minWidth: 200,
  },
});
