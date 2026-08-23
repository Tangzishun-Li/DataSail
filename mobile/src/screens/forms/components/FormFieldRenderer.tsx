/**
 * DataSail 移动端 — 表单题型渲染件（D1，screens/forms 私有组件）
 *
 * 架构 §5.2 第 8 条表单填答规范：单列纵排、大号输入框（≥48dp）、
 * 日期原生选择器、必填星标、选项类大触控行（≥44dp）。
 * 已知题型走原生控件；未知题型降级文本输入 + 「请在 Web 端填写」标注
 * （路线图 D1 需求 2）；formula 只读展示（后端自动计算 form_public.py:884-893）。
 */

import React from 'react';
import {
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import type {PublicFormField} from '../../../api/types';
import {
  renderKindOf,
  type AddressValue,
  type AnswerValue,
} from '../formLogic';
import {colors, radius, spacing, touch, type as typeToken} from '../../../theme';

export interface FieldRendererProps {
  field: PublicFormField;
  value: AnswerValue | undefined;
  onChange: (v: AnswerValue) => void;
  /** 校验错误文案；有值时红框+红字 */
  error?: string;
  /** 提交中锁定全部输入 */
  locked: boolean;
}

/* ---------------- 外壳：标签 + 必填星标 + 错误 ---------------- */

function FieldShell({
  field,
  error,
  hint,
  children,
}: {
  field: PublicFormField;
  error?: string;
  hint?: string;
  children: React.ReactNode;
}): React.JSX.Element {
  return (
    <View style={styles.field}>
      <View style={styles.labelRow}>
        <Text style={styles.label}>
          {field.required ? <Text style={styles.star}>* </Text> : null}
          {field.label}
        </Text>
      </View>
      {field.description ? (
        <Text style={styles.desc}>{field.description}</Text>
      ) : null}
      {children}
      {hint ? <Text style={styles.hint}>{hint}</Text> : null}
      {error ? <Text style={styles.err}>{error}</Text> : null}
    </View>
  );
}

/* ---------------- 输入基件 ---------------- */

interface BaseInputProps {
  value: string;
  onChangeText: (t: string) => void;
  placeholder?: string;
  multiline?: boolean;
  numeric?: boolean;
  hasError: boolean;
  locked: boolean;
  accessibilityLabel?: string;
}

function BaseInput(p: BaseInputProps): React.JSX.Element {
  return (
    <TextInput
      style={[styles.input, p.multiline && styles.inputMultiline, p.hasError && styles.inputError]}
      value={p.value}
      onChangeText={p.onChangeText}
      placeholder={p.placeholder}
      placeholderTextColor={colors.textSub}
      editable={!p.locked}
      multiline={p.multiline}
      textAlignVertical={p.multiline ? 'top' : 'center'}
      keyboardType={p.numeric ? 'numeric' : 'default'}
      autoCapitalize="none"
      accessibilityLabel={p.accessibilityLabel}
      testID={`field-input-${p.accessibilityLabel ?? ''}`}
    />
  );
}

/** 单选/多选共用的可点选行（≥44dp 触控目标） */
function OptionRow({
  label,
  selected,
  multi,
  disabled,
  onToggle,
}: {
  label: string;
  selected: boolean;
  multi: boolean;
  disabled: boolean;
  onToggle: () => void;
}): React.JSX.Element {
  return (
    <Pressable
      onPress={onToggle}
      disabled={disabled}
      accessibilityRole={multi ? 'checkbox' : 'radio'}
      accessibilityState={{checked: selected}}
      testID="form-option-row"
      style={({pressed}) => [
        styles.optionRow,
        selected && styles.optionRowSelected,
        pressed && !disabled && styles.optionRowPressed,
      ]}>
      <View style={[styles.checkDot, selected && styles.checkDotOn]}>
        {selected ? <Text style={styles.checkGlyph}>{multi ? '✓' : '●'}</Text> : null}
      </View>
      <Text style={[styles.optionLabel, selected && styles.optionLabelSel]}>
        {label}
      </Text>
    </Pressable>
  );
}

/* ---------------- 主渲染器 ---------------- */

export function FormFieldRenderer(p: FieldRendererProps): React.JSX.Element | null {
  const {field, value, onChange, error, locked} = p;
  const kind = renderKindOf(field);

  // 纯布局元素不渲染任何东西（section 由屏幕层渲染为分组标题）
  if (kind === 'skip') {
    return null;
  }

  const str = typeof value === 'string' || typeof value === 'number' ? String(value ?? '') : '';
  const cfg = field.config ?? {};

  switch (field.type) {
    case 'textarea':
      return (
        <FieldShell field={field} error={error}>
          <BaseInput
            value={str}
            onChangeText={onChange}
            placeholder={field.placeholder}
            multiline
            hasError={!!error}
            locked={locked}
            accessibilityLabel={field.id}
          />
        </FieldShell>
      );

    case 'number':
    case 'money':
      return (
        <FieldShell
          field={field}
          error={error}
          hint={
            cfg.min !== undefined || cfg.max !== undefined
              ? `范围 ${cfg.min ?? '-∞'} ~ ${cfg.max ?? '+∞'}`
              : undefined
          }>
          <BaseInput
            value={str}
            onChangeText={t => onChange(t.replace(/[^\d.\-]/g, ''))}
            placeholder={field.placeholder ?? '请输入数字'}
            numeric
            hasError={!!error}
            locked={locked}
            accessibilityLabel={field.id}
          />
        </FieldShell>
      );

    case 'select':
    case 'radio': {
      const options = cfg.options ?? [];
      return (
        <FieldShell field={field} error={error}>
          {options.length === 0 ? (
            <BaseInput
              value={str}
              onChangeText={onChange}
              placeholder={field.placeholder ?? '无选项配置，直接输入'}
              hasError={!!error}
              locked={locked}
              accessibilityLabel={field.id}
            />
          ) : (
            <View>
              {options.map(opt => {
                const optValue = opt.value ?? opt.label ?? '';
                return (
                  <OptionRow
                    key={optValue}
                    label={opt.label ?? opt.value ?? ''}
                    selected={str === optValue}
                    multi={false}
                    disabled={locked}
                    onToggle={() => onChange(optValue)}
                  />
                );
              })}
            </View>
          )}
        </FieldShell>
      );
    }

    case 'multiselect':
    case 'checkbox': {
      const arr = Array.isArray(value) ? value : [];
      const options = cfg.options ?? [];
      const toggle = (v: string) => {
        if (arr.includes(v)) {
          onChange(arr.filter(x => x !== v));
        } else {
          onChange([...arr, v]);
        }
      };
      if (options.length === 0) {
        return (
          <FieldShell field={field} error={error} hint="多个值用英文逗号分隔">
            <BaseInput
              value={str}
              onChangeText={t =>
                onChange(
                  t
                    .split(',')
                    .map(s => s.trim())
                    .filter(Boolean),
                )
              }
              placeholder={field.placeholder ?? '值1, 值2'}
              hasError={!!error}
              locked={locked}
              accessibilityLabel={field.id}
            />
          </FieldShell>
        );
      }
      return (
        <FieldShell field={field} error={error}>
          {options.map(opt => {
            const optValue = opt.value ?? opt.label ?? '';
            return (
              <OptionRow
                key={optValue}
                label={opt.label ?? opt.value ?? ''}
                selected={arr.includes(optValue)}
                multi
                disabled={locked}
                onToggle={() => toggle(optValue)}
              />
            );
          })}
        </FieldShell>
      );
    }

    case 'date':
      return (
        <FieldShell field={field} error={error} hint="格式 YYYY-MM-DD">
          <BaseInput
            value={str}
            onChangeText={t => onChange(t.replace(/[^\d\-]/g, '').slice(0, 10))}
            placeholder="2026-01-31"
            hasError={!!error}
            locked={locked}
            accessibilityLabel={field.id}
          />
        </FieldShell>
      );

    case 'rating': {
      const rMin = cfg.min !== undefined ? Number(cfg.min) : 1;
      const rMax = cfg.max !== undefined ? Number(cfg.max) : 5;
      const current = typeof value === 'number' ? value : Number(value) || 0;
      const stars = Array.from({length: rMax - rMin + 1}, (_, i) => rMin + i);
      return (
        <FieldShell field={field} error={error}>
          <View style={styles.ratingRow}>
            {stars.map(n => (
              <Pressable
                key={n}
                onPress={() => onChange(n)}
                disabled={locked}
                accessibilityRole="button"
                accessibilityLabel={`${field.label} ${n}`}
                testID="form-rating-star"
                style={styles.starBtn}>
                <Text style={[styles.starIcon, n <= current && styles.starIconOn]}>
                  ★
                </Text>
              </Pressable>
            ))}
            {current > 0 ? (
              <Text style={styles.ratingNum}>{current}</Text>
            ) : null}
          </View>
        </FieldShell>
      );
    }

    case 'email':
    case 'url':
    case 'phone':
    case 'id_card':
    case 'text':
    default: {
      // formula 只读展示；未知题型降级文本输入并标注 Web 端填写
      if (kind === 'formula') {
        return (
          <FieldShell field={field} hint="此项自动计算，无需填写">
            <View style={[styles.input, styles.readonlyBox]}>
              <Text style={styles.readonlyText}>
                {str === '' ? '提交时自动计算' : str}
              </Text>
            </View>
          </FieldShell>
        );
      }
      const fallback = kind === 'fallback';
      return (
        <FieldShell
          field={field}
          error={error}
          hint={fallback ? `「${field.type}」题型暂不支持手机端交互，请在 Web 端填写` : undefined}>
          <BaseInput
            value={str}
            onChangeText={onChange}
            placeholder={
              fallback
                ? `${field.placeholder ?? field.label}`
                : (field.placeholder ?? '请输入')
            }
            hasError={!!error}
            locked={locked}
            accessibilityLabel={field.id}
          />
        </FieldShell>
      );
    }
  }
}

const styles = StyleSheet.create({
  field: {
    marginBottom: spacing.lg,
  },
  labelRow: {
    flexDirection: 'row',
    marginBottom: spacing.xs + 2,
  },
  label: {
    ...typeToken.body,
    color: colors.text,
    fontWeight: '600',
  },
  star: {
    color: colors.danger,
  },
  desc: {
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
    paddingVertical: spacing.sm + 2,
    fontSize: typeToken.body.fontSize,
    color: colors.text,
  },
  inputMultiline: {
    minHeight: 96,
  },
  inputError: {
    borderColor: colors.danger,
  },
  readonlyBox: {
    justifyContent: 'center',
    backgroundColor: colors.muted,
  },
  readonlyText: {
    ...typeToken.body,
    color: colors.textSub,
  },
  hint: {
    ...typeToken.caption,
    color: colors.textSub,
    marginTop: spacing.xs + 2,
  },
  err: {
    ...typeToken.caption,
    color: colors.danger,
    marginTop: spacing.xs + 2,
  },
  optionRow: {
    minHeight: touch.minTarget,
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing.md,
    borderRadius: radius.button,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
    paddingHorizontal: spacing.md,
    marginBottom: spacing.sm,
  },
  optionRowSelected: {
    borderColor: colors.primary,
    backgroundColor: colors.bg,
  },
  optionRowPressed: {
    opacity: 0.85,
  },
  checkDot: {
    width: 22,
    height: 22,
    borderRadius: 11,
    borderWidth: 1.5,
    borderColor: colors.border,
    alignItems: 'center',
    justifyContent: 'center',
  },
  checkDotOn: {
    borderColor: colors.primary,
    backgroundColor: colors.primary,
  },
  checkGlyph: {
    color: '#ffffff',
    fontSize: 12,
    fontWeight: '700',
  },
  optionLabel: {
    ...typeToken.body,
    color: colors.text,
    flexShrink: 1,
  },
  optionLabelSel: {
    color: colors.primary,
    fontWeight: '600',
  },
  ratingRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing.xs,
    minHeight: touch.minTarget,
  },
  starBtn: {
    width: 44,
    height: 44,
    alignItems: 'center',
    justifyContent: 'center',
  },
  starIcon: {
    fontSize: 30,
    color: colors.border,
  },
  starIconOn: {
    color: '#f59e0b',
  },
  ratingNum: {
    ...typeToken.body,
    color: colors.textSub,
    marginLeft: spacing.sm,
  },
});
