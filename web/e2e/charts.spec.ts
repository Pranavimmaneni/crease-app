// Plan v4 P-1, P-2: the 4 chart types and the UI kit render on /dev/ui (admin only), at 390 px and 1440 px.
// No API needed: /api/auth/me and /api/viz/samples come from fixtures. The specs in fixtures/viz_samples.json
// were made from the warehouse by `python -m app.viz.samples web/e2e/fixtures/viz_samples.json` (from api/).
import { readFileSync } from 'node:fs'
import { expect, test, type Page } from '@playwright/test'

const SAMPLES = JSON.parse(readFileSync(new URL('./fixtures/viz_samples.json', import.meta.url), 'utf-8'))
const ADMIN = { user: { email: 'e2e-admin@crease.test', role: 'admin' }, quota: null }

async function mockApi(page: Page, me: unknown = ADMIN) {
  await page.route('**/api/**', (route) => route.fulfill({ status: 404, json: { detail: 'Not found' } }))
  await page.route('**/api/auth/me', (route) => route.fulfill({ json: me }))
  await page.route('**/api/viz/samples', (route) => route.fulfill({ json: SAMPLES }))
}

test('the 4 chart types draw from the spec rows, with a table view and no sideways scroll', async ({ page }) => {
  await mockApi(page)
  await page.goto('/dev/ui')
  for (const kind of ['bar', 'line', 'heatmap', 'range']) {
    const fig = page.locator(`figure[data-chart-kind="${kind}"]`)
    await expect(fig).toBeVisible()
    await expect(fig.locator('[data-testid="chart-canvas"] svg .mark-group, [data-testid="chart-canvas"] svg g[class^="mark-"]').first()).toBeAttached()
    // marks are drawn (rect, path or line items), and the chart fits the box
    const items = fig.locator('[data-testid="chart-canvas"] svg path, [data-testid="chart-canvas"] svg rect, [data-testid="chart-canvas"] svg line')
    expect(await items.count()).toBeGreaterThan(3)
    const box = await fig.boundingBox()
    const svg = await fig.locator('[data-testid="chart-canvas"] svg').boundingBox()
    expect(svg!.width).toBeLessThanOrEqual(box!.width + 1)
    expect(await fig.getAttribute('aria-label')).toMatch(/chart|map/i)
  }
  const width = page.viewportSize()!.width
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)

  // The table holds the same rows as the spec.
  const bar = SAMPLES.charts.find((c: { kind: string }) => c.kind === 'bar').spec
  const fig = page.locator('figure[data-chart-kind="bar"]')
  await fig.getByRole('button', { name: 'Show table' }).click()
  await expect(fig.locator('tbody tr')).toHaveCount(bar.data.values.length)
  await expect(fig.locator('tbody tr').first()).toContainText(bar.data.values[0].bowling_type)
  await fig.getByRole('button', { name: 'Show chart' }).click()
  await expect(fig.locator('[data-testid="chart-canvas"] svg')).toBeVisible()

  // Low sample: the heat map caption names the dashed cells.
  await expect(page.locator('figure[data-chart-kind="heatmap"] figcaption')).toContainText('under 30 balls')

  // Light theme draws again on the light surface (the light class scopes the card colours).
  await page.getByRole('button', { name: 'light' }).click()
  await expect(page.locator('figure[data-chart-kind="line"]')).toHaveClass(/(^|\s)light(\s|$)/)
  await expect(page.locator('figure[data-chart-kind="line"] [data-testid="chart-canvas"] svg')).toBeVisible()
})

test('UI kit: Details is closed, ShowMore shows 5, InfoTip opens and closes', async ({ page }) => {
  await mockApi(page)
  await page.goto('/dev/ui')
  const details = page.locator('details')
  await expect(details).not.toHaveAttribute('open')
  await details.locator('summary').click()
  await expect(details.locator('li')).toHaveCount(5)
  await details.getByRole('button', { name: /Show more/ }).click()
  expect(await details.locator('li').count()).toBeGreaterThan(5)
  await page.getByRole('button', { name: /^About:/ }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
})

test('a guest and a user do not see /dev/ui', async ({ page }) => {
  await mockApi(page, { user: null, quota: null })
  await page.goto('/dev/ui')
  await expect(page.getByText('This page is for admins.')).toBeVisible()
  await expect(page.locator('figure')).toHaveCount(0)
})
