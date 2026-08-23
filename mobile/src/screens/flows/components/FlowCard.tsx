/**
 * DataSail 移动端 — 流程卡片（C1，screens/flows 私有组件）
 *
 * 架构 §5.2 第 2 条「卡片即入口」：白底圆角卡 = 名称 + 状态徽标 + 关键数字，
 * 延续用户认可的 stock-kanban 卡片审美。列表页两列网格复用本组件。
 */

import React from 'react';
import {StyleSheet, Text, View} from 'react-native';

import {
  AppCard,
  StatusBadge,
  badgeToneForStatus,
} from '../../../components';
import {colors, spacing, type as typeToken} from '../../../theme';
import {formatRelativeTime} from '../../../utils/format';
import type {FlowSummary} from '../../../api/types';
import {runStatusLabel} from '../flowMeta';

export interface FlowCardProps {
  flow: FlowSummary;
  onPress: () => void;
}

/** 最近运行状态徽标：无运行 → 中性「未运行」。 */
function LastRunBadge({flow}: {flow: FlowSummary}): React.JSX.Element {
  if (flow.last_run_status) {
    return (
      <StatusBadge
        label={runStatusLabel(flow.last_run_status)}
        tone={badgeToneForStatus(flow.last_run_status)}
      />
    );
  }
  return <StatusBadge label="未运行" tone="neutral" />;
}

export function FlowCard({flow, onPress}: FlowCardProps): React.JSX.Element {
  return (
    <AppCard
      onPress={onPress}
      badge={<LastRunBadge flow={flow} />}
      accessibilityLabel={`流程 ${flow.name}`}
      style={styles.card}>
      <View style={styles.titleRow}>
        <View style={styles.nameBox}>
          <Text style={styles.name} numberOfLines={1}>
            {flow.name}
          </Text>
          {flow.description ? (
            <Text style={styles.desc} numberOfLines={1}>
              {flow.description}
            </Text>
          ) : null}
        </View>
      </View>
      <View style={styles.metaRow}>
        <Text style={styles.meta}>{`${flow.node_count} 节点`}</Text>
        <Text style={styles.dot}>·</Text>
        <Text style={styles.meta}>{`v${flow.current_version || '—'}`}</Text>
        <Text style={[styles.meta, styles.right]}>
          {`更新 ${formatRelativeTime(flow.updated_at)}`}
        </Text>
      </View>
    </AppCard>
  );
}

const styles = StyleSheet.create({
  card: {
    flex: 1,
    marginBottom: spacing.md,
  },
  titleRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
  },
  nameBox: {
    flex: 1,
  },
  name: {
    ...typeToken.title,
    color: colors.text,
  },
  desc: {
    ...typeToken.caption,
    color: colors.textSub,
    marginTop: spacing.xs,
  },
  metaRow: {
    flexDirection: 'row',
    alignItems: 'center',
    marginTop: spacing.md,
  },
  meta: {
    ...typeToken.caption,
    color: colors.textSub,
  },
  dot: {
    marginHorizontal: spacing.sm,
    color: colors.textSub,
  },
  right: {
    marginLeft: 'auto',
  },
});

export default FlowCard;
