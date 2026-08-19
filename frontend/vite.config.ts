import { readFileSync } from 'node:fs'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// 前端构建版本常量：编译期从 package.json 读取，注入 __APP_VERSION__（关于弹窗展示用）
const pkg = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf-8'))

export default defineConfig({
  // N4 冒烟：多 worktree 并行跑 vite dev 时共享主仓 node_modules/.vite 缓存会互相
  // 踩踏（re-optimize 循环 + 启动 50s+），本 worktree 用独立缓存目录规避。
  // 仅 dev 模式生效，不影响 build/CI。
  cacheDir: '.vite-cache',
  define: {
    __APP_VERSION__: JSON.stringify(pkg.version),
  },
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: process.env.VITE_PROXY_TARGET || 'http://localhost:8000',
        changeOrigin: true,
      },
      // C2 只读分享：公开路由也走后端（生产 nginx 同样反代 /share/）
      '/share': {
        target: process.env.VITE_PROXY_TARGET || 'http://localhost:8000',
        changeOrigin: true,
      },
      // P1-3 表单填写：公开路由走后端（生产 nginx 同样反代 /form/）
      '/form': {
        target: process.env.VITE_PROXY_TARGET || 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
