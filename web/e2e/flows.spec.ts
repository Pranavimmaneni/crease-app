import { expect, test, type BrowserContext, type Page } from '@playwright/test'

// W-36: game plan, auction and fantasy flows, at $0.
// Run against the LOCAL database and the API in replay mode (no model, no key):
//   api/.venv/Scripts/python.exe api/scripts/local_env.py serve --replay
// With no recording for a model turn, the app must show its own error or the data, never a crash and never a model
// call. When recordings exist (W-39 records the demo plans), the same tests also see the finished plan.

async function useSession(context: BrowserContext, token: string) {
  await context.addCookies([{ name: 'crease_session', value: token, domain: 'localhost', path: '/', httpOnly: true, sameSite: 'Lax' }])
}

async function noSidewaysScroll(page: Page) {
  const width = page.viewportSize()!.width
  const pageWidth = await page.evaluate(() => document.documentElement.scrollWidth)
  expect(pageWidth).toBeLessThanOrEqual(width)
}

async function shot(page: Page, name: string) {
  await page.screenshot({ path: `test-results/screens/${name}-${test.info().project.name}.png`, fullPage: true })
}

test('game plan: a signed-in user gets the data pack, then a plan or a clear message', async ({ page, context }) => {
  await useSession(context, process.env.E2E_USER_SESSION!)
  await page.goto('/gameplan')
  await expect(page.getByRole('heading', { name: 'Plan a match' })).toBeVisible()
  const make = page.getByRole('button', { name: /^Make (data-only )?plan$/ })
  await expect(make).toBeDisabled() // no opponent, ground or date yet
  // The first "Try:" example fills the teams, the ground and the date.
  const example = page.locator('form').getByRole('button').filter({ hasNotText: /plan|Working/i }).first()
  await example.click()
  await expect(make).toBeEnabled()
  await make.click()
  await expect(page.getByRole('region', { name: 'Plan progress' })).toBeVisible()
  await expect(page.locator('#data-title')).toBeVisible({ timeout: 45_000 })
  // A-3 (plan v4): the data pack is behind a closed Details, so it is in the page but not visible
  await expect(page.getByText(/Likely XI ·/)).toBeAttached()
  // Replay with no recording: an error notice with "Try again"; with a recording: the plan cards.
  await expect(page.getByRole('button', { name: 'Try again' }).or(page.getByRole('heading', { name: /plan/i }).nth(1)))
    .toBeVisible({ timeout: 60_000 })
  await noSidewaysScroll(page)
  await shot(page, 'gameplan')
})

test('game plan: a guest is asked to sign in', async ({ page }) => {
  await page.goto('/gameplan')
  await expect(page.getByText('Sign in to make a game plan.')).toBeVisible()
})

test('auction: pick a franchise page, then watch the AI teams bid', async ({ page }) => {
  await page.goto('/auction')
  await expect(page.getByRole('heading', { name: 'Pick your franchise' })).toBeVisible()
  const poolTag = page.getByText(/^\d+ players in the pool$/)
  await expect(poolTag).toBeVisible()
  expect(Number((await poolTag.textContent())!.split(' ')[0])).toBeGreaterThan(100)
  await expect(page.getByRole('button', { name: 'Open the war room' })).toBeDisabled()
  await noSidewaysScroll(page)
  await shot(page, 'auction-pick')
  await page.getByRole('button', { name: 'Watch the AI teams only' }).click()
  await expect(page.getByRole('progressbar', { name: 'Time left' }).or(page.getByText('Watching')).first())
    .toBeVisible({ timeout: 20_000 })
  await noSidewaysScroll(page)
  await shot(page, 'auction-live')
})

// Plan v4 X-1 (session X): the active pool is the official list, so lots come in the official set order.
test('auction: the first lot is from set 1 (BA1) and the set label shows', async ({ page, request }) => {
  const state = await (await request.get('/api/auction/state')).json()
  const players = state.players as { set_no?: number | null }[]
  expect(players.length).toBe(282)
  expect(players.every((p) => typeof p.set_no === 'number')).toBe(true)
  const set1 = players.filter((p) => p.set_no === 1).length
  await page.goto('/auction')
  await page.getByRole('button', { name: 'Watch the AI teams only' }).click()
  const label = page.getByTestId('lot-set')
  await expect(label).toBeVisible({ timeout: 20_000 })
  await expect(label).toHaveText(/^Set 1 · BA1 · Capped batters$/)
  // The market gate can skip a lot, but the first open lot is still inside set 1.
  const lotNo = Number(/Lot (\d+) of/.exec((await page.getByText(/^Lot \d+ of \d+/).textContent())!)![1])
  expect(lotNo).toBeLessThanOrEqual(set1)
})

test('auction: the proof page shows the checks', async ({ page }) => {
  await page.goto('/auction/proof')
  await expect(page.getByRole('heading', { name: 'Does the AI work?' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'The checks' })).toBeVisible({ timeout: 30_000 })
  await noSidewaysScroll(page)
})

test('auction plan: a signed-in user sees the assistant form or "not on yet", and the question box answers or explains', async ({ page, context }) => {
  await useSession(context, process.env.E2E_USER_SESSION!)
  await page.goto('/auction/plan')
  await expect(page.getByRole('heading', { name: 'Plan your auction' })).toBeVisible()
  await expect(page.getByText('Your franchise').or(page.getByText('The auction assistant is not on yet.')).first()).toBeVisible()
  const box = page.getByRole('textbox', { name: 'Your question about the auction pool' })
  if (await box.count()) {
    await box.fill('best overseas finisher available')
    // exact: X-6 added an info button "About: Ask about the pool" in the same region
    await page.getByRole('region', { name: 'Ask about the pool' }).getByRole('button', { name: 'Ask', exact: true }).click()
    // Replay with no recording: an alert or a status line; with a recording: the checked answer.
    await expect(page.getByRole('region', { name: 'Ask about the pool' }).getByRole('alert')
      .or(page.getByRole('region', { name: 'Ask about the pool' }).getByRole('status'))
      .or(page.getByText(/no match data in Crease/)).first()).toBeVisible({ timeout: 60_000 })
  }
  await noSidewaysScroll(page)
  await shot(page, 'auction-plan')
})

test('fantasy API: BBL opener default team keeps the rules; India pool is a list', async ({ request }) => {
  const r = await request.get('/api/fantasy/default')
  expect(r.status()).toBe(200)
  const d = await r.json()
  expect(d.data_version).toBe('v3')
  expect(d.fixture.team1_name).toBe('Melbourne Renegades')
  expect(d.fixture.team2_name).toBe('Perth Scorchers')
  for (const team of [d.h2h, d.gl]) {
    expect(team.player_ids).toHaveLength(11)
    expect(new Set(team.player_ids).size).toBe(11)
    expect(team.player_ids).toContain(team.captain)
    expect(team.player_ids).toContain(team.vice_captain)
    expect(team.captain).not.toBe(team.vice_captain)
    for (const [role, [lo, hi]] of Object.entries(d.rules.role_limits as Record<string, [number, number]>)) {
      expect(team.role_counts[role] ?? 0).toBeGreaterThanOrEqual(lo)
      expect(team.role_counts[role] ?? 0).toBeLessThanOrEqual(hi)
    }
    expect(Math.max(team.side_counts.team1, team.side_counts.team2)).toBeLessThanOrEqual(d.rules.max_per_side)
  }
  // A player with no data is never in the default team.
  const noData = new Set(d.players.filter((p: { projection: number | null }) => p.projection == null).map((p: { player_id: number }) => p.player_id))
  expect(d.h2h.player_ids.filter((id: number) => noData.has(id))).toHaveLength(0)

  // Swap one player: the API keeps 11 or explains the rule that stops it.
  const out = d.h2h.player_ids.find((id: number) => id !== d.h2h.captain && id !== d.h2h.vice_captain)
  const inId = d.players.map((p: { player_id: number }) => p.player_id).find((id: number) => !d.h2h.player_ids.includes(id))
  const s = await request.get(`/api/fantasy/swap?team=${d.h2h.player_ids.join(',')}&out=${out}&in=${inId}`)
  expect([200, 422]).toContain(s.status())
  if (s.status() === 200) {
    const sw = await s.json()
    expect(JSON.stringify(sw)).toContain(String(inId))
  }

  const ip = await request.get('/api/fantasy/india-pool')
  expect(ip.status()).toBe(200)
  const pool = await ip.json()
  expect(pool.note).toMatch(/not a team/)
  expect(pool.players.length).toBeGreaterThan(11)
})
