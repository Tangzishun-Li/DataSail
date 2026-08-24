/**
 * DataSail 移动端 — 流程列表屏（C1 三屏之一）
 *
 * 架构 §5.2：卡片网格（两列）+ 本地搜索过滤 + 下拉刷新；
 * 骨架屏优先（第 5 条）/ 错误三态（第 6 条）/ 空态引导（第 7 条）。
 * 数据走 useApiQuery；触控目标 ≥44dp（token.touch.minTarget）。
 */

import React, {useMemo, useState} from 'react';
import {
  FlatList,
  RefreshControl,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import {useApiQuery} from '../../hooks/useApiQuery';
import {listFlows} from '../../api/flows';
import type {FlowSummary} from '../../api/types';
import {
  EmptyState,
  ErrorView,
  SkeletonList,
} from '../../components';
import {colors, spacing, touch, type as typeToken} from '../../theme';
import {FlowCard} from './components/FlowCard';
import {noOpNav, type FlowsNav} from './nav';
import {usePullToRefresh} from './pullToRefresh';

export interface FlowsListScreenProps {
  /** 导航回调注入（jest 用 noOpNav）；缺省无操作 */
  nav?: FlowsNav;
}

/** 搜索过滤：按名称/描述包含匹配（本地过滤即可，卡需求 2）。 */
export function filterFlows(
  flows: FlowSummary[],
  keyword: string,
): FlowSummary[] {
  const kw = keyword.trim().toLowerCase();
  if (!kw) {
    return flows;
  }
  return flows.filter(
    f =>
      f.name.toLowerCase().includes(kw) ||
      (f.description ?? '').toLowerCase().includes(kw),
  );
}

export function FlowsListScreen({
  nav = noOpNav,
}: FlowsListScreenProps): React.JSX.Element {
  const {data, loading, error, refetch} = useApiQuery<FlowSummary[]>(listFlows);
  const {refreshing, onRefresh} = usePullToRefresh(refetch);
  const [keyword, setKeyword] = useState('');

  const flows = useMemo(() => filterFlows(data ?? [], keyword), [data, keyword]);

  // 页标题恒显（加载/错误/成功三态都在，Tab 直显时有稳定的页面标识）
  return (
    <ScreenFrame>
      <Text style={styles.pageTitle}>流程</Text>
      {loading && !data ? (
        <SkeletonList rows={4} />
      ) : error ? (
        <ErrorView error={error} onRetry={refetch} />
      ) : (
        <>
          <View style={styles.searchBox}>
            <TextInput
              style={styles.searchInput}
              value={keyword}
              onChangeText={setKeyword}
              placeholder="搜索流程名称 / 描述"
              placeholderTextColor={colors.textSub}
              accessibilityLabel="搜索流程"
              testID="flows-search"
            />
          </View>
          <FlatList
            data={flows}
            keyExtractor={item => String(item.id)}
            numColumns={2}
            columnWrapperStyle={styles.column}
            contentContainerStyle={
              flows.length === 0 ? styles.listEmpty : styles.list
            }
            refreshControl={
              <RefreshControl refreshing={refreshing} onRefresh={onRefresh} />
            }
            renderItem={({item}) => (
              <FlowCard flow={item} onPress={() => nav.openDetail(item.id)} />
            )}
            ListEmptyComponent={
              <EmptyState
                emoji="🗂️"
                title={keyword ? '没有匹配的流程' : '还没有流程'}
                hint={
                  keyword
                    ? '换个关键词试试'
                    : '去 Web 端创建第一个流程，手机端随时查看状态与触发运行'
                }
              />
            }
          />
        </>
      )}
    </ScreenFrame>
  );
}

/** 页面框架：bg 底 + 安全区内边距（三屏共用布局骨架）。 */
export function ScreenFrame({
  children,
}: {
  children: React.ReactNode;
}): React.JSX.Element {
  return <View style={styles.frame}>{children}</View>;
}

const styles = StyleSheet.create({
  frame: {
    flex: 1,
    backgroundColor: colors.bg,
    paddingTop: spacing.lg,
    paddingHorizontal: spacing.lg,
  },
  pageTitle: {
    ...typeToken.title,
    color: colors.text,
    marginBottom: spacing.md,
  },
  searchBox: {
    marginBottom: spacing.md,
  },
  searchInput: {
    minHeight: touch.minTarget,
    borderRadius: 10,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.border,
    backgroundColor: colors.card,
    paddingHorizontal: spacing.md,
    fontSize: typeToken.body.fontSize,
    color: colors.text,
  },
  list: {
    paddingBottom: spacing.xl * 2,
  },
  listEmpty: {
    flexGrow: 1,
  },
  column: {
    gap: spacing.md,
    paddingRight: 0,
  },
});

export default FlowsListScreen;
