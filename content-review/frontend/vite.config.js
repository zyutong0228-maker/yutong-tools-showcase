import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from 'tailwindcss'
import autoprefixer from 'autoprefixer'
import { backendPathBoundaryPlugin } from './src/routing/spaFallback.js'

const lanMode = ['1', 'true', 'yes', 'on'].includes((process.env.APP_LAN_MODE || '').toLowerCase())
const configuredHost = process.env.APP_HOST || (lanMode ? '0.0.0.0' : '127.0.0.1')

if (!lanMode && !['127.0.0.1', 'localhost', '::1'].includes(configuredHost)) {
  throw new Error('本机模式只允许绑定 127.0.0.1；如需共享，请显式开启 APP_LAN_MODE')
}
if (lanMode && (process.env.AUTH_ENABLED || '').toLowerCase() !== 'true') {
  throw new Error('局域网模式必须开启认证，请设置 AUTH_ENABLED=true')
}

export default defineConfig({
  plugins: [backendPathBoundaryPlugin(), react()],
  css: {
    postcss: {
      plugins: [tailwindcss(), autoprefixer()],
    },
  },
  build: {
    cssMinify: false,
  },
  preview: { host: configuredHost, proxy: { '/api': { target: `http://127.0.0.1:${process.env.FUPAN_BACKEND_PORT || 8000}`, changeOrigin: false } } },
  server: {
    port: 5173,
    host: configuredHost,
    proxy: { '/api': { target: `http://127.0.0.1:${process.env.FUPAN_BACKEND_PORT || 8000}`, changeOrigin: false } },
  }
})
