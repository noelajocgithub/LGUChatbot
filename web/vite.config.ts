import { resolve } from 'node:path'
import { type Plugin } from 'vite'
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

/**
 * Serve `admin.html` for /admin URLs in dev, matching how a production static
 * server must be configured. Without it `/admin/login` 404s in dev only, which
 * is a confusing difference from the real deployment.
 */
function adminEntryFallback(): Plugin {
  return {
    name: 'admin-entry-fallback',
    configureServer(server) {
      server.middlewares.use((req, _res, next) => {
        if (req.url && /^\/admin(\/|$|\?)/.test(req.url)) req.url = '/admin.html'
        next()
      })
    },
  }
}

export default defineConfig({
  plugins: [react(), adminEntryFallback()],
  server: {
    port: 5173,
    proxy: { '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true } },
  },
  build: {
    rollupOptions: {
      // Two independent entry points. The user bundle must not reference the
      // admin one at all — not as a lazy chunk, and not as a modulepreload
      // hint in index.html (§1, §2.7).
      input: {
        main: resolve(__dirname, 'index.html'),
        admin: resolve(__dirname, 'admin.html'),
      },
    },
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: ['./src/test-setup.ts'],
    css: false,
  },
})
