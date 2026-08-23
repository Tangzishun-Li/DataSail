/**
 * DataSail 移动端 — 监控 Tab（B1，架构 §3 Tab3）
 *
 * 路线图 B1 需求 3：运行列表（时间倒序），状态筛选 chips（全部/成功/失败/
 * 运行中），状态徽标色映射（success绿/warning黄/danger红，theme token），
 * 下拉刷新+分页加载；点行展开内联详情（入参摘要/错误信息）。
 *
 * 数据源：GET /api/runs?status&limit&offset  来源 runs.py:193-318
 * （默认排序 id desc = 时间倒序 runs.py:144-155；total 为过滤后总数
 *  runs.py:316-318，分页据此判尽）。
 *
 * 交互规范（架构 §5.2）：骨架屏优先 / ErrorView 三态 / 下拉刷新 /
 * 触控目标 ≥44dp / 徽标色走 StatusBadge（token）。
 */

import React, {useCallback, useEffect, useRef, useState} from 'react';
import {
  FlatList,
  RefreshControl,
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
} from 'react-native';

import {listRuns, type RunStatusFilter} from '../../api/monitor';
import type {RunRow} from '../../api/types';
import {
  EmptyState,
  ErrorView,
  SkeletonList,
  StatusBadge,
} from '../../components';
import {colors, radius, spacing, touch, type as typeToken} from '../../theme';
import {formatRelativeTime} from '../../utils/format';
import {
  durationLabel,
  expandedDetailOf,
  mergePage,
  runStatusLabel,
  runStatusTone,
  runTitleOf,
  STATUS_CHIPS,
} from './monitorLogic';

/** 每页条数（后端上限 500，runs.py:228 limit le=500） */
const PAGE_SIZE = 20;

type FilterKey = (typeof STATUS_CHIPS)[number]['key'];

/** chips key → 后端 status 参数（'all' 不传参 = 不过滤，runs.py:254-255） */
function chipToStatus(key: FilterKey): RunStatusFilter {
  return key === 'all' ? 'all' : key;
}

export function MonitorScreen(): React.JSX.Element {
  const [filter, setFilter] = useState<FilterKey>('all');
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [items, setItems] = useState<RunRow[]>([]);
  const [hasMore, setHasMore] = useState(true);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<Error | null>(null);

  // 最新已提交列表放 ref：翻页合并基准不依赖渲染时序；
  // offsetRef 按「原始页大小」累进（而非去重后长度）——整页重复行时窗口
  // 仍会前进，最终由后端空页终止翻页（mergePage 注释同款口径）
  const itemsRef = useRef<RunRow[]>([]);
  const offsetRef = useRef(0);
  const reqIdRef = useRef(0);

  /**
   * 单一取数路径：reset=true 拉第一页（筛选切换/下拉刷新），
   * 否则从 offsetRef 续拉下一页；reqId 丢弃竞态旧响应。
   */
  const fetchPage = useCallback(
    async (reset: boolean) => {
      const reqId = ++reqIdRef.current;
      const offset = reset ? 0 : offsetRef.current;
      if (reset) {
        setLoading(true);
      }
      try {
        const page = await listRuns({
          status: chipToStatus(filter),
          limit: PAGE_SIZE,
          offset,
        });
        if (reqId !== reqIdRef.current) {
          return; // 竞态旧响应丢弃（快速切筛选时）
        }
        const merged = mergePage(reset ? [] : itemsRef.current, page);
        itemsRef.current = merged.items;
        setItems(merged.items);
        setHasMore(merged.hasMore);
        setError(null);
        // 窗口按「原始页大小」前进（而非去重后长度）：整页重复行时窗口仍会
        // 前进，最终由后端空页/hasMore=false 终止，避免活锁
        offsetRef.current = offset + page.items.length;
      } catch (e) {
        if (reqId === reqIdRef.current) {
          setError(e instanceof Error ? e : new Error(String(e)));
        }
      } finally {
        if (reqId === reqIdRef.current) {
          setLoading(false);
        }
      }
    },
    [filter],
  );

  // 筛选变化 → 自动重拉第一页
  useEffect(() => {
    void fetchPage(true);
  }, [fetchPage]);

  const loadMore = () => {
    if (loading || !hasMore || error !== null) {
      return;
    }
    void fetchPage(false); // offset 已在 fetchPage 内按原始页大小累进
  };

  const toggleExpand = (id: number) => {
    setExpandedId(cur => (cur === id ? null : id));
  };

  const renderItem = useCallback(
    ({item}: {item: RunRow}) => {
      const detailRows = expandedDetailOf(item);
      const expanded = expandedId === item.id;
      return (
        <TouchableOpacity
          style={styles.rowCard}
          activeOpacity={0.9}
          onPress={() => toggleExpand(item.id)}
          accessibilityRole="button"
          accessibilityLabel={`运行 ${runTitleOf(item)} ${runStatusLabel(item.status)}，点按${expanded ? '收起' : '展开'}详情`}
          testID="monitor-row">
          <View style={styles.rowMain}>
            <Text style={styles.rowTitle} numberOfLines={1}>
              {runTitleOf(item)}
            </Text>
            <Text style={styles.rowSub} numberOfLines={1}>
              {formatRelativeTime(item.created_at)} · {durationLabel(item.duration_ms)}
            </Text>
            {expanded ? (
              <View style={styles.detailBox} testID="monitor-row-detail">
                {detailRows.map(d => (
                  <View key={d.label} style={styles.detailLine}>
                    <Text style={styles.detailLabel}>{d.label}</Text>
                    <Text
                      numberOfLines={3}
                      style={[
                        styles.detailValue,
                        d.label === '错误信息' ? styles.detailError : null,
                      ]}>
                      {d.value}
                    </Text>
                  </View>
                ))}
              </View>
            ) : null}
          </View>
          <StatusBadge
            label={runStatusLabel(item.status)}
            tone={runStatusTone(item.status)}
          />
        </TouchableOpacity>
      );
    },
    [expandedId],
  );

  return (
    <View style={styles.container}>
      <View style={styles.chipBar}>
        {STATUS_CHIPS.map(chip => {
          const active = filter === chip.key;
          return (
            <TouchableOpacity
              key={chip.key}
              style={[styles.chip, active ? styles.chipActive : null]}
              onPress={() => setFilter(chip.key)}
              accessibilityRole="button"
              accessibilityState={{selected: active}}
              accessibilityLabel={`筛选 ${chip.label}`}
              testID={`chip-${chip.key}`}>
              <Text style={[styles.chipText, active ? styles.chipTextActive : null]}>
                {chip.label}
              </Text>
            </TouchableOpacity>
          );
        })}
      </View>

      <FlatList
        data={items}
        keyExtractor={r => `run-${r.id}`}
        renderItem={renderItem}
        refreshControl={
          <RefreshControl
            refreshing={loading && itemsRef.current.length > 0}
            onRefresh={() => void fetchPage(true)}
          />
        }
        onEndReachedThreshold={0.25}
        onEndReached={loadMore}
        contentContainerStyle={styles.listContent}
        ListEmptyComponent={
          loading ? (
            <SkeletonList rows={3} />
          ) : error ? (
            <ErrorView error={error} onRetry={() => void fetchPage(true)} />
          ) : (
            <EmptyState
              emoji="🛰️"
              title="暂无符合条件的运行"
              hint="换个筛选条件，或去 Web 端触发一次流程"
            />
          )
        }
      />
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: colors.bg,
  },
  listContent: {
    paddingBottom: spacing.xl,
    flexGrow: 1,
  },
  chipBar: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    paddingHorizontal: spacing.md,
    paddingTop: spacing.md,
    paddingBottom: spacing.xs,
  },
  chip: {
    borderRadius: radius.badge,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.border,
    backgroundColor: colors.card,
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.sm,
    marginRight: spacing.sm,
    marginBottom: spacing.sm,
    minHeight: touch.minTarget - 8,
    justifyContent: 'center',
  },
  chipActive: {
    backgroundColor: colors.primary,
    borderColor: colors.primary,
  },
  chipText: {
    ...typeToken.caption,
    color: colors.textSub,
    fontWeight: '600',
  },
  chipTextActive: {
    color: '#ffffff',
  },
  rowCard: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    backgroundColor: colors.card,
    borderRadius: radius.card,
    minHeight: touch.rowMinHeight,
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.md,
    marginHorizontal: spacing.md,
    marginBottom: spacing.sm,
  },
  rowMain: {
    flex: 1,
    marginRight: spacing.sm,
  },
  rowTitle: {
    ...typeToken.body,
    fontWeight: '600',
    color: colors.text,
  },
  rowSub: {
    ...typeToken.caption,
    color: colors.textSub,
    marginTop: 2,
  },
  detailBox: {
    marginTop: spacing.sm,
    backgroundColor: colors.muted,
    borderRadius: radius.button,
    padding: spacing.md,
  },
  detailLine: {
    flexDirection: 'row',
    marginBottom: spacing.xs,
  },
  detailLabel: {
    ...typeToken.caption,
    width: 72,
    color: colors.textSub,
  },
  detailValue: {
    ...typeToken.caption,
    flex: 1,
    color: colors.text,
  },
  detailError: {
    color: colors.danger,
  },
});

export default MonitorScreen;
