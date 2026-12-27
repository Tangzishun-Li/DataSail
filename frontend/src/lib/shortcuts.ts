// 保持全局快捷键状态轻量，打开工作台不应因此下载整个流程画布。
export const nodeSearchActive = { current: false }

const isApple = typeof navigator !== 'undefined' && /Mac|iPad|iPhone|iPod/.test(navigator.platform)
export const searchShortcut = isApple ? '⌘ K' : 'Ctrl K'
export const publishShortcut = isApple ? '⌘ ⇧ S' : 'Ctrl Shift S'
