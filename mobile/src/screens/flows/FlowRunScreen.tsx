/**
 * DataSail 移动端 — 运行记录屏（C1 三屏之三）
 *
 * 该流程的运行记录列表（状态徽标/时间/耗时）+ 下拉刷新 + 触底加载更多
 * + 「立即运行」主按钮：确认弹窗（架构 §5.2 第 9 条）→ triggerFlowRun
 * （同步执行）→ 结果横幅 + 刷新列表；失败红色文案。
 */

import React, {useCallback, useMemo, useState} from 'react';
import {
  ActivityIndicator,
  FlatList,
  Modal,
  RefreshControl,
  StyleSheet,
  Text,
  View,
} from 'react-native';

import {useApiQuery} from '../../hooks/useApiQuery';
import {listFlowRuns, triggerFlowRun, RUN_PAGE_SIZE} from '../../api/flows';
import type {RunRecord} from '../../api/types';
import {
  AppCard,
  EmptyState,
  ErrorView,
  PrimaryButton,
  SkeletonList,
  StatusBadge,
  badgeToneForStatus,
} from '../../components';
import {colors, spacing, type as typeToken} from '../../theme';
import {formatRelativeTime} from '../../utils/format';
import {formatDuration, runStatusLabel} from './flowMeta';
import {usePullToRefresh} from './pullToRefresh';
import {
  appendRunPage,
  bannerForError,
  bannerForTrigger,
  hasMoreRuns,
  type TriggerBanner,
} from './runListLogic';

export interface FlowRunScreenProps {
  flowId: number;
}

export function FlowRunScreen({
  flowId,
}: FlowRunScreenProps): React.JSX.Element {
  const {data, loading, error, refetch} = useApiQuery(
    () => listFlowRuns(flowId, 0),
    [flowId],
  );
  const {refreshing, onRefresh} = usePullToRefresh(refetch);

  // 分页追加态：首页数据在 data，后续页追加到 extraItems
  const [extraItems, setExtraItems] = useState<RunRecord[]>([]);
  const [loadingMore, setLoadingMore] = useState(false);
  const total = data?.total ?? 0;
  const items = useMemo(
    () => [...(data?.items ?? []), ...extraItems],
    [data, extraItems],
  );
  const canLoadMore = !loading && !error && hasMoreRuns(total, items.length);

  const loadMore = useCallback(() => {
    if (loadingMore || !canLoadMore) {
      return;
    }
    setLoadingMore(true);
    const offset = items.length;
    listFlowRuns(flowId, offset)
      .then(page => {
        setExtraItems(prev => appendRunPage(prev, page, offset).items);
      })
      .catch(() => undefined) // 加载更多失败静默，下拉刷新可重试
      .finally(() => setLoadingMore(false));
  }, [loadingMore, canLoadMore, flowId, items.length]);

  // 下拉刷新时重置分页追加态
  const handleRefresh = useCallback(() => {
    setExtraItems([]);
    onRefresh();
  }, [onRefresh]);

  /* ---------------- 立即运行 ---------------- */
  const [confirmVisible, setConfirmVisible] = useState(false);
  const [triggering, setTriggering] = useState(false);
  const [banner, setBanner] = useState<TriggerBanner | null>(null);

  const doTrigger = useCallback(() => {
    setConfirmVisible(false);
    setTriggering(true);
    setBanner(null);
    triggerFlowRun(flowId)
      .then(res => setBanner(bannerForTrigger(res)))
      .catch((e: unknown) => setBanner(bannerForError(e)))
      .finally(() => {
        setTriggering(false);
        refetch();
      });
  }, [flowId, refetch]);

  if (loading && !data) {
    return (
      <Frame>
        <SkeletonList rows={4} />
        <TriggerBar
          triggering={triggering}
          banner={banner}
          onPress={() => setConfirmVisible(true)}
        />
      </Frame>
    );
  }
  if (error) {
    return (
      <Frame>
        <ErrorView error={error} onRetry={refetch} />
      </Frame>
    );
  }

  return (
    <Frame>
      <FlatList
        data={items}
        keyExtractor={item => String(item.id)}
        contentContainerStyle={
          items.length === 0 ? styles.listEmpty : styles.list
        }
        refreshControl={
          <RefreshControl refreshing={refreshing} onRefresh={handleRefresh} />
        }
        onEndReached={loadMore}
        onEndReachedThreshold={0.2}
        renderItem={({item}) => <RunRow run={item} />}
        ListEmptyComponent={
          <EmptyState
            emoji="🧭"
            title="还没有运行记录"
            hint="点下方「立即运行」手动触发一次"
          />
        }
        ListFooterComponent={
          loadingMore ? (
            <View style={styles.footer}>
              <ActivityIndicator size="small" color={colors.primary} />
            </View>
          ) : (
            <View />
          )
        }
      />
      {/* 悬浮触发条：主操作贴底可达 */}
      <View style={styles.triggerDock}>
        <TriggerBar
          triggering={triggering}
          banner={banner}
          onPress={() => setConfirmVisible(true)}
        />
      </View>

      {/* 确认弹窗（居中 Dialog，第 9 条） */}
      <Modal
        visible={confirmVisible}
        transparent
        animationType="fade"
        onRequestClose={() => setConfirmVisible(false)}>
        <View style={styles.modalMask}>
          <View style={styles.modalCard}>
            <Text style={styles.modalTitle}>立即运行该流程？</Text>
            <Text style={styles.modalHint}>
              将在服务器上同步执行一次（试运行口径），完成后自动刷新列表。
            </Text>
            <View style={styles.modalBtns}>
              <View style={styles.modalBtn}>
                <PrimaryButton
                  label="取消"
                    secondary
                  onPress={() => setConfirmVisible(false)}
                />
              </View>
              <View style={styles.modalBtn}>
                <PrimaryButton label="立即运行" onPress={doTrigger} />
              </View>
            </View>
          </View>
        </View>
      </Modal>
    </Frame>
  );
}

function Frame({children}: {children: React.ReactNode}): React.JSX.Element {
  return <View style={styles.frame}>{children}</View>;
}

/** 单行运行记录卡。 */
function RunRow({run}: {run: RunRecord}): React.JSX.Element {
  return (
    <AppCard style={styles.runCard} accessibilityLabel={`运行 #${run.id}`}>
      <View style={styles.runTop}>
        <Text style={styles.runId}>{`#${run.id}`}</Text>
        <StatusBadge
          label={runStatusLabel(run.status)}
          tone={badgeToneForStatus(run.status)}
        />
        <Text style={[styles.runTime, styles.right]}>
          {formatRelativeTime(run.created_at)}
        </Text>
      </View>
      <View style={styles.runMetaRow}>
        <Text style={styles.runMeta}>{`耗时 ${formatDuration(run.duration_ms)}`}</Text>
        {run.row_count !== null ? (
          <>
            <Text style={styles.runDot}>·</Text>
            <Text style={styles.runMeta}>{`${run.row_count} 行`}</Text>
          </>
        ) : null}
        <Text style={[styles.runMeta, styles.right]}>
          {`来源 ${sourceLabel(run.source)}`}
        </Text>
      </View>
      {run.error ? (
        <Text style={styles.runError} numberOfLines={2}>
          {run.error}
        </Text>
      ) : null}
    </AppCard>
  );
}

/** 运行来源中文标签。来源: runs.py:202（open/debug/schedule/webhook）+ debug-run。 */
function sourceLabel(source: string | null | undefined): string {
  switch ((source ?? '').toLowerCase()) {
    case 'debug':
      return '手动';
    case 'open':
      return '开放端口';
    case 'schedule':
      return '定时';
    case 'webhook':
      return 'Webhook';
    default:
      return source ? String(source) : '—';
  }
}

/** 底部主操作区：结果横幅 + 立即运行按钮。 */
function TriggerBar({
  triggering,
  banner,
  onPress,
}: {
  triggering: boolean;
  banner: TriggerBanner | null;
  onPress: () => void;
}): React.JSX.Element {
  return (
    <View>
      {banner ? (
        <Text
          style={[
            styles.bannerText,
            banner.tone === 'success' ? styles.bannerOk : styles.bannerFail,
          ]}>
          {banner.text}
        </Text>
      ) : null}
      <PrimaryButton
        label="立即运行"
        loading={triggering}
        onPress={onPress}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  frame: {
    flex: 1,
    backgroundColor: colors.bg,
  },
  list: {
    padding: spacing.lg,
    paddingBottom: 120,
  },
  listEmpty: {
    flexGrow: 1,
    padding: spacing.lg,
  },
  footer: {
    paddingVertical: spacing.md,
  },
  runCard: {
    marginBottom: spacing.md,
  },
  runTop: {
    flexDirection: 'row',
    alignItems: 'center',
  },
  runId: {
    ...typeToken.body,
    fontWeight: '700',
    color: colors.text,
    marginRight: spacing.sm,
  },
  right: {
    marginLeft: 'auto',
  },
  runTime: {
    ...typeToken.caption,
    color: colors.textSub,
  },
  runMetaRow: {
    flexDirection: 'row',
    alignItems: 'center',
    marginTop: spacing.sm,
  },
  runMeta: {
    ...typeToken.caption,
    color: colors.textSub,
  },
  runDot: {
    marginHorizontal: spacing.sm,
    color: colors.textSub,
  },
  runError: {
    marginTop: spacing.sm,
    ...typeToken.caption,
    color: colors.danger,
  },
  triggerDock: {
    position: 'absolute',
    left: 0,
    right: 0,
    bottom: 0,
    paddingHorizontal: spacing.lg,
    paddingTop: spacing.sm,
    paddingBottom: spacing.lg,
  },
  bannerText: {
    ...typeToken.caption,
    marginBottom: spacing.sm,
  },
  bannerOk: {
    color: colors.success,
  },
  bannerFail: {
    color: colors.danger,
  },
  modalMask: {
    flex: 1,
    backgroundColor: 'rgba(17,24,39,0.45)',
    alignItems: 'center',
    justifyContent: 'center',
    padding: spacing.xl,
  },
  modalCard: {
    width: '100%',
    maxWidth: 340,
    backgroundColor: colors.card,
    borderRadius: 14,
    padding: spacing.lg,
  },
  modalTitle: {
    ...typeToken.title,
    color: colors.text,
  },
  modalHint: {
    ...typeToken.caption,
    color: colors.textSub,
    marginTop: spacing.sm,
  },
  modalBtns: {
    flexDirection: 'row',
    gap: spacing.md,
    marginTop: spacing.lg,
  },
  modalBtn: {
    flex: 1,
  },
});

export default FlowRunScreen;
