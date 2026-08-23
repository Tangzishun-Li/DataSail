/**
 * DataSail 移动端 — 通用组件六件套（A3，架构 §1 components/）
 *
 * AppCard：白底圆角卡片容器（架构 §5.2 第 2 条「卡片即入口」，
 * 延续 stock-kanban 已认可的卡片审美）。M1 各列表/详情屏复用。
 *
 * 用法：
 *   <AppCard onPress={...} badge={<StatusBadge status="success" />}>…</AppCard>
 */

import React from 'react';
import {
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
  type StyleProp,
  type ViewStyle,
} from 'react-native';

import {colors, radius, spacing, touch, type as typeToken} from '../theme';

export interface AppCardProps {
  /** 卡片主内容 */
  children: React.ReactNode;
  /** 可选：整卡可点击（进详情场景）；不传则纯展示 */
  onPress?: () => void;
  /** 可选：右上角徽标区（如 StatusBadge / 市场标签） */
  badge?: React.ReactNode;
  /** 可选：底部操作行（按钮/次要信息） */
  footer?: React.ReactNode;
  /** 覆盖默认卡片样式（外边距等） */
  style?: StyleProp<ViewStyle>;
  /** 无障碍标签 */
  accessibilityLabel?: string;
}

export function AppCard({
  children,
  onPress,
  badge,
  footer,
  style,
  accessibilityLabel,
}: AppCardProps): React.JSX.Element {
  const body = (
    <>
      <View style={styles.row}>
        <View style={styles.content}>{children}</View>
        {badge ? <View style={styles.badgeBox}>{badge}</View> : null}
      </View>
      {footer ? <View style={styles.footer}>{footer}</View> : null}
    </>
  );

  if (onPress) {
    return (
      <TouchableOpacity
        style={[styles.card, style]}
        activeOpacity={0.85}
        onPress={onPress}
        accessibilityRole="button"
        accessibilityLabel={accessibilityLabel}
        testID="app-card">
        {body}
      </TouchableOpacity>
    );
  }
  return (
    <View style={[styles.card, style]} testID="app-card">
      {body}
    </View>
  );
}

/** 卡片标题的标准排法（名称居左、大字重） */
export function AppCardTitle({
  children,
}: {
  children: React.ReactNode;
}): React.JSX.Element {
  return <Text style={styles.title}>{children}</Text>;
}

const styles = StyleSheet.create({
  card: {
    backgroundColor: colors.card,
    borderRadius: radius.card,
    padding: spacing.lg,
    minHeight: touch.minTarget,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'flex-start',
  },
  content: {
    flex: 1,
  },
  badgeBox: {
    marginLeft: spacing.sm,
  },
  footer: {
    marginTop: spacing.md,
  },
  title: {
    fontSize: typeToken.title.fontSize,
    fontWeight: typeToken.title.fontWeight,
    color: colors.text,
  },
});
