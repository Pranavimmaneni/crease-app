// Before the tests: make the e2e accounts (passwords go to e2e/.users.json, gitignored).
import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

export const PYTHON = fileURLToPath(new URL('../../api/.venv/Scripts/python.exe', import.meta.url))
export const SCRIPT = fileURLToPath(new URL('./e2e_users.py', import.meta.url))

export default function globalSetup() {
  execFileSync(PYTHON, [SCRIPT, 'cleanup'], { stdio: 'inherit' }) // leftovers from a stopped run
  execFileSync(PYTHON, [SCRIPT, 'setup'], { stdio: 'inherit' })
  const users = JSON.parse(readFileSync(new URL('./.users.json', import.meta.url), 'utf8'))
  process.env.E2E_ADMIN_EMAIL = users.admin.email
  process.env.E2E_ADMIN_PASSWORD = users.admin.password
  process.env.E2E_USER_EMAIL = users.user.email
  process.env.E2E_USER_PASSWORD = users.user.password
  process.env.E2E_ADMIN_SESSION = users.admin.session
  process.env.E2E_USER_SESSION = users.user.session
  process.env.E2E_INVITE_CODE = users.invite_code ?? ''
}
