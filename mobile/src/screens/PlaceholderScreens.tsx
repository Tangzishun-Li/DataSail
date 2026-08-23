/**
 * DataSail 移动端 — M1 未接管 Tab 的占位屏（A3）
 *
 * 路线图 A3 需求第 5 条：MainTabs 后三个 Tab（流程/监控/工作台）先放
 * EmptyState 占位，写明由 C1/B1 接管。C1/B1 卡落地时整文件替换。
 */

import React from 'react';
import {StyleSheet, Text, View} from 'react-native';

import {EmptyState} from '../components';
import {colors, spacing, type as typeToken} from '../theme';

export interface PlaceholderScreenProps {
  /** Tab 中文名 */
  title: string;
  /** 占位说明（写明接管卡） */
  owner: string;
}

export function PlaceholderScreen({
  title,
  owner,
}: PlaceholderScreenProps): React.JSX.Element {
  return (
    <View style={styles.container}>
      <Text style={styles.title}>{title}</Text>
      <EmptyState emoji="🚧" title={`${title} · 建设中`} hint={owner} />
    </View>
  );
}

/** 工作台占位（B1 卡替换） */
export function DashboardPlaceholder(): React.JSX.Element {
  return <PlaceholderScreen title="工作台" owner="由 B1 卡（工作台+监控）接管" />;
}

/** 流程占位（C1 卡替换） */
export function FlowsPlaceholder(): React.JSX.Element {
  return <PlaceholderScreen title="流程" owner="由 C1 卡（流程域三屏）接管" />;
}

/** 监控占位（B1 卡替换） */
export function MonitorPlaceholder(): React.JSX.Element {
  return <PlaceholderScreen title="监控" owner="由 B1 卡（工作台+监控）接管" />;
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: colors.bg,
    paddingTop: spacing.xl,
  },
  title: {
    ...typeToken.title,
    color: colors.text,
    paddingHorizontal: spacing.lg,
  },
});
