import { expect, test, type Page } from '@playwright/test'

const IPL = 'comp=IPL&from=2021&to=2024'

/** No sideways page scroll (docs/design.md). Wide grids scroll inside their own box. */
async function noSidewaysScroll(page: Page) {
  const width = page.viewportSize()!.width
  const pageWidth = await page.evaluate(() => document.documentElement.scrollWidth)
  expect(pageWidth).toBeLessThanOrEqual(width)
}

async function shot(page: Page, name: string) {
  await page.screenshot({ path: `test-results/screens/${name}-${test.info().project.name}.png`, fullPage: true })
}

test('home shows the ask box, 4 stat cards and featured players', async ({ page }) => {
  await page.goto(`/?${IPL}`)
  await expect(page.getByRole('button', { name: 'Ask', exact: true })).toBeVisible()
  await expect(page.getByText('Abhishek Sharma · Form')).toBeVisible()
  await expect(page.getByText('strike rate at Wankhede Stadium')).toBeVisible()
  await expect(page.getByRole('link', { name: /Suryakumar Yadav\s*162\.0/ }).first()).toBeVisible()
  await noSidewaysScroll(page)
  await shot(page, 'home')
})

test('batter page shows the Suryakumar fixture', async ({ page }) => {
  await page.goto(`/players/838?${IPL}`)
  const strip = page.locator('dl')
  await expect(strip).toContainText('162.0')
  await expect(strip).toContainText('1,570')
  await expect(strip).toContainText('969')
  await expect(page.getByRole('img', { name: /Wagon wheel/ })).toBeVisible()
  await noSidewaysScroll(page)
  await shot(page, 'batter')
  await page.getByRole('tab', { name: 'Shots' }).click()
  await expect(page.getByText(/Drawn: \d+ of 72 sixes/)).toBeVisible()
  await page.getByRole('tab', { name: 'Phases' }).click()
  await expect(page.getByRole('heading', { name: 'Vs bowling type' })).toBeVisible()
  await noSidewaysScroll(page)
})

test('bowler page shows the Bumrah fixture and the pitch map', async ({ page }) => {
  await page.goto(`/players/1546?${IPL}`)
  const strip = page.locator('dl')
  await expect(strip).toContainText('7.05')
  await expect(strip).toContainText('961')
  await expect(page.getByRole('img', { name: /Pitch map from \d+ legal balls/ })).toBeVisible()
  await noSidewaysScroll(page)
  await shot(page, 'bowler')
  await page.getByRole('tab', { name: 'Phases' }).click()
  await expect(page.getByRole('row', { name: /Death\s+7\.26\s+361/ })).toBeVisible()
})

test('bowler pitch map shows an empty state where there is no location data', async ({ page }) => {
  await page.goto('/players/1546?comp=SMAT')
  await expect(page.getByText(/No (bowling|length and line data) under/).first()).toBeVisible()
})

test('matchups show the heat grid and the weakest spot', async ({ page }) => {
  await page.goto(`/matchups/4196?${IPL}`)
  await expect(page.getByRole('table', { name: /Strike rate by bowling type and phase/ })).toBeVisible()
  await expect(page.getByText('BOWL HERE', { exact: true })).toBeVisible()
  await expect(page.getByText('Weakest spot')).toBeVisible()
  await noSidewaysScroll(page)
  await shot(page, 'matchups')
})

test('venue page shows the Wankhede fixture', async ({ page }) => {
  await page.goto(`/venues/70?${IPL}`)
  await expect(page.getByText(/27 of 45 results/).filter({ visible: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Run rate by phase' })).toBeVisible()
  await noSidewaysScroll(page)
  await shot(page, 'venue')
})

test('venues are grouped by competition', async ({ page }) => {
  await page.goto('/venues')
  for (const name of ['T20I', 'IPL', 'SMAT', 'BBL', 'CPL', 'T20 Blast']) {
    await expect(page.getByRole('heading', { name, exact: true })).toBeVisible()
  }
  await noSidewaysScroll(page)
  await shot(page, 'venues')
})

test('search finds a player by nickname and tells same-name players apart', async ({ page }) => {
  await page.goto('/players')
  const box = page.getByRole('searchbox', { name: /Search a player/ })
  await box.fill('SKY')
  await expect(page.getByRole('link', { name: /Suryakumar Yadav/ }).first()).toBeVisible()
  await box.fill('Rohit Sharma')
  await expect(page.getByRole('link', { name: /Rohit Sharma.*Mumbai Indians/ })).toBeVisible()
  await expect(page.getByRole('link', { name: /Rohit Sharma.*Jammu & Kashmir/ })).toBeVisible()
  await shot(page, 'players')
})

test('filters live in the URL so a link can be shared', async ({ page }) => {
  await page.goto('/players/838')
  await page.getByRole('button', { name: 'IPL', exact: true }).click()
  await expect(page).toHaveURL(/comp=IPL/)
  await page.reload()
  await expect(page.getByRole('button', { name: 'IPL', exact: true })).toHaveAttribute('aria-pressed', 'true')
})

test('a home chip asks a popular question and shows the answer with its SQL', async ({ page }) => {
  // A template answer: logged with status ok, so it does not land in the admin review queue.
  await page.goto('/')
  await page.getByRole('button', { name: 'Chasing at Wankhede' }).click()
  await expect(page).toHaveURL(/\/ask\?q=Chasing/)
  await expect(page.getByText('Popular question', { exact: true })).toBeVisible()
  // Ask v1 templates (W-18) say "matches with a result"; the October path said "results".
  await expect(page.getByText(/Chasing sides won \d+ of \d+ (results|matches with a result) at Wankhede Stadium/)).toBeVisible()
  // A-3: a closed Details summary now (visible, closed)
  await expect(page.getByText('How we got this', { exact: true })).toBeVisible()
  // A-3 fold cuts (fb268da): CSV and the flag are inside "How we got this"; open it as a user does
  await page.getByText('How we got this', { exact: true }).click()
  await expect(page.getByRole('button', { name: 'Wrong answer? Tell us' })).toBeVisible()
  await noSidewaysScroll(page)
  await shot(page, 'ask')
})

test('a shared /ask?q= link only fills the box and does not ask', async ({ page }) => {
  await page.goto('/ask?q=Chasing%20at%20Wankhede')
  await expect(page.getByLabel('Ask a cricket question').first()).toHaveValue('Chasing at Wankhede')
  await expect(page.getByText('Check the question, then press Ask.')).toBeVisible()
  await expect(page.getByText('How we got this', { exact: true })).toHaveCount(0)
})
