// 主题偏好（localStorage）：跟随系统 / 亮 / 暗 三档，立即生效，刷新不丢。
// AFFiNE 借鉴 H5：令牌级切换（html[data-theme] 驱动 index.css 覆盖层），无闪烁。
// 应用方式：main.tsx 首帧前 applyTheme 一次（防闪烁）；App.tsx 挂载后监听系统主题
// 与跨标签页 storage 事件，任何变化都重新 apply（仅「跟随系统」档会随 OS 实时切换）。

export type ThemePref = 'system' | 'light' | 'dark'

export const THEME_OPTIONS: { value: ThemePref; label: string }[] = [
  { value: 'system', label: '跟随系统' },
  { value: 'light', label: '亮' },
  { value: 'dark', label: '暗' },
]

export const THEME_KEY = 'datasail:pref:theme'

/** 读取偏好（非法值 / 不可用回退跟随系统） */
export function getThemePref(): ThemePref {
  try {
    const raw = localStorage.getItem(THEME_KEY)
    if (raw === 'system' || raw === 'light' || raw === 'dark') return raw
  } catch {
    /* localStorage 不可用时静默 */
  }
  return 'system'
}

export function setThemePref(v: ThemePref) {
  try {
    localStorage.setItem(THEME_KEY, v)
  } catch {
    /* ignore */
  }
}

export function systemPrefersDark(): boolean {
  return typeof window !== 'undefined' && window.matchMedia('(prefers-color-scheme: dark)').matches
}

/** 解析偏好 → 实际主题（'system' 按 matchMedia 实时解析），并落到 <html data-theme> */
export function applyTheme(pref: ThemePref) {
  const resolved: 'light' | 'dark' = pref === 'system' ? (systemPrefersDark() ? 'dark' : 'light') : pref
  document.documentElement.dataset.theme = resolved
}

/** 供图表等 canvas 组件监听主题变化（CSS 变量变不了 canvas 像素，需 JS 重建） */
export const THEME_CHANGE_EVENT = 'datasail:themechange'

/** 应用偏好并广播主题变化事件（设置页切换时调用） */
export function applyThemeAndNotify(pref: ThemePref) {
  applyTheme(pref)
  window.dispatchEvent(new CustomEvent(THEME_CHANGE_EVENT, { detail: pref }))
}
