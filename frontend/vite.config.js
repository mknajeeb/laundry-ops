import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { loadEnv } from 'vite'
import { configDefaults, defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import { applyWashproValidationHtml } from './src/washproSiteHtml.js'

function washproValidationHtml() {
  return {
    name: 'washpro-validation-html',
    transformIndexHtml(html) {
      if (process.env.WASHPRO_VALIDATION_SITE !== 'true') return html
      return applyWashproValidationHtml(html)
    },
  }
}

const __dirname = path.dirname(fileURLToPath(import.meta.url))

const API_PREFIXES = [
  'media',
  'admin',
  'auth',
  'api',
  'dashboard',
  'orders',
  'checkout',
  'checkout_bulk',
  'checkout_log',
  'checkout_undo',
  'upload_orders',
  'upload_orders_portal_csv',
  'upload_orders_rinse_dual_csv',
  'upload_conflicts',
  'upload_batches',
  'rinse',
  'employees',
  'issues',
  'order_processing',
  'order_tickets',
  'folder_shift',
  'geofence',
  'attendance',
  'operations-planner',
  'maintenance',
  'inventory',
]

/** @type {import('vite').UserConfigFn} */
export default defineConfig(({ mode }) => {
  // Repo-root `.env`: same PORT as `python run.py` / gunicorn (defaults 8000).
  const root = path.resolve(__dirname, '..')
  const env = loadEnv(mode, root, '')
  const backend =
    process.env.VITE_DEV_API_PROXY ||
    env.VITE_DEV_API_PROXY ||
    `http://127.0.0.1:${process.env.PORT || env.PORT || '8000'}`

  const proxy = Object.fromEntries(
    API_PREFIXES.map((p) => {
      const rule = { target: backend, changeOrigin: true }
      // Frontend PIN / attendance shell routes must not be swallowed by the API proxy.
      if (p === 'attendance') {
        rule.bypass = (req) => {
          const path = String(req.url || '').split('?')[0]
          if (
            path === '/attendance' ||
            path.startsWith('/attendance/role') ||
            path.startsWith('/attendance/maintenance') ||
            path.startsWith('/attendance/cleaning-tasks') ||
            path.startsWith('/attendance/lost-found') ||
            path.startsWith('/attendance/training') ||
            /^\/attendance\/[a-z0-9-]+$/i.test(path)
          ) {
            return '/index.html'
          }
          return null
        }
      }
      return [`/${p}`, rule]
    })
  )

  return {
    // Use repo-root `.env` (next to Flask DB vars). Only `VITE_*` keys are exposed to the client bundle.
    envDir: root,
    plugins: [react(), washproValidationHtml()],
    build: {
      chunkSizeWarningLimit: 900,
      rollupOptions: {
        output: {
          /** Split MUI into its own chunk (large); rest stays in shared vendor to avoid circular deps. */
          manualChunks(id) {
            if (!id.includes('node_modules')) return
            if (id.includes('@mui')) return 'mui'
            return 'vendor'
          },
        },
      },
    },
    server: {
      port: Number(env.VITE_DEV_PORT || 5052),
      proxy,
      // Avoid stale UI during local dev (browser caching the old JS graph).
      headers: {
        'Cache-Control': 'no-store',
      },
    },
    // Vitest config — ignored by `vite build` / `vite` dev server.
    // Node `node:test` files use the `.nodetest.js` suffix and are excluded here
    // so they run only under `npm run test:node`.
    test: {
      globals: true,
      environment: 'node',
      include: ['src/**/*.test.{js,jsx}'],
      exclude: [...configDefaults.exclude, '**/*.nodetest.js'],
    },
  }
})
