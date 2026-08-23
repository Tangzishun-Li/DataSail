/**
 * DataSail 移动端 — 表单提交成功页（D1，路线图 D1 需求 3）
 *
 * 成功态插画区 + 「再填一份」（reset 回 FormFill 同 token，高频采集场景）
 * +「完成」。本屏只做展示：reset 语义由父层（RootNavigator）实现——
 * 卸载 FormFill 并以新 key 重挂载，答案从 schema 初值重新开始。
 */

import React from 'react';
import {StyleSheet, Text, View} from 'react-native';

import {PrimaryButton} from '../../components/PrimaryButton';
import {colors, radius, spacing, type as typeToken} from '../../theme';

export interface FormSuccessScreenProps {
  /** 分享 token（routeNames.ts ROUTE_FORM_SUCCESS 参数，透传给再填一份） */
  token: string;
  /** 后端返回的回复 ID（展示用；可缺省） */
  responseId?: number;
  /** 再填一份：父层重挂 FormFill 并重置状态 */
  onFillAgain: () => void;
  /** 完成：父层收尾（公开流通常退栈/回初始页） */
  onDone: () => void;
}

export function FormSuccessScreen({
  token: _token,
  responseId,
  onFillAgain,
  onDone,
}: FormSuccessScreenProps): React.JSX.Element {
  return (
    <View style={styles.container}>
      <View style={styles.card}>
        <Text style={styles.emoji}>✅</Text>
        <Text style={styles.title}>提交成功</Text>
        <Text style={styles.hint}>您的回答已收到，感谢填写</Text>
        {typeof responseId === 'number' ? (
          <Text style={styles.responseId}>回执编号 #{responseId}</Text>
        ) : null}
      </View>

      <View style={styles.actions}>
        <PrimaryButton label="再填一份" onPress={onFillAgain} />
        <View style={styles.gap} />
        <PrimaryButton label="完成" secondary onPress={onDone} />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: colors.bg,
    justifyContent: 'center',
    padding: spacing.xl,
  },
  card: {
    backgroundColor: colors.card,
    borderRadius: radius.card,
    alignItems: 'center',
    paddingHorizontal: spacing.xl,
    paddingVertical: spacing.xl * 2,
    marginBottom: spacing.xl,
  },
  emoji: {
    fontSize: 56,
    marginBottom: spacing.lg,
  },
  title: {
    fontSize: 22,
    fontWeight: '700',
    color: colors.text,
  },
  hint: {
    ...typeToken.body,
    color: colors.textSub,
    marginTop: spacing.sm,
    textAlign: 'center',
  },
  responseId: {
    ...typeToken.caption,
    color: colors.textSub,
    marginTop: spacing.md,
  },
  actions: {
    gap: 0,
  },
  gap: {
    height: spacing.md,
  },
});
