// 移动端地基 hooks：媒体查询订阅 / 手机视口判定 / iOS 设备检测
// 契约字段级冻结：docs/iterations/mobile-ux/01-轨道文本.md §四（M0 提供、各页消费）
// 零依赖红线：手写实现，不引入任何第三方库
import { useEffect, useState } from 'react'

/**
 * 订阅一条 CSS 媒体查询，返回当前是否匹配（随视口变化实时更新）。
 * 用法：const isTablet = useMediaQuery('(min-width: 768px)')
 */
export function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState<boolean>(() =>
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia(query).matches
      : false,
  )

  useEffect(() => {
    const mql = window.matchMedia(query)
    // query 变化时先同步一次，避免拿到上一条查询的陈旧值
    setMatches(mql.matches)
    const onChange = (e: MediaQueryListEvent) => setMatches(e.matches)
    mql.addEventListener('change', onChange)
    return () => mql.removeEventListener('change', onChange)
  }, [query])

  return matches
}

/** 手机视口判定：<768px（架构 §P1 断点体系；平板 ≥768 与桌面 ≥1024 均为 false） */
export function useIsMobile(): boolean {
  return useMediaQuery('(max-width: 767px)')
}

/**
 * iOS 设备检测（下载链路兼容层的前置判断）：
 * - 常规 UA：iPhone / iPad / iPod
 * - iPadOS「请求桌面网站」态：UA 伪装成 Mac，但带多点触控（platform=MacIntel + maxTouchPoints>1）
 */
export function isIOSDevice(): boolean {
  if (typeof navigator === 'undefined') return false
  const ua = navigator.userAgent
  const iosUA = /iPad|iPhone|iPod/.test(ua)
  const ipadDesktopUA =
    navigator.platform === 'MacIntel' && (navigator.maxTouchPoints ?? 0) > 1
  return iosUA || ipadDesktopUA
}
