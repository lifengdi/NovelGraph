import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

// 并行开发时每人用自己的端口：NG_API=8010 NG_GW=8011 NG_PORT=5180 pnpm dev
const app = `http://127.0.0.1:${process.env.NG_API || 8000}`
const gateway = `http://127.0.0.1:${process.env.NG_GW || 8001}`

export default defineConfig({
  plugins: [vue()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server: {
    port: Number(process.env.NG_PORT || 5173),
    // 先匹配的规则优先：问答 SSE 与 /worker 走网关，其余 /api 走 App
    proxy: {
      '^/api/v1/worlds/[^/]+/ai/(ask|search-body)': { target: gateway, changeOrigin: false },
      '/worker': { target: gateway, ws: true },
      '/api': { target: app },
    },
  },
  build: { target: 'es2022', chunkSizeWarningLimit: 2500 },
  test: { environment: 'node', include: ['src/**/*.test.ts'], testTimeout: 60000 },
})
