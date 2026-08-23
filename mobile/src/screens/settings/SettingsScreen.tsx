/**
 * DataSail 移动端 — 设置页（A3 最小版，架构 §3 Tab4「我的」）
 *
 * 职责边界（路线图 A3 需求第 5 条）：仅显示当前用户名 + 服务器地址展示 + 退出登录。
 * B2 卡会整卡替换成完整版（分组列表/改地址/关于区），本文件届时被覆写——
 * A3 只保证 MainTabs 第四个 Tab 有真实可挂载的内容。
 */

import React, {useEffect, useState} from 'react';
import {ScrollView, StyleSheet, Text, View} from 'react-native';

import {logout} from '../../api/auth';
import type {UserOut} from '../../api/types';
import {me} from '../../api/auth';
import {useApiQuery} from '../../hooks/useApiQuery';
import {getBaseUrl} from '../../storage/secureStore';
import {AppCard, AppCardTitle, EmptyState, ErrorView} from '../../components';
import {PrimaryButton} from '../../components/PrimaryButton';
import {displayUsername} from '../auth/loginLogic';
import {colors, spacing, type as typeToken} from '../../theme';

export interface SettingsScreenProps {
  /** 退出登录后由 RootNavigator 注入：切回 AuthStack */
  onSignedOut: () => void;
}

export function SettingsScreen({
  onSignedOut,
}: SettingsScreenProps): React.JSX.Element {
  // me() 失败不阻断页面：用户名显示占位，登出仍可用
  const user = useApiQuery<UserOut>(() => me(), []);
  const [baseUrl, setBaseUrl] = useState('');
  const [signingOut, setSigningOut] = useState(false);

  useEffect(() => {
    let alive = true;
    getBaseUrl().then(u => {
      if (alive) {
        setBaseUrl(u);
      }
    });
    return () => {
      alive = false;
    };
  }, []);

  const doLogout = async () => {
    setSigningOut(true);
    try {
      await logout(); // 尽力而为：后端不可达也清本地 token
    } finally {
      setSigningOut(false);
      onSignedOut();
    }
  };

  const username = displayUsername(user.data);

  return (
    <ScrollView style={styles.container} contentContainerStyle={styles.content}>
      <Text style={styles.pageTitle}>我的</Text>

      <AppCard>
        <AppCardTitle>{username || '…'}</AppCardTitle>
        <Text style={styles.sub}>{username ? '当前账号' : '读取账号信息中'}</Text>
      </AppCard>

      <AppCard>
        <AppCardTitle>服务器</AppCardTitle>
        <Text style={styles.sub} numberOfLines={1}>
          {baseUrl || 'http://192.168.x.x:8000'}
        </Text>
        <Text style={styles.hint}>修改服务器地址将在后续版本提供（B2）</Text>
      </AppCard>

      {user.error && !user.data ? (
        <ErrorView error={user.error} onRetry={user.refetch} />
      ) : null}

      {username ? null : user.loading ? null : (
        <EmptyState emoji="👤" title="尚未获取到账号信息" hint="可下拉重试或重新登录" />
      )}

      <View style={styles.logoutWrap}>
        <PrimaryButton
          label={signingOut ? '退出中…' : '退出登录'}
          variant="danger"
          secondary
          loading={signingOut}
          onPress={doLogout}
        />
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: colors.bg,
  },
  content: {
    padding: spacing.lg,
  },
  pageTitle: {
    ...typeToken.title,
    color: colors.text,
    marginBottom: spacing.md,
  },
  sub: {
    ...typeToken.body,
    color: colors.textSub,
    marginTop: spacing.sm,
  },
  hint: {
    ...typeToken.caption,
    color: colors.textSub,
    marginTop: spacing.sm,
  },
  logoutWrap: {
    marginTop: spacing.xl,
  },
});
