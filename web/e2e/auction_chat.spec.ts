// Plan v4 X-5 + X-6: plan chat on /auction/plan with the API mocked (no model, no database, $0).
// fixtures/auction_chat_events.json holds real NDJSON events from the fake-model tests in api/tests/test_auction_chat.py:
// a plan (version 1), an answer, a change (version 2 with a diff) and a refused change (purse rule).
import { readFileSync } from 'node:fs'
import { expect, test, type Page, type Route } from '@playwright/test'

const EV = JSON.parse(readFileSync(new URL('./fixtures/auction_chat_events.json', import.meta.url), 'utf-8'))
const USER = { user: { email: 'e2e-user@crease.test', role: 'user' }, quota: null }
const INFO = { on: true, deadline_s: 240, teams: [{ team: 'SRH', name: 'Sunrisers Hyderabad', purse_cr: 40.15, slots: 7, overseas_slots: 3 }] }
const ndjson = (route: Route, ...events: unknown[]) =>
  route.fulfill({ status: 200, contentType: 'application/x-ndjson', body: events.map((e) => JSON.stringify(e)).join('\n') + '\n' })

async function mockApi(page: Page) {
  await page.route('**/api/**', (route) => route.fulfill({ status: 404, json: { detail: 'Not found' } }))
  await page.route('**/api/auth/me', (route) => route.fulfill({ json: USER }))
  await page.route('**/api/auction/assistant', (route) =>
    route.request().method() === 'POST' ? ndjson(route, EV.plan) : route.fulfill({ json: INFO }),
  )
  const turns = [EV.answer, EV.change, EV.refused]
  await page.route('**/api/auction/plan/*/chat', (route) => ndjson(route, turns.shift()))
}

test('plan chat: answer, change with a diff, refused change; no sideways scroll', async ({ page }) => {
  await mockApi(page)
  await page.goto('/auction/plan')
  await page.getByRole('combobox').selectOption('SRH')
  await page.getByRole('button', { name: 'Make plan' }).click()
  await expect(page.getByTestId('plan-version')).toContainText('1')
  const chat = page.getByRole('region', { name: 'Talk to your plan' })
  await expect(chat).toContainText('10 turns left today')
  // The pool question box gives way to the chat once the plan has an id.
  await expect(page.getByRole('heading', { name: 'Ask about the pool' })).toHaveCount(0)

  const box = page.getByLabel('Your message about the plan')
  await box.fill('What is the powerplay strike rate of my first choice?')
  await chat.getByRole('button', { name: 'Send' }).click()
  await expect(chat).toContainText('154.3')
  await expect(chat).toContainText('9 turns left today')

  await box.fill('Swap the first choice for the backup')
  await chat.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByTestId('plan-diff')).toContainText('Version 2')
  await expect(page.getByTestId('plan-version')).toContainText('2')

  await box.fill('Bid 30 cr on every first choice')
  await chat.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByTestId('chat-refused')).toContainText('purse')
  await expect(page.getByTestId('plan-version')).toContainText('2') // a refused change keeps version 2

  const width = page.viewportSize()!.width
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
})
