import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { VitePWA } from 'vite-plugin-pwa'

// Stat pages a phone may open again offline (GET only). Account, admin and Ask are never cached.
const STATS_API = /\/api\/(meta|search|home|featured|players|matchups|venues)(\/|\?|$)/
const FONTS = /^https:\/\/fonts\.(googleapis|gstatic)\.com\//

// The API runs on port 8000 (cd api && uvicorn app.main:app). In production Vercel rewrites /api.
export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    // PWA (F11): manifest, icons, service worker. Off in `npm run dev`; build and preview to try it.
    VitePWA({
      registerType: 'autoUpdate',
      includeAssets: ['favicon-32.png', 'apple-touch-icon.png'],
      manifest: {
        name: 'Crease – T20 cricket stats',
        short_name: 'Crease',
        description: "Men's T20 cricket stats from 1.2M balls. Ask a question, see every ball.",
        start_url: '/',
        scope: '/',
        display: 'standalone',
        orientation: 'portrait',
        background_color: '#0b0d12',
        theme_color: '#0b0d12',
        icons: [
          { src: 'pwa-192.png', sizes: '192x192', type: 'image/png' },
          { src: 'pwa-512.png', sizes: '512x512', type: 'image/png' },
          { src: 'maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
        ],
      },
      workbox: {
        globPatterns: ['**/*.{js,css,html,png,svg,woff2}'],
        navigateFallback: '/index.html', // the app shell opens offline; pages then show what is cached
        navigateFallbackDenylist: [/^\/api\//],
        runtimeCaching: [
          {
            urlPattern: STATS_API,
            handler: 'NetworkFirst',
            options: {
              cacheName: 'crease-stats',
              networkTimeoutSeconds: 6,
              expiration: { maxEntries: 300, maxAgeSeconds: 7 * 24 * 60 * 60 },
              cacheableResponse: { statuses: [200] },
            },
          },
          {
            urlPattern: FONTS,
            handler: 'CacheFirst',
            options: {
              cacheName: 'crease-fonts',
              expiration: { maxEntries: 20, maxAgeSeconds: 365 * 24 * 60 * 60 },
              cacheableResponse: { statuses: [0, 200] },
            },
          },
        ],
      },
    }),
  ],
  server: {
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
  preview: {
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
})
