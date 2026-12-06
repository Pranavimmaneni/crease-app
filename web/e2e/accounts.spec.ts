// Accounts (F8) and admin (F9) at 390 px and 1440 px. The e2e accounts and their sessions come from
// global-setup.ts. Sign-up allows 5 an hour and sign-in 10 tries per 15 minutes per IP, so only the
// desktop run uses those forms; the other tests start with a session cookie.
import { expect, test, type BrowserContext, type Page } from '@playwright/test'

async function noSidewaysScroll(page: Page) {
  const width = page.viewportSize()!.width
  const pageWidth = await page.evaluate(() => document.documentElement.scrollWidth)
  expect(pageWidth).toBeLessThanOrEqual(width)
}

async function shot(page: Page, name: string) {
  await page.screenshot({ path: `test-results/screens/${name}-${test.info().project.name}.png`, fullPage: true })
}

async function useSession(context: BrowserContext, token: string) {
  await context.addCookies([{ name: 'crease_session', value: token, domain: 'localhost', path: '/', httpOnly: true, sameSite: 'Lax' }])
}

async function signIn(page: Page, email: string, password: string) {
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
}

const signInLink = (page: Page) => page.getByRole('link', { name: 'Sign in' }).filter({ visible: true })

test('a guest sees Sign in, and /admin asks for sign-in', async ({ page }) => {
  await page.goto('/')
  await expect(signInLink(page)).toBeVisible()
  await page.goto('/admin')
  await expect(page).toHaveURL(/\/signin\?next=\/admin/)
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
  await noSidewaysScroll(page)
  await shot(page, 'signin')
})

test('sign up shows the quota bar and the account page', async ({ page }) => {
  test.skip(test.info().project.name !== 'desktop', 'sign-up is limited to 5 an hour per IP')
  test.skip(!process.env.E2E_INVITE_CODE, 'no invite_codes table in this database (run db/migrate.py)')
  const email = `e2e-new-${Date.now()}@crease.test`
  await page.goto('/signup')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill('short')
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page.getByRole('alert')).toContainText('at least 8 characters')
  await page.getByLabel('Password').fill(`e2e-${Date.now()}-pass`)
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page.getByRole('alert')).toHaveText('Enter your invite code.')
  await page.getByLabel('Invite code').fill('ZZZZ-ZZZZ-ZZZZ')
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page.getByRole('alert')).toHaveText('This invite code is not valid.')
  await page.getByLabel('Invite code').fill(process.env.E2E_INVITE_CODE!)
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page.getByText('10 of 10 new questions left today')).toBeVisible()
  await page.getByRole('link', { name: 'My account' }).filter({ visible: true }).click()
  await expect(page.getByRole('heading', { name: email })).toBeVisible()
  await expect(page.getByText('No questions yet')).toBeVisible()
})

test('sign in refuses a wrong password, then signs in and out', async ({ page }) => {
  test.skip(test.info().project.name !== 'desktop', 'sign-in is limited to 10 tries per 15 minutes per IP')
  await page.goto('/signin?next=/account')
  await signIn(page, process.env.E2E_USER_EMAIL!, 'wrong-password')
  await expect(page.getByRole('alert')).toHaveText('Wrong email or password.')
  await signIn(page, process.env.E2E_USER_EMAIL!, process.env.E2E_USER_PASSWORD!)
  await expect(page.getByRole('heading', { name: process.env.E2E_USER_EMAIL! })).toBeVisible()
  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page).toHaveURL(/\/$/)
  await expect(signInLink(page)).toBeVisible()
})

test('a signed-in user sees the quota bar and the account, not admin', async ({ page, context }) => {
  await useSession(context, process.env.E2E_USER_SESSION!)
  await page.goto('/')
  await expect(page.getByText('10 of 10 new questions left today')).toBeVisible()
  await noSidewaysScroll(page)
  await page.goto('/account')
  await expect(page.getByRole('heading', { name: process.env.E2E_USER_EMAIL! })).toBeVisible()
  await expect(page.getByText('Free account.')).toBeVisible()
  await noSidewaysScroll(page)
  await shot(page, 'account')
  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: 'Admins only' })).toBeVisible()
})

test('an admin sees data health and the review queue', async ({ page, context }) => {
  await useSession(context, process.env.E2E_ADMIN_SESSION!)
  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: 'Data health' })).toBeVisible()
  await expect(page.getByText('1,222,887', { exact: true })).toBeVisible()
  await expect(page.getByText('13/13')).toBeVisible()
  await expect(page.getByText('54.4%')).toBeVisible()
  const item = page.getByRole('listitem').filter({ hasText: 'e2e review: how many sixes' })
  await expect(item).toBeVisible()
  await item.getByRole('button', { name: 'Write correct SQL' }).click()
  await item.getByRole('button', { name: 'Test SQL' }).click()
  await expect(item.getByRole('alert')).toContainText("table 'player_sixes' is not allowed")
  await noSidewaysScroll(page)
  await shot(page, 'admin')
})

test('an admin makes an invite code, sees it once, and withdraws it', async ({ page, context }) => {
  test.skip(test.info().project.name !== 'desktop', 'one run is enough: each run adds a code')
  test.skip(!process.env.E2E_INVITE_CODE, 'no invite_codes table in this database (run db/migrate.py)')
  await useSession(context, process.env.E2E_ADMIN_SESSION!)
  await page.goto('/admin')
  const name = `e2e panel ${Date.now()}`
  await page.getByLabel('Name of the person').fill(name)
  await page.getByRole('button', { name: 'Make code' }).click()
  await expect(page.getByRole('status')).toContainText(`Invite code made for ${name}`)
  await expect(page.locator('code').filter({ hasText: /^[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}$/ })).toBeVisible()
  const row = page.getByRole('row').filter({ hasText: name })
  await expect(row).toContainText('Open')
  await row.getByRole('button', { name: 'Withdraw' }).click()
  await expect(page.getByRole('status')).toContainText(`The code for ${name} is withdrawn.`)
  await expect(row).toContainText('Withdrawn')
  await noSidewaysScroll(page)
})
