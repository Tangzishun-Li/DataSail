/**
 * DataSail 移动端 — 通用组件六件套（A3）
 *
 * PrimaryButton：主操作按钮（架构 §5.2：loading 态禁重复提交；
 * danger 变体仅用于不可逆动作，红色按钮语义见第 9 条）。
 */

import React from 'react';
import {
  ActivityIndicator,
  StyleSheet,
  Text,
  TouchableOpacity,
} from 'react-native';

import {colors, radius, spacing, touch, type as typeToken} from '../theme';

export interface PrimaryButtonProps {
  label: string;
  onPress: () => void;
  /** 提交中：禁点 + 转圈（防重复提交，架构 §5.2 第 8/10 条） */
  loading?: boolean;
  /** 危险动作（退出登录/删除）：红底 */
  variant?: 'primary' | 'danger';
  /** 次要动作：白底描边 */
  secondary?: boolean;
  disabled?: boolean;
}

export function PrimaryButton({
  label,
  onPress,
  loading = false,
  variant = 'primary',
  secondary = false,
  disabled = false,
}: PrimaryButtonProps): React.JSX.Element {
  const blocked = loading || disabled;
  const bg = secondary ? colors.card : colors[variant];
  const fg = secondary
    ? variant === 'danger'
      ? colors.danger
      : colors.primary
    : '#ffffff';

  return (
    <TouchableOpacity
      style={[
        styles.btn,
        {backgroundColor: blocked ? colors.muted : bg},
      ]}
      activeOpacity={0.85}
      onPress={onPress}
      disabled={blocked}
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{disabled: blocked, busy: loading}}
      testID="primary-button">
      {loading ? (
        <ActivityIndicator size="small" color={fg} />
      ) : null}
      <Text style={[styles.label, {color: blocked ? colors.textSub : fg}]}>
        {label}
      </Text>
    </TouchableOpacity>
  );
}

const styles = StyleSheet.create({
  btn: {
    minHeight: touch.minTarget,
    borderRadius: radius.button,
    paddingHorizontal: spacing.xl,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: spacing.sm,
    borderWidth: 0,
  },
  label: {
    fontSize: typeToken.body.fontSize + 1,
    fontWeight: '600',
  },
});
