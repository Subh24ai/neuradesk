import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// In docker-compose the API is another container; on your machine it is localhost.
const api = process.env.API_URL ?? 'http://localhost:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 3000,
    proxy: {
      '/api': {
        target: api,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
      '/auth': { target: api, changeOrigin: true },
      '/tickets': { target: api, changeOrigin: true },
      '/admin': { target: api, changeOrigin: true },
      '/orgs': { target: api, changeOrigin: true },
      '/health': { target: api, changeOrigin: true },
      '/ws': { target: api.replace('http', 'ws'), ws: true, changeOrigin: true },
    },
  },
})
