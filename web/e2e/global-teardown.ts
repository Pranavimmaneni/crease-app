// After the tests: remove every e2e-*@crease.test account and what it made.
import { execFileSync } from 'node:child_process'
import { PYTHON, SCRIPT } from './global-setup'

export default function globalTeardown() {
  execFileSync(PYTHON, [SCRIPT, 'cleanup'], { stdio: 'inherit' })
}
