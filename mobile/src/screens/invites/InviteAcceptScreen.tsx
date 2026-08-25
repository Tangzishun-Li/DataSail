/**
 * DataSail 移动端 — 邀请接受屏（X3）
 *
 * 数据流：深链 datasail://invite/{token} → previewInvite(auth:false) 渲染
 * 组织名/邀请人/角色/有效期 → 已登录直接 accept；未登录先「去登录」，
 * 登录成功回本屏再一键接受。
 *
 * 失败态与 Web InviteAcceptPage 同口径：404 伪造/不存在、410 撤销或过期、
 * 其余网络/服务端错误给 ErrorView 重试。接受成功 → onAccepted 回调
 * （父层 RootNavigator 切 authenticated 进主界面）。
 *
 * 登录态判定复用 storage/secureStore.getToken()（启动门禁同源，不引入新状态源）；
 * 角色中文映射本地冻结一份（mobile/src/api/orgs.ts 属主是 P4-J，不跨卡 import）。
 */

import React, {useCallback, useEffect, useState} from 'react';
import {
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';

import {acceptInvite, previewInvite, type InvitePreview} from '../../api/invites';
import type {ApiError} from '../../api/client';
import {ErrorView} from '../../components/ErrorView';
import {PrimaryButton} from '../../components/PrimaryButton';
import {SkeletonList} from '../../components/SkeletonList';
import {getToken} from '../../storage/secureStore';
import {colors, radius, spacing, type as typeToken} from '../../theme';

/** 入组角色中文化（owner 不经邀请流转，后端 422 拒绝，无需映射） */
const ROLE_LABELS: Record<string, string> = {
  admin: '管理员',
  editor: '编辑者',
  viewer: '只读',
};

/** 角色 → 中文（导出供单测断言；未知值原样透传防后端扩枚举时白屏） */
export function roleLabelOf(role: string): string {
  return ROLE_LABELS[role] ?? role;
}

export interface InviteAcceptScreenProps {
  /** 邀请明文 token（深链/扫码入口提取） */
  token: string;
  /** 一键接受成功（已入组）→ 父层进主界面 */
  onAccepted: () => void;
  /** 未登录点「去登录」→ 父层切 AuthStack；登录完成由 LoginScreen 回调接管 */
  onGoLogin: () => void;
}

type Phase = 'loading' | 'ready' | 'accepted' | 'failed';

/** ISO → 本地 yyyy-MM-dd HH:mm（无效值原样返回，不抛） */
export function fmtExpires(iso: string): string {
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) {
    return iso;
  }
  const p = (n: number) => String(n).padStart(2, '0');
  return `${t.getFullYear()}-${p(t.getMonth() + 1)}-${p(t.getDate())} ${p(
    t.getHours(),
  )}:${p(t.getMinutes())}`;
}

export function InviteAcceptScreen({
  token,
  onAccepted,
  onGoLogin,
}: InviteAcceptScreenProps): React.JSX.Element {
  const [preview, setPreview] = useState<InvitePreview | null>(null);
  const [phase, setPhase] = useState<Phase>('loading');
  const [loadError, setLoadError] = useState<ApiError | Error | null>(null);
  /** 接受失败文案（preview 成功后的第二阶段错误，保留在预览卡下方提示可重试） */
  const [acceptError, setAcceptError] = useState<string | null>(null);
  const [accepting, setAccepting] = useState(false);

  // ── 公开预览（auth:false；deps=[token]）──
  const loadPreview = useCallback(async () => {
    setPhase('loading');
    setLoadError(null);
    try {
      const p = await previewInvite(token);
      setPreview(p);
      setPhase('ready');
    } catch (e) {
      setLoadError(e as ApiError);
      setPhase('failed');
    }
  }, [token]);

  useEffect(() => {
    loadPreview();
  }, [loadPreview]);

  // ── 登录态判定：有 token 即视为已登录（me() 校验由启动门禁做过）──
  const [hasSession, setHasSession] = useState(false);
  useEffect(() => {
    let alive = true;
    getToken()
      .then(t => {
        if (alive) {
          setHasSession(Boolean(t));
        }
      })
      .catch(() => {
        if (alive) {
          setHasSession(false);
        }
      });
    return () => {
      alive = false;
    };
  }, []);

  const doAccept = useCallback(async () => {
    if (accepting) {
      return;
    }
    setAccepting(true);
    setAcceptError(null);
    try {
      await acceptInvite(token);
      setPhase('accepted');
    } catch (e) {
      const err = e as ApiError;
      setAcceptError(err.message || '接受失败，请稍后重试');
    } finally {
      setAccepting(false);
    }
  }, [accepting, token]);

  if (phase === 'loading') {
    return (
      <View style={styles.flex}>
        <SkeletonList />
      </View>
    );
  }

  if (phase === 'failed') {
    return (
      <View style={styles.flex}>
        <ErrorView error={loadError} onRetry={loadPreview} />
      </View>
    );
  }

  if (phase === 'accepted') {
    return (
      <View style={[styles.flex, styles.center]}>
        <Text style={styles.doneEmoji}>✓</Text>
        <Text style={styles.doneTitle}>已加入{preview?.org_name ?? '组织'}</Text>
        <Text style={styles.hint}>开始使用组织内的流程与数据吧</Text>
        <View style={styles.btnBox}>
          <PrimaryButton label="进入 DataSail" onPress={onAccepted} />
        </View>
      </View>
    );
  }

  // phase === 'ready'：预览卡 + 一键接受 / 去登录引导
  return (
    <ScrollView style={styles.flex} contentContainerStyle={styles.scroll}>
      <Text style={styles.emoji}>👥</Text>
      <Text style={styles.title}>邀请你加入组织</Text>
      <View style={styles.card}>
        <View style={styles.row}>
          <Text style={styles.rowLabel}>组织</Text>
          <Text style={styles.rowValue}>{preview?.org_name ?? '-'}</Text>
        </View>
        <View style={styles.row}>
          <Text style={styles.rowLabel}>邀请人</Text>
          <Text style={styles.rowValue}>{preview?.inviter || '-'}</Text>
        </View>
        <View style={styles.row}>
          <Text style={styles.rowLabel}>入组角色</Text>
          <Text style={styles.rowValue}>{roleLabelOf(preview?.role ?? '')}</Text>
        </View>
        <View style={[styles.row, styles.rowLast]}>
          <Text style={styles.rowLabel}>有效期至</Text>
          <Text style={styles.rowValue}>{fmtExpires(preview?.expires_at ?? '')}</Text>
        </View>
      </View>

      {acceptError ? <Text style={styles.acceptError}>{acceptError}</Text> : null}

      {hasSession ? (
        <View style={styles.btnBox}>
          <PrimaryButton
            label="接受邀请"
            loading={accepting}
            onPress={() => {
              doAccept();
            }}
          />
        </View>
      ) : (
        <>
          <Text style={styles.hint}>登录后即可接受邀请入组</Text>
          <View style={styles.btnBox}>
            <PrimaryButton label="去登录" secondary onPress={onGoLogin} />
          </View>
        </>
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  flex: {
    flex: 1,
    backgroundColor: colors.bg,
  },
  scroll: {
    flexGrow: 1,
    justifyContent: 'center',
    padding: spacing.xl,
  },
  center: {
    alignItems: 'center',
    justifyContent: 'center',
    padding: spacing.xl,
  },
  emoji: {
    fontSize: 44,
    textAlign: 'center',
    marginBottom: spacing.md,
  },
  doneEmoji: {
    fontSize: 52,
    color: colors.success,
    marginBottom: spacing.md,
  },
  doneTitle: {
    ...typeToken.title,
    fontSize: 18,
    fontWeight: '700',
    color: colors.text,
    textAlign: 'center',
  },
  title: {
    ...typeToken.title,
    fontSize: 20,
    fontWeight: '700',
    color: colors.text,
    textAlign: 'center',
    marginBottom: spacing.lg,
  },
  card: {
    backgroundColor: colors.card,
    borderRadius: radius.card,
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.sm,
    marginBottom: spacing.lg,
  },
  row: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    paddingVertical: spacing.sm + 2,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: colors.border,
  },
  rowLast: {
    borderBottomWidth: 0,
  },
  rowLabel: {
    fontSize: 13,
    color: colors.textSub,
  },
  rowValue: {
    fontSize: 14,
    fontWeight: '600',
    color: colors.text,
    maxWidth: '62%',
    textAlign: 'right',
  },
  hint: {
    fontSize: 12,
    color: colors.textSub,
    textAlign: 'center',
    marginTop: spacing.sm,
  },
  acceptError: {
    fontSize: 12,
    color: colors.danger,
    textAlign: 'center',
    marginBottom: spacing.sm,
  },
  btnBox: {
    marginTop: spacing.lg,
  },
});

export default InviteAcceptScreen;
