import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
      '/panels': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
      '/scraped': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
      '/music': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
      '/workspace': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
})