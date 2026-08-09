# T3 动效体系速查（frontend/src/lib/motion.tsx）

轻量动效库：纯 TS + CSS，零第三方依赖（不装 framer-motion），全部 transform/opacity
动画（GPU），入场时长 120–350ms，自动尊重 `prefers-reduced-motion`。

## 导出清单

| 导出 | 用途 |
|---|---|
| `useInView(ref, {once, threshold, rootMargin})` | 视口进入检测（IntersectionObserver），返回 boolean |
| `<Reveal variant delay once threshold rootMargin as>` | 入场组件，进入视口挂 `ds-fade-in`/`ds-slide-up` 类 |
| `<Stagger step delay variant>` | 列表级联入场容器（每项包一层 Reveal，i*step 依次延迟） |
| `useCountUp(target, {duration, decimals, delay, startOnInView})` | 数字滚动，返回 `{ref, value, display, done}` |
| `<Skeleton w h r>` | 骨架屏占位（shimmer），w/h/r 数字按 px、字符串原样 |
| `useReducedMotion()` / `prefersReducedMotion()` | 减弱动态检测（hook / 直读） |

## 直接可用的 CSS 类（与 T1 ds-* 同族命名）

- `ds-fade-in`：0.28s 淡入（both）
- `ds-slide-up`：0.32s 上滑 14px 淡入（both）
- `ds-skeleton`：shimmer 骨架底（配 w/h/圆角自行控制尺寸）

keyframes 由 motion.tsx 首次 import 时内联注入 `<head>`（id=`ds-motion-styles`）。
若未来 T1 将同名 keyframes 合入 index.css，删除 motion.tsx 内 `motionCss` 中对应段即可，组件无需改动。

## 照抄模板

```tsx
import { Reveal, Stagger, Skeleton, useCountUp } from '../lib/motion'

// 卡片入场
<Reveal variant="slide-up" delay={80}>…</Reveal>

// 列表级联
<Stagger step={60}>{items.map(it => <div key={it.id}>…</div>)}</Stagger>

// 指标卡数字滚动
function Metric({ label, target }: { label: string; target: number }) {
  const { ref, display } = useCountUp(target, { duration: 900 })
  return <div ref={ref}>{display}</div>
}

// 加载占位
<Skeleton w={40} h={40} r={10} />
```

## 注意

- Stagger 会给每个子项包一层 div（动画载体）；flex/grid `gap` 间距不受影响，
  但子项自带 `grid-area`/跨列定位时请改用逐个 `<Reveal delay={i * step}>`。
- 减弱动态开启时：JS 直接渲染终态 + CSS 媒体查询兜底，两层都保证不闪。
- 千分位格式化：`new Intl.NumberFormat('zh-CN').format(value)`。
- 完整可抄示例：`frontend/src/lib/motion.demo.tsx`（未接入路由，仅参考）。
