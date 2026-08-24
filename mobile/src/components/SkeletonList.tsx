/**
 * DataSail 移动端 — 通用组件六件套（A3）
 *
 * SkeletonList：骨架屏占位（架构 §5.2 第 5 条「骨架屏优先，禁 spinner 满屏转」）。
 * 3 行圆角条 + 呼吸动画；rows 可调。
 */

import React, {useEffect, useRef} from 'react';
import {Animated, Easing, StyleSheet, View} from 'react-native';

import {colors, radius, spacing} from '../theme';

export interface SkeletonListProps {
  /** 占位行数，默认 3 */
  rows?: number;
}

export function SkeletonList({rows = 3}: SkeletonListProps): React.JSX.Element {
  const opacity = useRef(new Animated.Value(0.45)).current;

  useEffect(() => {
    const loop = Animated.loop(
      Animated.sequence([
        Animated.timing(opacity, {
          toValue: 1,
          duration: 700,
          easing: Easing.inOut(Easing.ease),
          useNativeDriver: true,
        }),
        Animated.timing(opacity, {
          toValue: 0.45,
          duration: 700,
          easing: Easing.inOut(Easing.ease),
          useNativeDriver: true,
        }),
      ]),
    );
    loop.start();
    return () => loop.stop();
  }, [opacity]);

  return (
    <View testID="skeleton-list">
      {Array.from({length: rows}, (_, i) => (
        <Animated.View key={i} style={[styles.cardWrap, {opacity}]}>
          <View style={styles.line} />
          <View style={[styles.line, styles.short]} />
        </Animated.View>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  cardWrap: {
    backgroundColor: colors.card,
    borderRadius: radius.card,
    padding: spacing.lg,
    marginBottom: spacing.md,
  },
  line: {
    height: 14,
    borderRadius: radius.button / 2,
    backgroundColor: colors.muted,
    marginBottom: spacing.sm,
  },
  short: {
    width: '55%',
    marginBottom: 0,
  },
});
