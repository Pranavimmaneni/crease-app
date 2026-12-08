// Plan v4 X-6: purse and slot marks on the set-up screen, purse and squad bars per team in the live auction, and
// the price-v-band chart on the report card. Uses the real /api/auction/state (local DB, $0); the bids run in the browser.
import { expect, test } from '@playwright/test'

test('auction: slot squares, live purse bars, price-v-band chart with a table', async ({ page }) => {
  test.setTimeout(180_000)
  await page.goto('/auction')
  await expect(page.getByTestId('slot-pips')).toHaveCount(10, { timeout: 60_000 })
  await expect(page.locator('details').first()).not.toHaveAttribute('open') // Rules is closed
  await page.getByRole('button', { name: /^Mumbai Indians/ }).click()
  await page.getByRole('button', { name: 'Open the war room' }).click()
  await page.getByRole('button', { name: /Start the auction/i }).click()

  const bars = page.getByTestId('purse-bars')
  await expect(bars.locator('li')).toHaveCount(10)
  await expect(bars).toContainText('Purse left')
  await expect(bars.locator('li', { hasText: 'MI' }).first()).toHaveAttribute('title', /₹[\d.]+ cr left of ₹[\d.]+ cr · squad \d+/)

  await page.getByRole('button', { name: 'Simulate to the end' }).click()
  await expect(page.getByRole('heading', { name: /Report card/i })).toBeVisible({ timeout: 150_000 })
  const all = page.locator('details', { hasText: 'All teams · top 10 buys v price band' })
  await all.locator('summary').first().click()
  const fig = all.getByTestId('price-bands')
  await expect(fig.locator('ul > li')).toHaveCount(10)
  await expect(fig.locator('ul > li').first()).toHaveAttribute('title', /band ₹[\d.]+ cr to ₹[\d.]+ cr · P50/)
  await fig.locator('summary', { hasText: 'Table' }).click()
  await expect(fig.locator('tbody tr')).toHaveCount(10)

  const width = page.viewportSize()!.width
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
})
