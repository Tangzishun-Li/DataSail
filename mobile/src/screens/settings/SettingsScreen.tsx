/**
 * DataSail 移动端 — 设置页完整版（B2，架构 §3 Tab4「我的」）
 *
 * 替换 A3 最小版。分组列表（轨道文本 §三所有权：screens/settings/**）：
 *   账号区   头像字符 / 昵称 / 角色徽标 —— me()（UserOut）
 *   服务器区 当前地址 + 点击弹 Dialog 改地址 → setBaseUrl → 强制重新登录
 *            （旧 token 属旧实例必然作废：清 token 回登录页 + Toast 说明）
 *   通知区   免打扰时段只读展示 —— GET /api/me/notify-preferences
 *   关于区   App 版本 1.4.0-alpha / 后端版本 GET /api/meta / 开源许可行
 *   退出登录 二次确认 Dialog → logout() API + 清 token → onSignedOut()
 *
 * 纯逻辑（校验/后果决策/展示归并）在 settingsLogic.ts，单测直接打它。
 */

import React, {useEffect, useMemo, useState} from 'react';
import {
  ActivityIndicator,
  Modal,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from 'react-native';

import {logout} from '../../api/auth';
import {getMeta, getNotifyPreferences} from '../../api/settings';
import type {MetaInfo, NotifyPreferences} from '../../api/settings';
import type {ApiError} from '../../api/client';
import type {UserOut} from '../../api/types';
import {me} from '../../api/auth';
import {useApiQuery} from '../../hooks/useApiQuery';
import {getBaseUrl, setBaseUrl} from '../../storage/secureStore';
import {AppCard} from '../../components';
import {PrimaryButton} from '../../components/PrimaryButton';
import {
  accountTitle,
  avatarChar,
  decideServerSwitch,
  formatQuietHours,
  LICENSE_LINE,
  APP_VERSION,
  roleLabel,
  validateBaseUrl,
} from './settingsLogic';
import {colors, radius, spacing, touch, type as typeToken} from '../../theme';

export interface SettingsScreenProps {
  /** 退出登录后由 RootNavigator 注入：切回 AuthStack */
  onSignedOut: () => void;
}

/** 页内轻提示条（Toast 语义；RN 无全局 Toast，不引白名单外依赖） */
function Toast({message}: {message: string}): React.JSX.Element {
  return (
    <View pointerEvents="none" style={styles.toastWrap} testID="toast">
      <Text style={styles.toastText}>{message}</Text>
    </View>
  );
}

interface SettingsSectionProps {
  title: string;
  children: React.ReactNode;
}

/** 分组容器：组标题 + 白卡 */
function SettingsSection({
  title,
  children,
}: SettingsSectionProps): React.JSX.Element {
  return (
    <View style={styles.section}>
      <Text style={styles.sectionTitle}>{title}</Text>
      <View style={styles.sectionCard}>{children}</View>
    </View>
  );
}

interface SettingsRowProps {
  label: string;
  value?: string | null;
  /** 值占位（加载中） */
  loading?: boolean;
  onPress?: () => void;
  trailing?: React.ReactNode;
  testID?: string;
}

/** 组内行：名称居左、值居右（≥44dp 触控目标） */
function SettingsRow({
  label,
  value,
  loading = false,
  onPress,
  trailing,
  testID,
}: SettingsRowProps): React.JSX.Element {
  const body = (
    <>
      <Text style={styles.rowLabel}>{label}</Text>
      <View style={styles.rowValueBox}>
        {loading ? (
          <ActivityIndicator size="small" color={colors.textSub} />
        ) : value != null && value !== '' ? (
          <Text
            style={[styles.rowValue, onPress ? styles.rowAction : null]}
            numberOfLines={1}>
            {value}
          </Text>
        ) : null}
        {trailing}
      </View>
    </>
  );
  if (onPress) {
    return (
      <TouchableOpacity
        style={styles.row}
        activeOpacity={0.7}
        onPress={onPress}
        accessibilityRole="button"
        testID={testID}>
        {body}
      </TouchableOpacity>
    );
  }
  return (
    <View style={styles.row} testID={testID}>
      {body}
    </View>
  );
}

export function SettingsScreen({
  onSignedOut,
}: SettingsScreenProps): React.JSX.Element {
  // me/meta 失败均不阻断页面：对应行显示重试入口，其余分组照常可用
  const user = useApiQuery<UserOut>(() => me(), []);
  const meta = useApiQuery<MetaInfo>(() => getMeta(), []);
  const notify = useApiQuery<NotifyPreferences>(() => getNotifyPreferences(), []);

  const [baseUrl, setBaseUrlState] = useState('');
  const [editVisible, setEditVisible] = useState(false);
  const [draftUrl, setDraftUrl] = useState('');
  const [draftError, setDraftError] = useState<string | null>(null);
  const [savingUrl, setSavingUrl] = useState(false);
  const [confirmLogout, setConfirmLogout] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const [toastMsg, setToastMsg] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    getBaseUrl().then(u => {
      if (alive) {
        setBaseUrlState(u);
      }
    });
    return () => {
      alive = false;
    };
  }, []);

  // Toast 自动消失
  useEffect(() => {
    if (!toastMsg) {
      return;
    }
    const timer = setTimeout(() => setToastMsg(null), 2200);
    return () => clearTimeout(timer);
  }, [toastMsg]);

  const username = accountTitle(user.data);

  /* ---------------- 改服务器地址 ---------------- */

  const openEditServer = () => {
    setDraftUrl(baseUrl);
    setDraftError(null);
    setEditVisible(true);
  };

  const saveServerUrl = async () => {
    const invalid = validateBaseUrl(draftUrl);
    if (invalid) {
      setDraftError(invalid);
      return;
    }
    const decision = decideServerSwitch(draftUrl, baseUrl);
    if (!decision.shouldSignOut) {
      setEditVisible(false);
      setToastMsg(decision.toast);
      return;
    }
    setSavingUrl(true);
    try {
      // 先持久化新地址再清 token：回登录页后表单预填的就是新地址
      await setBaseUrl(draftUrl.trim());
      await logout(); // 尽力而为调旧实例留痕；失败也照常清本地 token
      setBaseUrlState(draftUrl.trim());
      setEditVisible(false);
      setSavingUrl(false);
      setToastMsg(decision.toast);
      onSignedOut();
      return;
    } catch {
      // 存储层异常不阻断流程：仍回登录页让用户重登
      setEditVisible(false);
      setSavingUrl(false);
      onSignedOut();
      return;
    }
  };

  /* ---------------- 退出登录 ---------------- */

  const doLogout = async () => {
    setSigningOut(true);
    try {
      await logout(); // 尽力而为：后端不可达也清本地 token
    } finally {
      setSigningOut(false);
      onSignedOut();
    }
  };

  const quietLabel = useMemo(
    () =>
      notify.loading && !notify.data
        ? null
        : formatQuietHours(
            notify.data?.quiet_start_min ?? null,
            notify.data?.quiet_end_min ?? null,
          ),
    [notify.loading, notify.data],
  );

  return (
    <View style={styles.root}>
      <ScrollView
        style={styles.container}
        contentContainerStyle={styles.content}>
        <Text style={styles.pageTitle}>我的</Text>

        {/* 账号区 */}
        <SettingsSection title="账号">
          <View style={styles.accountRow} testID="account-block">
            <View style={styles.avatar}>
              <Text style={styles.avatarText}>{avatarChar(user.data)}</Text>
            </View>
            <View style={styles.accountMain}>
              {username ? (
                <Text style={styles.accountName}>{username}</Text>
              ) : user.error ? (
                <Text style={styles.accountName}>账号信息获取失败</Text>
              ) : (
                <Text style={styles.accountName}>…</Text>
              )}
              {user.data?.email ? (
                <Text style={styles.accountSub}>{user.data.email}</Text>
              ) : null}
            </View>
            <View style={styles.roleBadge}>
              <Text style={styles.roleText}>{roleLabel(user.data)}</Text>
            </View>
          </View>
          {user.error ? (
            <TouchableOpacity
              style={styles.inlineRetry}
              onPress={user.refetch}
              accessibilityRole="button">
              <Text style={styles.inlineRetryText}>
                重试（{user.error.message}）
              </Text>
            </TouchableOpacity>
          ) : null}
        </SettingsSection>

        {/* 服务器区 */}
        <SettingsSection title="服务器">
          <SettingsRow
            label="当前地址"
            value={baseUrl || '读取中…'}
            onPress={openEditServer}
            trailing={<Text style={styles.chevron}>›</Text>}
            testID="server-row"
          />
          <SettingsRow
            label="修改地址"
            value="切换后需重新登录"
            onPress={openEditServer}
            trailing={<Text style={styles.chevron}>›</Text>}
          />
        </SettingsSection>

        {/* 通知区（只读） */}
        <SettingsSection title="通知">
          <SettingsRow
            label="免打扰时段"
            value={quietLabel ?? ''}
            loading={notify.loading && !notify.data}
            testID="quiet-row"
          />
          {notify.error ? (
            <TouchableOpacity
              style={styles.inlineRetry}
              onPress={notify.refetch}
              accessibilityRole="button">
              <Text style={styles.inlineRetryText}>
                重试（{notify.error.message}）
              </Text>
            </TouchableOpacity>
          ) : null}
        </SettingsSection>

        {/* 关于区 */}
        <SettingsSection title="关于">
          <SettingsRow label="App 版本" value={APP_VERSION} />
          <SettingsRow
            label="后端版本"
            value={
              meta.data ? `${meta.data.name} ${meta.data.version}` : undefined
            }
            loading={meta.loading && !meta.data}
          />
          <SettingsRow label="开源许可" value="MIT License" />
        </SettingsSection>
        {meta.error ? (
          <TouchableOpacity
            style={styles.inlineRetryLoose}
            onPress={meta.refetch}
            accessibilityRole="button">
            <Text style={styles.inlineRetryText}>
              后端版本获取失败，点此重试（{meta.error.message}）
            </Text>
          </TouchableOpacity>
        ) : null}

        {/* 退出登录 */}
        <View style={styles.logoutWrap} testID="logout-button">
          <PrimaryButton
            label={signingOut ? '退出中…' : '退出登录'}
            variant="danger"
            secondary
            loading={signingOut}
            onPress={() => setConfirmLogout(true)}
          />
        </View>
      </ScrollView>

      {/* 改服务器地址 Dialog */}
      <Modal
        visible={editVisible}
        transparent
        animationType="fade"
        onRequestClose={() => setEditVisible(false)}>
        <View style={styles.modalMask}>
          <View style={styles.modalCard}>
            <Text style={styles.modalTitle}>修改服务器地址</Text>
            <TextInput
              style={styles.input}
              value={draftUrl}
              onChangeText={t => {
                setDraftUrl(t);
                if (draftError) {
                  setDraftError(null);
                }
              }}
              placeholder="http://192.168.x.x:8000"
              placeholderTextColor={colors.textSub}
              autoCapitalize="none"
              autoCorrect={false}
              keyboardType="url"
              editable={!savingUrl}
              testID="server-input"
            />
            {draftError ? (
              <Text style={styles.fieldError}>{draftError}</Text>
            ) : (
              <Text style={styles.modalHint}>
                切换服务器后当前登录将失效，需要重新登录。
              </Text>
            )}
            <View style={styles.modalBtnRow}>
              <View style={styles.modalBtn}>
                <PrimaryButton
                  label="取消"
                  variant="primary"
                  secondary
                  disabled={savingUrl}
                  onPress={() => setEditVisible(false)}
                />
              </View>
              <View style={styles.modalBtn}>
                <PrimaryButton
                  label="保存并重新登录"
                  loading={savingUrl}
                  onPress={saveServerUrl}
                />
              </View>
            </View>
          </View>
        </View>
      </Modal>

      {/* 退出登录二次确认 Dialog */}
      <Modal
        visible={confirmLogout}
        transparent
        animationType="fade"
        onRequestClose={() => setConfirmLogout(false)}>
        <View style={styles.modalMask}>
          <View style={styles.modalCard}>
            <Text style={styles.modalTitle}>退出登录</Text>
            <Text style={styles.modalHint}>
              确定要退出当前账号吗？退出后需要重新输入服务器地址与凭据。
            </Text>
            <View style={styles.modalBtnRow}>
              <View style={styles.modalBtn}>
                <PrimaryButton
                  label="取消"
                  variant="primary"
                  secondary
                  disabled={signingOut}
                  onPress={() => setConfirmLogout(false)}
                />
              </View>
              <View style={styles.modalBtn}>
                <PrimaryButton
                  label="确定退出"
                  variant="danger"
                  loading={signingOut}
                  onPress={async () => {
                    setConfirmLogout(false);
                    await doLogout();
                  }}
                />
              </View>
            </View>
          </View>
        </View>
      </Modal>

      {toastMsg ? <Toast message={toastMsg} /> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  root: {
    flex: 1,
    backgroundColor: colors.bg,
  },
  container: {
    flex: 1,
  },
  content: {
    padding: spacing.lg,
    paddingBottom: spacing.xl + spacing.lg,
  },
  pageTitle: {
    ...typeToken.title,
    fontSize: 22,
    color: colors.text,
    marginBottom: spacing.md,
  },
  section: {
    marginBottom: spacing.lg,
  },
  sectionTitle: {
    ...typeToken.caption,
    color: colors.textSub,
    marginBottom: spacing.sm,
    marginLeft: spacing.xs,
  },
  sectionCard: {
    backgroundColor: colors.card,
    borderRadius: radius.card,
    paddingHorizontal: spacing.lg,
  },
  row: {
    minHeight: touch.rowMinHeight,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingVertical: spacing.md,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: colors.border,
  },
  rowLabel: {
    ...typeToken.body,
    color: colors.text,
  },
  rowValueBox: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'flex-end',
    gap: spacing.xs,
    marginLeft: spacing.lg,
  },
  rowValue: {
    ...typeToken.body,
    color: colors.textSub,
    textAlign: 'right',
  },
  rowAction: {
    color: colors.primary,
  },
  chevron: {
    fontSize: 20,
    color: colors.textSub,
  },
  accountRow: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingVertical: spacing.lg,
    gap: spacing.md,
  },
  avatar: {
    width: 52,
    height: 52,
    borderRadius: 26,
    backgroundColor: colors.muted,
    alignItems: 'center',
    justifyContent: 'center',
  },
  avatarText: {
    fontSize: 22,
    fontWeight: '600',
    color: colors.primary,
  },
  accountMain: {
    flex: 1,
  },
  accountName: {
    ...typeToken.title,
    color: colors.text,
  },
  accountSub: {
    ...typeToken.caption,
    color: colors.textSub,
    marginTop: 2,
  },
  roleBadge: {
    backgroundColor: colors.muted,
    borderRadius: radius.badge,
    paddingVertical: spacing.xs,
    paddingHorizontal: spacing.md,
  },
  roleText: {
    ...typeToken.caption,
    color: colors.textSub,
  },
  inlineRetry: {
    minHeight: touch.minTarget,
    justifyContent: 'center',
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: colors.border,
  },
  inlineRetryLoose: {
    minHeight: touch.minTarget,
    justifyContent: 'center',
    marginTop: -spacing.md,
    marginBottom: spacing.lg,
  },
  inlineRetryText: {
    ...typeToken.caption,
    color: colors.danger,
  },
  logoutWrap: {
    marginTop: spacing.md,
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
    maxWidth: 360,
    backgroundColor: colors.card,
    borderRadius: radius.card,
    padding: spacing.lg,
  },
  modalTitle: {
    ...typeToken.title,
    color: colors.text,
    marginBottom: spacing.md,
  },
  input: {
    minHeight: 48,
    borderRadius: radius.button,
    backgroundColor: colors.bg,
    borderWidth: 1,
    borderColor: colors.border,
    paddingHorizontal: spacing.md,
    fontSize: typeToken.body.fontSize,
    color: colors.text,
  },
  fieldError: {
    ...typeToken.caption,
    color: colors.danger,
    marginTop: spacing.sm,
  },
  modalHint: {
    ...typeToken.caption,
    color: colors.textSub,
    marginTop: spacing.sm,
  },
  modalBtnRow: {
    flexDirection: 'row',
    gap: spacing.sm,
    marginTop: spacing.lg,
  },
  modalBtn: {
    flex: 1,
  },
  toastWrap: {
    position: 'absolute',
    left: 0,
    right: 0,
    bottom: 48,
    alignItems: 'center',
  },
  toastText: {
    backgroundColor: 'rgba(17,24,39,0.85)',
    color: '#ffffff',
    ...typeToken.caption,
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.sm,
    borderRadius: radius.badge,
    overflow: 'hidden',
  },
});
