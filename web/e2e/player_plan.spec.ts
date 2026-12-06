// Player plan tab (plan v3 W-9, W-17, W-61; session A). For L: copy to web/e2e/player_plan.spec.ts.
// Runs at 390 px and 1440 px. Uses "Data pack only": no model call, $0, no quota.
import { expect, test, type BrowserContext, type Page } from '@playwright/test'

async function useSession(context: BrowserContext, token: string) {
  await context.addCookies([{ name: 'crease_session', value: token, domain: 'localhost', path: '/', httpOnly: true, sameSite: 'Lax' }])
}

async function noSidewaysScroll(page: Page) {
  const width = page.viewportSize()!.width
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
}

test('a guest sees the Player plan tab and a sign-in link back to it', async ({ page }) => {
  await page.goto('/gameplan?tab=player')
  await expect(page.getByRole('tab', { name: 'Player plan' })).toHaveAttribute('aria-selected', 'true')
  // The header has its own sign-in links; check the one in the page body.
  await expect(page.locator('#main a[href="/signin?next=%2Fgameplan%3Ftab%3Dplayer"]')).toBeVisible()
})

test('the data pack v Sri Lanka shows sections 1-9, counts under 30 balls and at most 1 short quote', async ({ page, context }) => {
  await useSession(context, process.env.E2E_USER_SESSION!)
  await page.goto('/gameplan')
  await page.getByRole('tab', { name: 'Player plan' }).click()
  await expect(page).toHaveURL(/tab=player/)
  await page.getByRole('button', { name: /Vaibhav Suryavanshi v Sri Lanka/ }).click()
  // With no plans left today the app offers only "Make data pack": the same data pack, no model.
  await page.getByRole('button', { name: /^(Data pack only|Make data pack)$/ }).click()
  for (const name of ['Snapshot', 'Bowler kinds by phase', 'How he gets out', 'Where he scores', 'Sri Lanka bowling options', 'The plan', 'What we do not know', 'Match reports']) {
    await expect(page.getByRole('heading', { name, exact: true })).toBeVisible({ timeout: 20_000 })
  }
  await expect(page.locator('#pp-6')).toContainText('You asked for the data pack only')
  // under 30 balls: a badge and no strike rate on that line
  // innermost list items only: a parent line (30+ balls) may hold an under-30 line inside it
  const low = page.locator('li:not(:has(li))', { hasText: 'under 30 balls: counts only' })
  expect(await low.count()).toBeGreaterThan(0)
  for (const text of await low.allInnerTexts()) expect(text).not.toMatch(/\bSR \d/)
  // section 9: a label is always there; at most 1 quote, 14 words or fewer, with a link
  await expect(page.locator('#pp-9')).toContainText(/match reports that name him|no relevant report found|not available on this server/i)
  const quotes = page.locator('#pp-9 blockquote')
  expect(await quotes.count()).toBeLessThanOrEqual(1)
  if (await quotes.count()) {
    const words = (await quotes.innerText()).replace(/[“”]/g, '').trim().split(/\s+/)
    expect(words.length).toBeLessThanOrEqual(14)
    await expect(page.locator('#pp-9 figcaption a')).toHaveAttribute('href', /^https:\/\/www\.espncricinfo\.com\//)
  }
  await noSidewaysScroll(page)
  await page.screenshot({ path: `test-results/screens/player-plan-${test.info().project.name}.png`, fullPage: true })
})
