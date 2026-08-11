// N2 冒烟专用 vite 配置：独立 dep 缓存目录（/tmp），避免与其它 worktree 的
// dev server 共用主仓 node_modules/.vite 时互相踩（optimizer 卡死）。
// 用法（dev）: npx vite --config vite.n2.config.ts --host 127.0.0.1 --port 5186 --strictPort
// 用法（preview，机器过载时的替代）: npx vite preview --config vite.n2.config.ts --host 127.0.0.1 --port 5186 --strictPort
import base from './vite.config.ts'

export default {
  ...base,
  cacheDir: '/tmp/vite-cache-n2',
  preview: {
    proxy: {
      '/api': { target: process.env.VITE_PROXY_TARGET || 'http://localhost:8000', changeOrigin: true },
      '/share': { target: process.env.VITE_PROXY_TARGET || 'http://localhost:8000', changeOrigin: true },
    },
  },
}
