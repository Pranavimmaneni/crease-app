import { defineConfig } from '@playwright/test'

// Pages at phone (390 px) and desktop (1440 px) widths (PRD: Playwright tests).
// Needs the API (port 8000) and the web dev server (port 5173). Both start here if not running.
export default defineConfig({
  testDir: './e2e',
  testIgnore: 'pwa.spec.ts', // runs on the production build: playwright.pwa.config.ts
  globalSetup: './e2e/global-setup.ts', // e2e accounts; removed again in global-teardown.ts
  globalTeardown: './e2e/global-teardown.ts',
  timeout: 60_000,
  expect: { timeout: 15_000 },
  use: { baseURL: 'http://localhost:5173' },
  projects: [
    { name: 'phone', use: { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true } },
    { name: 'desktop', use: { viewport: { width: 1440, height: 900 } } },
  ],
  webServer: [
    {
      command: '../api/.venv/Scripts/python.exe -m uvicorn app.main:app --app-dir ../api --port 8000',
      url: 'http://127.0.0.1:8000/api/health',
      reuseExistingServer: true,
    },
    { command: 'npm run dev -- --port 5173 --strictPort', url: 'http://localhost:5173', reuseExistingServer: true },
  ],
})
