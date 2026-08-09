# UI-T3 动效体系（全局动画基座）使用说明

本目录是 UI-T3（动效体系）交付的说明与演示材料，供其他子任务照抄用法。

## 交付物

| 文件 | 说明 |
| --- | --- |
| `frontend/src/lib/motion.tsx` | 轻量动效库本体（唯一入口，零第三方依赖） |
| `frontend/src/lib/motion.demo.tsx` | 使用示例组件（**未接入路由**，仅作参考，不会被生产打包） |
| `docs/screenshots/t3-motion/motion-smoke.html` | 演示页（开发期 smoke test 用，见下方「本地预览」） |

## API 一览

- `useInView(ref, options)` — IntersectionObserver 视口进入检测
  `{ root, rootMargin, threshold, once }`，默认 `once: true`（只触发一次）。
  建议 `rootMargin: '0px 0px -32px 0px'` 让元素进入 32px 才触发。
- `<Reveal variant="slide-up" delay={80} duration={280} once rootMargin>` —
  进入视口时播放 `ds-fade-in` / `ds-slide-up` 入场；未进入时保持隐藏态（与起始帧一致，无跳变）。
- `useCountUp(target, { duration, decimals, start, delay, enabled })` —
  数字滚动（easeOutCubic），与 `useInView` 组合实现「滚动到才计数」。
- `<Skeleton w h r />` + `useSkeleton(active)` — 骨架屏 shimmer 占位。
- `<Stagger delay={60} variant="fade">` — 列表级联入场，第 n 项延迟 `n*delay` ms。
- `motionClasses` — 纯 CSS 类直用（`ds-fade-in` / `ds-slide-up` / `ds-skeleton`），挂载即播。

所有 hook/组件自动尊重 `prefers-reduced-motion`（直接渲染终态，不做动画）。

动效 CSS（`@keyframes ds-fade-in / ds-slide-up / ds-skeleton-shimmer` + `.ds-*` 类）
由 `motion.tsx` 在模块加载时注入一次（`<style id="ds-motion">`），
类名与 T1 的 `ds-*` 同族兼容；`index.css` 未定义这三个 keyframes，故内联注入。
全部动画只动 `transform/opacity`（GPU 加速），时长 120-350ms。

## 常用写法（照抄）

```tsx
import { Reveal, Skeleton, Stagger, useCountUp, useInView } from '../lib/motion'

// 1) 区块入场
<Reveal variant="slide-up" delay={80}>
  <div className="card p-4">区块内容</div>
</Reveal>

// 2) 指标卡数字滚动（进入视口才从 0 滚到目标值）
const ref = useRef<HTMLDivElement | null>(null)
const inView = useInView(ref, { once: true })
const total = useCountUp(data?.total ?? 0, { duration: 600, enabled: inView })
<div ref={ref} className="text-[26px] font-bold">{total.toLocaleString()}</div>

// 3) 列表级联入场
<Stagger delay={60} variant="fade">
  {items.map((it) => <Card key={it.id} {...it} />)}
</Stagger>

// 4) 骨架屏
{loading ? <Skeleton w="100%" h={14} r={6} /> : <div>真实内容</div>}

// 5) 纯 CSS 类直用（弹层/页签切换，不进视口就播）
import { motionClasses } from '../lib/motion'
<div className={`${motionClasses.fadeIn} card`}>入场即播</div>
```

## 本地预览（开发期 smoke test）

`motion-smoke.html` 依赖 vite dev server 的模块解析，需放在 `frontend/` 根目录才能访问：

```bash
cd frontend
cp ../docs/screenshots/t3-motion/motion-smoke.html ./motion-smoke.html
npm run dev   # 打开 http://127.0.0.1:5173/motion-smoke.html
# 预览完删除 frontend/motion-smoke.html，避免误提交
```

## 验收记录

- `cd frontend && npm run build`（tsc -b + vite build）通过；
- `npm run lint`（oxlint）0 error，motion 文件无告警；
- `package.json` 未改动（零新增依赖，不装 framer-motion）；
- 浏览器实测：数字滚动至 1280、Stagger 级联、骨架 shimmer、reduced-motion 终态渲染均正常。
