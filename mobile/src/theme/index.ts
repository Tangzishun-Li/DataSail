/**
 * DataSail 移动端 — 设计系统 token（A3）
 *
 * 冻结值来源：docs/iterations/android-app/01-完整架构设计.md §5.1。
 * 十条交互规范见同文 §5.2；所有屏幕/组件只允许消费本文件的 token，
 * 禁止散落颜色/间距字面量（深色模式首版不做，但换肤只需改这里）。
 */

/* ---------------- 色彩 ---------------- */

export const colors = {
  /** 主操作（沿用 web 端蓝系） */
  primary: '#2563eb',
  /** 主色按压态 */
  primaryPressed: '#1d4ed8',
  success: '#16a34a',
  warning: '#d97706',
  danger: '#dc2626',
  /** 页面底 */
  bg: '#f5f7fa',
  /** 卡片底 */
  card: '#ffffff',
  text: '#111827',
  textSub: '#6b7280',
  border: '#e5e7eb',
  /** 徽标/骨架屏等中性底 */
  muted: '#f3f4f6',
  /** 危险按钮按压态 */
  dangerPressed: '#b91c1c',
} as const;

/* ---------------- 间距（4 的倍数栅格） ---------------- */

export const spacing = {
  xs: 4,
  sm: 8,
  md: 12,
  lg: 16,
  xl: 24,
} as const;

/* ---------------- 圆角 ---------------- */

export const radius = {
  card: 14,
  button: 10,
  /** 胶囊徽标 */
  badge: 999,
} as const;

/* ---------------- 字号 ---------------- */

export const type = {
  title: {fontSize: 17, fontWeight: '600' as const},
  body: {fontSize: 15, fontWeight: '400' as const},
  caption: {fontSize: 12.5, fontWeight: '400' as const},
} as const;

/* ---------------- 触控（架构 §5.1） ---------------- */

export const touch = {
  /** 最小触控目标 44×44dp */
  minTarget: 44,
  /** 列表行高下限 */
  rowMinHeight: 56,
} as const;
