// PWA (F11) on the production build: install manifest, service worker, and pages you opened work offline.
// Run: npx playwright test -c playwright.pwa.config.ts (it builds the app and serves it on port 4173).
import { expect, test } from '@playwright/test'

test('the app installs and opens a page you saw before when offline', async ({ page, context }) => {
  await page.goto('/players/669?comp=IPL&from=2021&to=2024')
  await expect(page.locator('dl')).toContainText('162.0')
  await page.evaluate(() => navigator.serviceWorker.ready)
  const manifest = await page.evaluate(async () => {
    const link = document.querySelector<HTMLLinkElement>('link[rel=manifest]')!
    return (await fetch(link.href)).json()
  })
  expect(manifest.display).toBe('standalone')
  expect(manifest.icons.map((i: { sizes: string }) => i.sizes)).toEqual(['192x192', '512x512', '512x512'])
  // The first load happens before the service worker controls the page; load again so it caches the stats.
  await page.reload()
  await expect(page.locator('dl')).toContainText('162.0')

  await context.setOffline(true)
  await page.reload()
  await expect(page.locator('dl')).toContainText('162.0')
  await expect(page.getByText("You're offline. Pages you opened before still work.")).toBeVisible()
  await page.goto('/venues/64')
  await expect(page.getByRole('alert')).toContainText("You're offline, and this page was not saved")
  await context.setOffline(false)
})
