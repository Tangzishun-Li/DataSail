/**
 * DataSail 移动端 — 通用组件六件套（A3）
 *
 * StatusBadge：状态徽标。success 绿 / warning 黄 / danger 红 / neutral 灰
 * （架构 §5.2：徽标色映射走 theme token；B1 卡的运行状态映射单测消费本组件）。
 */

import React from 'react';
import {StyleSheet, Text, View} from 'react-native';

import {colors, radius, spacing, type as typeToken} from '../theme';

export type BadgeTone = 'success' | 'warning' | 'danger' | 'neutral';

const TONE_COLORS: Record<BadgeTone, {bg: string; fg: string}> = {
  success: {bg: '#dcfce7', fg: colors.success},
  warning: {bg: '#fef3c7', fg: colors.warning},
  danger: {bg: '#fee2e2', fg: colors.danger},
  neutral: {bg: colors.muted, fg: colors.textSub},
};

/** 常见后端状态 → 徽标色调（B1/C1 屏可直接复用；未知值兜底 neutral） */
export function badgeToneForStatus(status: string): BadgeTone {
  const s = status.toLowerCase();
  if (['success', 'succeeded', 'completed', 'done', 'ok'].includes(s)) {
    return 'success';
  }
  if (['running', 'pending', 'queued', 'warning', 'partial'].includes(s)) {
    return 'warning';
  }
  if (['failed', 'error', 'cancelled', 'canceled'].includes(s)) {
    return 'danger';
  }
  return 'neutral';
}

export interface StatusBadgeProps {
  /** 徽标文案（如「成功」「运行中」） */
  label: string;
  /** 色调，缺省按 label 无法推断时为中性灰 */
  tone?: BadgeTone;
}

export function StatusBadge({
  label,
  tone = 'neutral',
}: StatusBadgeProps): React.JSX.Element {
  const t = TONE_COLORS[tone];
  return (
    <View
      style={[styles.badge, {backgroundColor: t.bg}]}
      testID="status-badge">
      <Text style={[styles.text, {color: t.fg}]} numberOfLines={1}>
        {label}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  badge: {
    borderRadius: radius.badge,
    paddingHorizontal: spacing.sm + 2,
    paddingVertical: 3,
    alignSelf: 'flex-start',
    maxWidth: 120,
  },
  text: {
    fontSize: typeToken.caption.fontSize,
    fontWeight: '600',
  },
});
