import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const backendPort = env.VITE_BACKEND_PORT || '8000'
  const backendTarget = `http://127.0.0.1:${backendPort}`

  return {
    plugins: [react()],
    server: {
      proxy: {
        '/api': {
          target: backendTarget,
          changeOrigin: true,
        },
        '/ws': {
          target: backendTarget.replace('http://', 'ws://'),
          ws: true,
          changeOrigin: true,
        },
        '/morning-brief': {
          target: backendTarget,
          changeOrigin: true,
        },
        '/kill-shots-live': {
          target: backendTarget,
          changeOrigin: true,
        },
        '/kill-chain': {
          target: backendTarget,
          changeOrigin: true,
        },
        '/paper-trades': {
          target: backendTarget,
          changeOrigin: true,
        },
        '/dp-snapshots': {
          target: backendTarget,
          changeOrigin: true,
        },
        '/data': {
          target: backendTarget,
          changeOrigin: true,
        },
        '/health': {
          target: backendTarget,
          changeOrigin: true,
        },
      },
    },
  }
})
