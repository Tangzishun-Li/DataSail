/**
 * DataSail 移动端 — 表单选项行组件（D1，从 FormFieldRenderer 拆出）
 *
 * 单选/多选共用的可点选行（≥44dp 触控目标，架构 §5.1）。
 */

import React from 'react';
import {Pressable, StyleSheet, Text, View} from 'react-native';

import {colors, radius, spacing, touch, type as typeToken} from '../../../theme';

export interface OptionRowProps {
  label: string;
  selected: boolean;
  /** true=多选（✓ 方框）；false=单选（● 圆点） */
  multi: boolean;
  disabled: boolean;
  onToggle: () => void;
}

export function OptionRow(p: OptionRowProps): React.JSX.Element {
  return (
    <Pressable
      onPress={p.onToggle}
      disabled={p.disabled}
      accessibilityRole={p.multi ? 'checkbox' : 'radio'}
      accessibilityState={{checked: p.selected}}
      testID="form-option-row"
      style={({pressed}) => [
        styles.optionRow,
        p.selected && styles.optionRowSelected,
        pressed && !p.disabled && styles.optionRowPressed,
      ]}>
      <View style={[styles.checkDot, p.selected && styles.checkDotOn]}>
        {p.selected ? (
          <Text style={styles.checkGlyph}>{p.multi ? '✓' : '●'}</Text>
        ) : null}
      </View>
      <Text style={[styles.optionLabel, p.selected && styles.optionLabelSel]}>
        {p.label}
      </Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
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
});
