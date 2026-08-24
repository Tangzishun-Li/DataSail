/**
 * DataSail 移动端 — 表单星级评分组件（D1，从 FormFieldRenderer 拆出）
 *
 * rating 题型：★ 行（每档 44dp 触控目标），config.min/max 控制档位
 * （后端默认 1-5，form_public.py:285-288）。
 */

import React from 'react';
import {Pressable, StyleSheet, Text, View} from 'react-native';

import {colors, spacing, touch, type as typeToken} from '../../../theme';

export interface RatingStarsProps {
  /** 当前值（0=未选） */
  value: number;
  min?: number;
  max?: number;
  disabled: boolean;
  /** 字段 label（无障碍朗读用） */
  label: string;
  onChange: (n: number) => void;
}

export function RatingStars(p: RatingStarsProps): React.JSX.Element {
  const rMin = p.min !== undefined ? Number(p.min) : 1;
  const rMax = p.max !== undefined ? Number(p.max) : 5;
  const stars = Array.from({length: rMax - rMin + 1}, (_, i) => rMin + i);
  return (
    <View style={styles.ratingRow}>
      {stars.map(n => (
        <Pressable
          key={n}
          onPress={() => p.onChange(n)}
          disabled={p.disabled}
          accessibilityRole="button"
          accessibilityLabel={`${p.label} ${n}`}
          testID="form-rating-star"
          style={styles.starBtn}>
          <Text style={[styles.starIcon, n <= p.value && styles.starIconOn]}>
            ★
          </Text>
        </Pressable>
      ))}
      {p.value > 0 ? <Text style={styles.ratingNum}>{p.value}</Text> : null}
    </View>
  );
}

const styles = StyleSheet.create({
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
    fontSize: typeToken.body.fontSize,
    color: colors.textSub,
    marginLeft: spacing.sm,
  },
});
