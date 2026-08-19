import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// 开发模式：vite dev (5173) 代理到本地 brainnet serve (8765)
// 生产模式：vite build → dist/ 由 FastAPI 直接托管（同源，无需代理）
const backend = 'http://127.0.0.1:8765'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/map': backend,
      '/ask': backend,
      '/ingest': backend,
      '/status': backend,
      '/dream': backend,
    },
  },
})
