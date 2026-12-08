// Plan v4 F-1/F-2 (L, at the merge of wt/fantasy 8a717a9): the fantasy page in the browser, local DB, $0.
// The swap flow: "Swap a player" -> tap the pitch chip to take out -> "Bring in" in the Squads table (it opens itself).
// The API keeps 11 players, or a broken rule shows as an alert next to the squads.
import { expect, test } from '@playwright/test'

test('fantasy page: 11 on the pitch, closed details, swap a player through the squads', async ({ page }) => {
  await page.goto('/fantasy')
  const pitch = page.getByRole('region', { name: 'Your team on the pitch' })
  await expect(pitch.getByRole('button', { name: /Open last 10 matches$/ })).toHaveCount(11, { timeout: 30_000 })

  // F-2 declutter: these 3 are closed at first
  for (const name of ['Backtest: would this team have worked?', 'India T20I pool (a list, not a team)']) {
    await expect(page.locator('details', { has: page.getByText(name, { exact: true }) })).not.toHaveAttribute('open')
  }
  const squads = page.locator('#fantasy-squads')
  await expect(page.getByRole('button', { name: 'Bring in' })).toHaveCount(0)

  await page.getByRole('button', { name: 'Swap a player' }).click()
  const chips = pitch.getByRole('button', { name: /Take out$/ })
  await expect(chips).toHaveCount(11)
  await chips.nth(5).click()
  await expect(page.getByText(/^Take out .+: pick who comes in from the squads\.$/)).toBeVisible()
  const bringIn = squads.getByRole('button', { name: 'Bring in' })
  await expect(bringIn.first()).toBeVisible()
  await bringIn.first().click()

  // Either the swap went through (back to normal mode, still 11) or the rule that stops it is shown.
  await expect(page.getByRole('alert').or(page.getByRole('button', { name: 'Swap a player' }))).toBeVisible({ timeout: 30_000 })
  if (await page.getByRole('alert').isVisible()) {
    await expect(page.getByRole('button', { name: 'Cancel the swap' })).toBeVisible()
  } else {
    await expect(pitch.getByRole('button', { name: /Open last 10 matches$/ })).toHaveCount(11)
  }

  const width = page.viewportSize()!.width
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
})
