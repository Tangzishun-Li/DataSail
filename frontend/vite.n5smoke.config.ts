import { readFileSync } from 'node:fs'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// N5 冒烟专用：隔离依赖缓存目录，避免与并行 worktree 的 dev server 争抢共享 node_modules/.vite
const pkg = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf-8'))

export default defineConfig({
  cacheDir: '/tmp/n5_vite_cache',
  define: {
    __APP_VERSION__: JSON.stringify(pkg.version),
  },
  plugins: [react(), tailwindcss()],
  server: {
    port: 5190,
    strictPort: true,
    proxy: {
      '/api': {
        target: process.env.VITE_PROXY_TARGET || 'http://127.0.0.1:8016',
        changeOrigin: true,
      },
      '/share': {
        target: process.env.VITE_PROXY_TARGET || 'http://127.0.0.1:8016',
        changeOrigin: true,
      },
    },
  },
})
