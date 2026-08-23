/**
 * DataSail 移动端 — 公开表单填答屏（D1，架构 §5.2 第 8 条）
 *
 * 数据流：params.token → getPublicForm（auth:false）→ 渲染 schema；
 * 提交：本地校验拦截（滚动到首个错误）→ submitResponse（幂等键）。
 *
 * 关键行为：
 *   - 提交失败（网络/服务端/校验）不清空已填内容——answers 状态独立于
 *     请求生命周期，失败只置 errorMsg，重试复用同一幂等键防重复提交；
 *   - 成功后由父层导航切 FormSuccess(params token)，「再填一份」= 重进
 *     FormFill 并重置答案（RootNavigator onSubmitted 回调）。
 */

import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import type {ComponentRef} from 'react';
import {
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';

import {getPublicForm, submitResponse} from '../../api/forms';
import type {ApiError} from '../../api/client';
import type {PublicFormDefinition} from '../../api/types';
import {ErrorView} from '../../components/ErrorView';
import {PrimaryButton} from '../../components/PrimaryButton';
import {SkeletonList} from '../../components/SkeletonList';
import {colors, radius, spacing, type as typeToken} from '../../theme';
import {
  buildSubmissionAnswers,
  initAnswers,
  makeNonce,
  visibleRenderableFields,
  renderKindOf,
  type AnswerMap,
  type ErrorMap,
} from './formLogic';
import {validateAll} from './formValidate';
import {FormFieldRenderer} from './components/FormFieldRenderer';

export interface FormFillScreenProps {
  /** 分享 token（路由参数，routeNames.ts ROUTE_FORM_FILL） */
  token: string;
  /** 提交成功后回调（父层导航到 FormSuccess） */
  onSubmitted: () => void;
}

export function FormFillScreen({
  token,
  onSubmitted,
}: FormFillScreenProps): React.JSX.Element {
  // ── 表单定义拉取（useApiQuery 的 refetch 用于重试；deps=[token]）──
  const [def, setDef] = useState<PublicFormDefinition | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ApiError | Error | null>(null);

  // ── 填答状态（独立于请求生命周期：失败保留已填内容）──
  const [answers, setAnswers] = useState<AnswerMap>({});
  const [errors, setErrors] = useState<ErrorMap>({});
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // 幂等键：一次「意图提交」内复用；成功后重新生成
  const nonceRef = useRef<string>(makeNonce());

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const d = await getPublicForm(token);
      setDef(d);
      setAnswers(initAnswers(d.fields ?? []));
      setErrors({});
    } catch (e) {
      setLoadError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    let alive = true;
    void (async () => {
      if (!alive) {
        return;
      }
      await load();
    })();
    return () => {
      alive = false;
    };
  }, [load]);

  // 可见字段序列随条件作答实时变化
  const visibleFields = useMemo(
    () => (def ? visibleRenderableFields(def, answers) : []),
    [def, answers],
  );

  const patchAnswer = useCallback((fieldId: string, v: unknown) => {
    setAnswers(prev => ({...prev, [fieldId]: v as never}));
    // 作答即清该字段的错误提示
    setErrors(prev => {
      if (!prev[fieldId]) {
        return prev;
      }
      const next = {...prev};
      delete next[fieldId];
      return next;
    });
    setErrorMsg(null);
  }, []);

  const scrollRef = useRef<ComponentRef<typeof ScrollView> | null>(null);
  /** 记录每个字段 y 坐标（onLayout），供错误定位滚动 */
  const fieldYRef = useRef<Record<string, number>>({});

  /** 滚动到首个错误字段（本地校验拦截，架构 §5.2 第 8 条） */
  const scrollToFirstError = useCallback((errs: ErrorMap) => {
    const firstId = Object.keys(errs)[0];
    if (!firstId) {
      return;
    }
    const y = fieldYRef.current[firstId];
    if (y === undefined) {
      return;
    }
    // RN 无 DOM scrollIntoView：按 onLayout 记录的 y 滚到错误项上方一点
    requestAnimationFrame(() => {
      scrollRef.current?.scrollTo({
        y: Math.max(y - 96, 0),
        animated: true,
      });
    });
  }, []);

  const handleSubmit = useCallback(async () => {
    if (!def || submitting) {
      return;
    }
    // 1) 本地校验全量可见字段
    const errs = validateAll(def.fields ?? [], answers);
    setErrors(errs);
    if (Object.keys(errs).length > 0) {
      scrollToFirstError(errs);
      return;
    }
    // 2) 组装载荷（只送可见非空字段）
    const payload = buildSubmissionAnswers(def.fields ?? [], answers);
    setSubmitting(true);
    setErrorMsg(null);
    try {
      await submitResponse(
        token,
        {answers: payload},
        nonceRef.current,
      );
      // 成功：换新幂等键（下一次填写是新的意图），通知父层切成功页
      nonceRef.current = makeNonce();
      onSubmitted();
    } catch (e) {
      // 失败：保留 answers 不清空（回归测试点）；同意图重试沿用同一 nonce
      setErrorMsg(
        e instanceof Error
          ? e.message
          : '提交失败，请检查网络后重试',
      );
    } finally {
      setSubmitting(false);
    }
  }, [answers, def, onSubmitted, scrollToFirstError, submitting, token]);

  /* ---------------- 渲染 ---------------- */

  if (loading) {
    return (
      <View style={styles.container}>
        <SkeletonList rows={4} />
      </View>
    );
  }

  if (loadError) {
    return (
      <View style={styles.container}>
        <ErrorView error={loadError} onRetry={load} />
      </View>
    );
  }

  if (!def) {
    return (
      <View style={styles.container}>
        <ErrorView error="表单加载失败" onRetry={load} />
      </View>
    );
  }

  const submitLabel =
    (def.layout?.submit_text as string | undefined) ?? '提 交';

  let sectionIndex = 0;

  return (
    <KeyboardAvoidingView
      style={styles.container}
      behavior={Platform.OS === 'android' ? undefined : 'padding'}>
      <ScrollView
        ref={scrollRef}
        contentContainerStyle={styles.scroll}
        keyboardShouldPersistTaps="handled">
        {/* 表单头卡片 */}
        <View style={styles.headCard}>
          <Text style={styles.title}>{def.title}</Text>
          {def.description ? (
            <Text style={styles.description}>{def.description}</Text>
          ) : null}
        </View>

        {/* 字段序列（含 section 分组标题） */}
        {visibleFields.map(field => {
          const kind = renderKindOf(field);
          if (kind === 'section') {
            sectionIndex += 1;
            return (
              <Text key={`sec-${field.id}`} style={styles.sectionTitle}>
                {`第 ${sectionIndex} 部分 · ${field.label}`}
              </Text>
            );
          }
          if (kind === 'skip') {
            return null;
          }
          return (
            <View
              key={field.id}
              onLayout={e => {
                fieldYRef.current[field.id] = e.nativeEvent.layout.y;
              }}>
              <FormFieldRenderer
                field={field}
                value={answers[field.id]}
                onChange={v => patchAnswer(field.id, v)}
                error={errors[field.id]}
                locked={submitting}
              />
            </View>
          );
        })}

        {/* 提交区 */}
        {errorMsg ? <ErrorView error={errorMsg} /> : null}
        <PrimaryButton
          label={submitting ? '提交中…' : submitLabel}
          onPress={handleSubmit}
          loading={submitting}
        />
        <View style={{height: spacing.xl}} />
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: colors.bg,
  },
  scroll: {
    padding: spacing.lg,
  },
  headCard: {
    backgroundColor: colors.card,
    borderRadius: radius.card,
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.lg,
    marginBottom: spacing.xl,
  },
  title: {
    fontSize: 20,
    fontWeight: '700',
    color: colors.text,
  },
  description: {
    ...typeToken.body,
    color: colors.textSub,
    marginTop: spacing.sm,
  },
  sectionTitle: {
    ...typeToken.caption,
    color: colors.primary,
    fontWeight: '600',
    marginTop: spacing.md,
    marginBottom: spacing.sm,
    textTransform: 'uppercase',
  },
});
