/**
 * DataSail 移动端 — 登录屏（A3，架构 §3 AuthStack / §5.2 第 8 条表单规范）
 *
 * 两步流：
 *   第一步：服务器地址（默认读 storage，占位 http://192.168.x.x:8000）+ 用户名/密码
 *           → POST /api/auth/login；返回 need_2fa 时切第二步（auth.py:223-228）
 *   第二步：6-8 位验证码 → POST /api/auth/2fa/verify 换发正式 token（auth.py:243）
 * 成功：token + baseUrl 落库 → onAuthenticated 回调（RootNavigator 切 MainTabs）。
 * 强制 2FA 策略拦截（403 code=2fa_required，auth.py:231-249）：引导去 Web 端绑定。
 * 错误文案区分网络/凭据/锁定/服务端（loginLogic.reduceLoginOutcome）。
 */

import React, {useCallback, useEffect, useState} from 'react';
import {
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import {login, persistLoginSession, verify2fa} from '../../api/auth';
import {ApiError, configureClient} from '../../api/client';
import {getBaseUrl} from '../../storage/secureStore';
import {ErrorView} from '../../components/ErrorView';
import {PrimaryButton} from '../../components/PrimaryButton';
import {
  reduceLoginOutcome,
  validate2faCode,
  validateLoginForm,
} from './loginLogic';
import type {LoginFormErrors, LoginFormValues} from './loginLogic';
import {colors, radius, spacing, type as typeToken} from '../../theme';

export interface LoginScreenProps {
  /** 登录成功（token 已落库）后由 RootNavigator 注入：切换到 MainTabs */
  onAuthenticated: () => void;
}

type Step = 'credentials' | 'twofa';

export function LoginScreen({
  onAuthenticated,
}: LoginScreenProps): React.JSX.Element {
  const [step, setStep] = useState<Step>('credentials');
  const [values, setValues] = useState<LoginFormValues>({
    serverUrl: '',
    username: '',
    password: '',
  });
  const [errors, setErrors] = useState<LoginFormErrors>({});
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // 2FA 步骤态
  const [tempToken, setTempToken] = useState('');
  const [code, setCode] = useState('');
  const [codeError, setCodeError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    getBaseUrl().then(url => {
      if (alive) {
        // 默认值可改：预填持久地址，用户可当场改成局域网新地址
        setValues(v => ({...v, serverUrl: url}));
      }
    });
    return () => {
      alive = false;
    };
  }, []);

  const patch = (k: keyof LoginFormValues, v: string) => {
    setValues(prev => ({...prev, [k]: v}));
    setErrors(prev => ({...prev, [k]: undefined}));
    setErrorMsg(null);
  };

  /** 统一成功落库：token + 用户本次填写的地址一并持久化 */
  const finishLogin = useCallback(
    async (token: string) => {
      await persistLoginSession(token, values.serverUrl.trim());
      onAuthenticated();
    },
    [onAuthenticated, values.serverUrl],
  );

  const submitCredentials = useCallback(async () => {
    const errs = validateLoginForm(values);
    setErrors(errs);
    if (Object.keys(errs).length > 0) {
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    try {
      // 关键：登录请求发往「本次表单填的地址」而非 storage 旧值
      configureClient({baseUrl: values.serverUrl.trim()});
      const outcome = reduceLoginOutcome(
        await login(values.username.trim(), values.password),
        null,
      );
      switch (outcome.kind) {
        case 'success':
          await finishLogin(outcome.token);
          break;
        case 'needs2fa':
          setTempToken(outcome.tempToken);
          setStep('twofa');
          break;
        case 'needs2faSetup':
          setErrorMsg('该账号需先在 Web 端完成两步验证绑定后再登录手机端');
          break;
        case 'error':
          setErrorMsg(outcome.message);
          break;
      }
    } catch (e) {
      const apiErr = e instanceof ApiError ? e : null;
      const fallback = new ApiError('登录失败，请稍后重试', 'client');
      const step = reduceLoginOutcome(null, apiErr ?? fallback);
      // err 分支只会产出 error / needs2faSetup；needs2faSetup 已在上方主流程处理，
      // 这里兜底统一给文案
      setErrorMsg(step.kind === 'error' ? step.message : fallback.message);
    } finally {
      setSubmitting(false);
    }
  }, [finishLogin, values]);

  const submit2fa = useCallback(async () => {
    const err = validate2faCode(code);
    setCodeError(err);
    if (err) {
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    try {
      const tokenRes = await verify2fa(tempToken, code.trim());
      await finishLogin(tokenRes.access_token);
    } catch (e) {
      const apiErr = e instanceof ApiError ? e : null;
      if (apiErr?.status === 401) {
        // 临时票据过期：回第一步重新登录
        setStep('credentials');
        setTempToken('');
        setCode('');
        setErrorMsg(apiErr.message);
      } else {
        setCodeError(apiErr ? apiErr.message : '验证失败，请检查网络后重试');
      }
    } finally {
      setSubmitting(false);
    }
  }, [code, finishLogin, tempToken]);

  return (
    <KeyboardAvoidingView
      style={styles.container}
      behavior={Platform.OS === 'android' ? undefined : 'padding'}>
      <ScrollView
        contentContainerStyle={styles.scroll}
        keyboardShouldPersistTaps="handled">
        <Text style={styles.brand}>DataSail</Text>
        <Text style={styles.tagline}>
          {step === 'credentials'
            ? '登录移动工作台'
            : `两步验证 · ${values.username.trim() || ''}`}
        </Text>

        {step === 'credentials' ? (
          <>
            <Field
              label="服务器地址"
              value={values.serverUrl}
              onChangeText={t => patch('serverUrl', t)}
              placeholder="http://192.168.x.x:8000"
              autoCapitalize="none"
              editable={!submitting}
              error={errors.serverUrl}
            />
            <Field
              label="用户名"
              value={values.username}
              onChangeText={t => patch('username', t)}
              placeholder="用户名"
              autoCapitalize="none"
              editable={!submitting}
              error={errors.username}
            />
            <Field
              label="密码"
              value={values.password}
              onChangeText={t => patch('password', t)}
              placeholder="密码"
              secureTextEntry
              editable={!submitting}
              error={errors.password}
            />
            {errorMsg ? <ErrorView error={errorMsg} /> : null}
            <PrimaryButton
              label="登 录"
              onPress={submitCredentials}
              loading={submitting}
            />
          </>
        ) : (
          <>
            <Field
              label="验证码"
              value={code}
              onChangeText={t => {
                setCode(t);
                setCodeError(null);
              }}
              placeholder="6-8 位动态码 / 备份码"
              autoCapitalize="characters"
              editable={!submitting}
              error={codeError ?? undefined}
            />
            {errorMsg ? <ErrorView error={errorMsg} /> : null}
            <PrimaryButton
              label="验 证"
              onPress={submit2fa}
              loading={submitting}
            />
            <View style={styles.backRow}>
              <PrimaryButton
                label="返回重新登录"
                secondary
                disabled={submitting}
                onPress={() => {
                  setStep('credentials');
                  setTempToken('');
                  setCode('');
                  setCodeError(null);
                  setErrorMsg(null);
                }}
              />
            </View>
          </>
        )}
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

/* ---------------- 单个输入字段 ---------------- */

interface FieldProps {
  label: string;
  value: string;
  onChangeText: (t: string) => void;
  placeholder?: string;
  secureTextEntry?: boolean;
  autoCapitalize?: 'none' | 'sentences' | 'words' | 'characters';
  editable?: boolean;
  error?: string;
}

function Field(p: FieldProps): React.JSX.Element {
  return (
    <View style={styles.field}>
      <Text style={styles.fieldLabel}>{p.label}</Text>
      <TextInput
        style={[styles.input, p.error ? styles.inputError : null]}
        value={p.value}
        onChangeText={p.onChangeText}
        placeholder={p.placeholder}
        placeholderTextColor={colors.textSub}
        secureTextEntry={p.secureTextEntry}
        autoCapitalize={p.autoCapitalize}
        editable={p.editable}
        accessibilityLabel={p.label}
      />
      {p.error ? <Text style={styles.fieldError}>{p.error}</Text> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: colors.bg,
  },
  scroll: {
    flexGrow: 1,
    justifyContent: 'center',
    padding: spacing.xl,
  },
  brand: {
    fontSize: 34,
    fontWeight: '700',
    color: colors.primary,
    letterSpacing: 1,
    textAlign: 'center',
  },
  tagline: {
    ...typeToken.body,
    color: colors.textSub,
    textAlign: 'center',
    marginTop: spacing.sm,
    marginBottom: spacing.xl,
  },
  field: {
    marginBottom: spacing.lg,
  },
  fieldLabel: {
    ...typeToken.caption,
    color: colors.textSub,
    marginBottom: spacing.xs + 2,
  },
  input: {
    minHeight: 48,
    borderRadius: radius.button,
    backgroundColor: colors.card,
    borderWidth: 1,
    borderColor: colors.border,
    paddingHorizontal: spacing.md,
    fontSize: typeToken.body.fontSize,
    color: colors.text,
  },
  inputError: {
    borderColor: colors.danger,
  },
  fieldError: {
    ...typeToken.caption,
    color: colors.danger,
    marginTop: spacing.xs + 2,
  },
  backRow: {
    marginTop: spacing.md,
  },
});
