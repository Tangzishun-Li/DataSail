import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App'
import { applyTheme, getThemePref } from './lib/theme'

// 首帧渲染前应用主题偏好（跟随系统档此时按 matchMedia 解析），避免启动闪白/闪黑
applyTheme(getThemePref())

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>
)
