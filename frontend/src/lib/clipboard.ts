// 剪贴板工具：Clipboard API 优先，权限拒绝 / 不可用时降级 execCommand('copy')，
// 两者都失败返回 false（调用方给用户降级提示）。

/** 复制文本到剪贴板；成功返回 true。Tauri 桌面 WebView 或 http 非安全上下文可能没有 Clipboard API。 */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    /* Clipboard API 不可用或被拒 → 降级 */
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.focus()
    ta.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    return ok
  } catch {
    return false
  }
}
