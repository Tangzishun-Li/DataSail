/**
 * DataSail 移动端 — 流程详情屏（C1 三屏之二）
 *
 * 元信息卡（名称/描述/版本/节点数/更新时间）+ 节点列表摘要（名称/类型徽标，
 * 只读，不做画布——mobile-ux 范围修订）+ 底部「查看运行」入口。
 * FlowOut 无 dsl 字段，画布摘要走独立端点 getFlowDsl（flows.py:370）。
 */

import React from 'react';
import {ScrollView, StyleSheet, Text, View} from 'react-native';

import {useApiQuery} from '../../hooks/useApiQuery';
import {getFlow, getFlowDsl} from '../../api/flows';
import type {FlowDSL, FlowSummary} from '../../api/types';
import {
  AppCard,
  AppCardTitle,
  ErrorView,
  PrimaryButton,
  SkeletonList,
  StatusBadge,
} from '../../components';
import {colors, spacing, touch, type as typeToken} from '../../theme';
import {formatRelativeTime} from '../../utils/format';
import {summarizeNodes} from './flowMeta';
import {noOpNav, type FlowsNav} from './nav';

export interface FlowDetailScreenProps {
  flowId: number;
  /** 导航回调注入；缺省无操作 */
  nav?: FlowsNav;
}

export function FlowDetailScreen({
  flowId,
  nav = noOpNav,
}: FlowDetailScreenProps): React.JSX.Element {
  const flowQuery = useApiQuery<FlowSummary>(() => getFlow(flowId), [flowId]);
  const dslQuery = useApiQuery<FlowDSL>(() => getFlowDsl(flowId), [flowId]);

  if (flowQuery.loading && !flowQuery.data) {
    return (
      <Frame>
        <SkeletonList rows={3} />
      </Frame>
    );
  }
  if (flowQuery.error) {
    return (
      <Frame>
        <ErrorView error={flowQuery.error} onRetry={flowQuery.refetch} />
      </Frame>
    );
  }
  const flow = flowQuery.data;
  if (!flow) {
    return (
      <Frame>
        <ErrorView error="流程不存在" />
      </Frame>
    );
  }

  // DSL 加载失败不挡详情：只降级隐藏节点摘要区
  const nodes = summarizeNodes(dslQuery.data?.nodes ?? null);

  return (
    <Frame>
      <ScrollView
        contentContainerStyle={styles.scroll}
        showsVerticalScrollIndicator={false}>
        {/* 元信息卡 */}
        <AppCard accessibilityLabel={`流程详情 ${flow.name}`}>
          <AppCardTitle>{flow.name}</AppCardTitle>
          {flow.description ? (
            <Text style={styles.desc}>{flow.description}</Text>
          ) : null}
          <View style={styles.metaGrid}>
            <MetaItem label="版本" value={`v${flow.current_version || '—'}`} />
            <MetaItem label="节点数" value={String(flow.node_count)} />
            <MetaItem
              label="最近运行"
              value={formatRelativeTime(flow.last_run_at)}
            />
            <MetaItem label="更新于" value={formatRelativeTime(flow.updated_at)} />
          </View>
        </AppCard>

        {/* 节点列表摘要（只读）：DSL 拉取中给轻量骨架 */}
        {dslQuery.loading ? (
          <CardSection title="节点摘要">
            <SkeletonList rows={2} />
          </CardSection>
        ) : nodes.length > 0 ? (
          <CardSection title="节点摘要">
            {nodes.map((n, idx) => (
              <View
                key={`${n.id}-${idx}`}
                style={[styles.nodeRow, idx > 0 && styles.nodeRowGap]}>
                <Text style={styles.nodeIdx}>{idx + 1}</Text>
                <View style={styles.nodeNameBox}>
                  <Text style={styles.nodeName} numberOfLines={1}>
                    {n.label}
                  </Text>
                  <Text style={styles.nodeCat}>{n.categoryLabel}</Text>
                </View>
                <StatusBadge label={n.typeLabel} tone="neutral" />
              </View>
            ))}
          </CardSection>
        ) : dslQuery.error ? (
          <CardSection title="节点摘要">
            <Text style={styles.dslError}>
              节点信息加载失败（不影响流程状态）
            </Text>
          </CardSection>
        ) : (
          <CardSection title="节点摘要">
            <Text style={styles.dslError}>该流程暂无节点</Text>
          </CardSection>
        )}

        {/* 「查看运行」入口 → 冻结栈名 FlowRun */}
        <View style={styles.runEntry}>
          <PrimaryButton
            label="查看运行"
            onPress={() => nav.openRun(flowId)}
          />
        </View>
      </ScrollView>
    </Frame>
  );
}

function Frame({children}: {children: React.ReactNode}): React.JSX.Element {
  return <View style={styles.frame}>{children}</View>;
}

/** 分组标题 + 卡片容器。 */
function CardSection({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}): React.JSX.Element {
  return (
    <View style={styles.section}>
      <Text style={styles.sectionTitle}>{title}</Text>
      <AppCard>{children}</AppCard>
    </View>
  );
}

function MetaItem({label, value}: {label: string; value: string}): React.JSX.Element {
  return (
    <View style={styles.metaItem}>
      <Text style={styles.metaLabel}>{label}</Text>
      <Text style={styles.metaValue} numberOfLines={1}>
        {value}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  frame: {
    flex: 1,
    backgroundColor: colors.bg,
  },
  scroll: {
    padding: spacing.lg,
    paddingBottom: spacing.xl * 2,
  },
  desc: {
    ...typeToken.body,
    color: colors.textSub,
    marginTop: spacing.xs,
  },
  metaGrid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    marginTop: spacing.md,
  },
  metaItem: {
    width: '50%',
    marginBottom: spacing.sm,
  },
  metaLabel: {
    ...typeToken.caption,
    color: colors.textSub,
  },
  metaValue: {
    ...typeToken.body,
    color: colors.text,
    fontWeight: '600',
  },
  section: {
    marginTop: spacing.lg,
  },
  sectionTitle: {
    ...typeToken.caption,
    color: colors.textSub,
    marginBottom: spacing.sm,
    paddingHorizontal: spacing.xs,
  },
  nodeRow: {
    minHeight: touch.minTarget,
    flexDirection: 'row',
    alignItems: 'center',
  },
  nodeRowGap: {
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: colors.border,
  },
  nodeIdx: {
    width: 22,
    ...typeToken.caption,
    color: colors.textSub,
  },
  nodeNameBox: {
    flex: 1,
    marginRight: spacing.sm,
  },
  nodeName: {
    ...typeToken.body,
    color: colors.text,
  },
  nodeCat: {
    ...typeToken.caption,
    color: colors.textSub,
  },
  dslError: {
    ...typeToken.caption,
    color: colors.textSub,
  },
  runEntry: {
    marginTop: spacing.xl,
  },
});

export default FlowDetailScreen;
