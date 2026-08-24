/**
 * DataSail 移动端 — 工作台 Tab（B1，架构 §3 Tab1）
 *
 * 路线图 B1 需求 2：顶部问候+日期；四宫格统计卡（流程数/今日运行/成功率/
 * 待处理通知，端点字段为准）；最近运行列表（5 条，点击跳监控 Tab）。
 *
 * 数据源（对照 backend 源码，注释见 src/api/stats.ts / monitor.ts）：
 *   GET /api/stats/overview?days=7   stats.py:41-184
 *   GET /api/flows                   flows.py:194-246（取长度做流程数）
 *   GET /api/runs?limit=5            runs.py:193-318（默认 id desc 时间倒序）
 *   GET /api/notifications/unread-count  notifications.py:121-135
 *
 * 交互规范（架构 §5.2）：骨架屏优先 / ErrorView 三态 / 下拉刷新 /
 * 卡片即入口（用户认可的卡片审美：白底圆角、名称+徽标+关键数字）。
 */

import React, {useCallback, useMemo, useState} from 'react';
import {
  FlatList,
  RefreshControl,
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
} from 'react-native';
import {useNavigation} from '@react-navigation/native';

import {
  getUnreadCount,
  listRuns,
} from '../../api/monitor';
import {getStatsOverview, listFlowsForCount} from '../../api/stats';
import type {RunRow} from '../../api/types';
import {
  EmptyState,
  ErrorView,
  SkeletonList,
  StatusBadge,
} from '../../components';
import {useApiQuery} from '../../hooks/useApiQuery';
import {TAB_MONITOR} from '../../navigation/routeNames';
import {colors, radius, spacing, touch, type as typeToken} from '../../theme';
import {formatRelativeTime} from '../../utils/format';
import {
  buildStatTiles,
  dateLineOf,
  durationText,
  greetingOf,
} from './dashboardLogic';
import {runStatusLabel, runStatusTone, runTitleOf} from '../monitor/monitorLogic';
import {OrgSwitcher} from './OrgSwitcher';

/** 最近运行条数（路线图 B1 需求 2：5 条） */
const RECENT_RUN_COUNT = 5;

export function DashboardScreen(): React.JSX.Element {
  const navigation = useNavigation<{navigate: (name: string) => void}>();

  // orgspace：四路查询的 deps 挂组织上下文——切组织后 contextTick 变化触发全量重拉，
  // 新请求由 client.ts 统一带上新 X-Org-Id（后端按组织过滤，前端透传即可）
  const [orgContext, setOrgContext] = useState(0);
  const onContextChange = useCallback(() => setOrgContext(t => t + 1), []);

  const overview = useApiQuery(() => getStatsOverview(), [orgContext]);
  const flows = useApiQuery(() => listFlowsForCount(), [orgContext]);
  const recent = useApiQuery<RunRow[]>(
    () => listRuns({limit: RECENT_RUN_COUNT}).then(r => r.items),
    [orgContext],
  );
  const unread = useApiQuery(
    () => getUnreadCount().then(r => r.count),
    [orgContext],
  );

  // 问候/日期在渲染期计算即可，不进状态（避免定时器常驻）
  const now = new Date();
  // 测试注入点：__tests__ 通过 jest.spyOn(new Date) 控制时段；生产直读系统时间
  const greeting = useMemo(
    () => greetingOf(now.getHours()),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [now.getHours()],
  );
  const dateLine = useMemo(
    () => dateLineOf(now),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [now.getFullYear(), now.getMonth(), now.getDate()],
  );

  const tiles = buildStatTiles({
    overview: overview.data,
    overviewLoading: overview.loading,
    flowCount: flows.data === null ? null : flows.data.length,
    unreadCount: unread.data,
  });

  const refreshing =
    overview.loading || flows.loading || recent.loading || unread.loading;
  const refetchAll = () => {
    overview.refetch();
    flows.refetch();
    recent.refetch();
    unread.refetch();
  };

  const renderRunRow = ({item}: {item: RunRow}) => (
    <TouchableOpacity
      style={styles.runRow}
      activeOpacity={0.85}
      onPress={() => navigation.navigate(TAB_MONITOR)}
      accessibilityRole="button"
      accessibilityLabel={`最近运行 ${runTitleOf(item)} ${runStatusLabel(item.status)}`}
      testID="dashboard-recent-row">
      <View style={styles.runRowMain}>
        <Text style={styles.runRowTitle} numberOfLines={1}>
          {runTitleOf(item)}
        </Text>
        <Text style={styles.runRowSub} numberOfLines={1}>
          {formatRelativeTime(item.created_at)}
          {item.duration_ms !== null && item.duration_ms !== undefined
            ? ` · ${durationText(item.duration_ms) ?? '—'}`
            : ''}
        </Text>
      </View>
      <StatusBadge
        label={runStatusLabel(item.status)}
        tone={runStatusTone(item.status)}
      />
    </TouchableOpacity>
  );

  return (
    <View style={styles.container}>
      <FlatList
        data={recent.data ?? []}
        keyExtractor={r => `run-${r.id}`}
        renderItem={renderRunRow}
        ListHeaderComponent={
          <View>
            {/* 顶部问候 + 日期 + 组织切换器（orgspace P4-J） */}
            <View style={styles.heroBox}>
              <View style={styles.heroTopRow}>
                <Text style={styles.greeting}>{greeting}</Text>
                <OrgSwitcher onContextChange={onContextChange} />
              </View>
              <Text style={styles.dateLine}>{dateLine}</Text>
            </View>

            {/* 四宫格统计卡 */}
            <View style={styles.grid}>
              {tiles.map(t => (
                <View key={t.key} style={styles.tile} testID="stat-tile">
                  <View style={styles.tileInner}>
                    <Text style={styles.tileLabel}>{t.label}</Text>
                    <Text style={styles.tileValue}>{t.value}</Text>
                  </View>
                </View>
              ))}
            </View>

            {/* 最近运行标题行 */}
            <View style={styles.sectionHead}>
              <Text style={styles.sectionTitle}>最近运行</Text>
              <TouchableOpacity
                onPress={() => navigation.navigate(TAB_MONITOR)}
                accessibilityRole="button"
                accessibilityLabel="查看全部运行"
                testID="dashboard-goto-monitor">
                <Text style={styles.sectionLink}>全部 ›</Text>
              </TouchableOpacity>
            </View>

            {/* 列表三态：骨架 / 错误 / 空 */}
            {recent.loading ? <SkeletonList rows={3} /> : null}
            {!recent.loading && recent.error ? (
              <ErrorView error={recent.error} onRetry={recent.refetch} />
            ) : null}
            {!recent.loading && !recent.error && recent.data !== null && recent.data.length === 0 ? (
              <EmptyState
                emoji="🛰️"
                title="还没有运行记录"
                hint="去 Web 端创建并运行第一个流程吧"
              />
            ) : null}
          </View>
        }
        refreshControl={
          <RefreshControl refreshing={refreshing} onRefresh={refetchAll} />
        }
        contentContainerStyle={styles.listContent}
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
  },
  heroBox: {
    paddingHorizontal: spacing.lg,
    paddingTop: spacing.xl,
    paddingBottom: spacing.md,
  },
  heroTopRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  greeting: {
    ...typeToken.title,
    fontSize: 22,
    color: colors.text,
  },
  dateLine: {
    ...typeToken.caption,
    color: colors.textSub,
    marginTop: spacing.xs,
  },
  grid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    paddingHorizontal: spacing.md,
  },
  tile: {
    width: '50%',
    padding: spacing.sm,
  },
  tileInner: {
    backgroundColor: colors.card,
    borderRadius: radius.card,
    padding: spacing.lg,
    minHeight: touch.minTarget + spacing.lg,
  },
  tileLabel: {
    ...typeToken.caption,
    color: colors.textSub,
  },
  tileValue: {
    fontSize: typeToken.title.fontSize + 9,
    fontWeight: '700',
    color: colors.text,
    marginTop: spacing.xs,
  },
  sectionHead: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: spacing.lg,
    paddingTop: spacing.md,
    paddingBottom: spacing.sm,
  },
  sectionTitle: {
    ...typeToken.title,
    color: colors.text,
  },
  sectionLink: {
    ...typeToken.body,
    color: colors.primary,
  },
  runCard: {
    marginHorizontal: spacing.md,
    marginBottom: spacing.sm,
  },
  runRow: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.card,
    borderRadius: radius.card,
    minHeight: touch.rowMinHeight,
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.md,
    marginHorizontal: spacing.md,
    marginBottom: spacing.sm,
  },
  runRowMain: {
    flex: 1,
    marginRight: spacing.sm,
  },
  runRowTitle: {
    ...typeToken.body,
    fontWeight: '600',
    color: colors.text,
  },
  runRowSub: {
    ...typeToken.caption,
    color: colors.textSub,
    marginTop: 2,
  },
});

export default DashboardScreen;
