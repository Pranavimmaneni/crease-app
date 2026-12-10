// Sign in and create an account (F8). Spotlight look (spec v2 section 6): a 440 px card in the centre, 50 px fields.
// No email check and no password reset in Phase 1; an admin resets passwords.
// Invite code is optional (10 Dec: the API runs with INVITE_REQUIRED=off). The field shows only when a link carries it: /signup?code=...
import { useState, type FormEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { Logo } from '../components/Layout'
import { ApiError } from '../lib/api'
import { useAuth } from '../lib/auth'

/** Only go back to a page on this site. */
function safeNext(next: string | null): string | null {
  return next && next.startsWith('/') && !next.startsWith('//') ? next : null
}

export default function SignIn({ mode }: { mode: 'signin' | 'signup' }) {
  const { signIn, signUp } = useAuth()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const next = safeNext(params.get('next'))
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [code, setCode] = useState(() => (params.get('code') ?? '').slice(0, 64))
  const hasCodeLink = useState(() => Boolean(params.get('code')))[0] // the field shows only when a link carries a code
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const isSignUp = mode === 'signup'
  const keepNext = next ? `?next=${encodeURIComponent(next)}` : ''

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setError('')
    // Checked here too, so a typo does not use one of the 5 sign-ups an hour.
    if (isSignUp && !/^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$/.test(email.trim())) return setError('Enter a valid email address.')
    if (isSignUp && password.length < 8) return setError('Use at least 8 characters.')
    if (isSignUp && !(/[A-Za-z]/.test(password) && /[0-9]/.test(password))) return setError('Use at least 1 letter and 1 number.')
    setBusy(true)
    try {
      if (isSignUp) await signUp(email, password, code.trim())
      else await signIn(email, password)
      navigate(next ?? '/', { replace: true })
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'Could not reach Crease. Try again.')
    } finally {
      setBusy(false)
    }
  }

  const field = 'field mt-2 h-[50px] text-[16px]'
  return (
    <div className="min-h-screen bg-bg px-4 py-6 text-fg lg:py-10">
      <div className="mx-auto max-w-[440px]">
        <Logo />
        <main id="main" className="card card-pad mt-8 lg:mt-14">
          <span className="inline-flex items-center rounded-full bg-volt px-3 py-1 text-[12px] font-bold text-ink">
            {isSignUp ? 'Free account' : 'Welcome back'}
          </span>
          <h1 className="display mt-3 text-[34px] uppercase lg:text-[52px]">{isSignUp ? 'Sign up' : 'Sign in'}</h1>
          <p className="mt-3 text-[15px] leading-relaxed text-muted">
            Stat pages, popular questions and saved answers need no account. Sign in to ask new questions:
            5 a day, free.
          </p>
          <form onSubmit={submit} className="mt-6 space-y-4" noValidate>
            {isSignUp && hasCodeLink && (
              <label className="block">
                <span className="label block text-[11px]">Invite code (optional)</span>
                <input
                  type="text"
                  autoComplete="off"
                  autoCapitalize="characters"
                  spellCheck={false}
                  maxLength={64}
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  placeholder="ABCD-EFGH-JKLM"
                  aria-describedby="invite-rule"
                  className={`${field} tracking-widest uppercase`}
                />
                <span id="invite-rule" className="mt-1 block text-xs text-muted">
                  Only if you were given a code. Each code works for one account.
                </span>
              </label>
            )}
            <label className="block">
              <span className="label block text-[11px]">Email</span>
              <input
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className={field}
              />
            </label>
            <label className="block">
              <span className="label block text-[11px]">Password</span>
              <input
                type="password"
                autoComplete={isSignUp ? 'new-password' : 'current-password'}
                required
                minLength={isSignUp ? 8 : undefined}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                aria-describedby={isSignUp ? 'password-rule' : undefined}
                className={field}
              />
              {isSignUp && (
                <span id="password-rule" className="mt-1 block text-xs text-muted">
                  At least 8 characters, with a letter and a number.
                </span>
              )}
            </label>
            {error && (
              <p role="alert" className="rounded-tile border border-line border-l-4 border-l-warn bg-soft p-3 text-sm text-warn">
                {error}
              </p>
            )}
            <button type="submit" disabled={busy} className="btn btn-primary w-full">
              {busy ? 'One moment' : isSignUp ? 'Create account' : 'Sign in'}
            </button>
          </form>
          <p className="mt-6 text-sm">
            {isSignUp ? 'Have an account? ' : 'No account yet? '}
            <Link to={(isSignUp ? '/signin' : '/signup') + keepNext} className="font-bold text-accent-text underline">
              {isSignUp ? 'Sign in' : 'Create one'}
            </Link>
          </p>
          <p className="mt-3 text-xs text-muted">
            Sessions last 30 days. Forgot your password? Ask the Crease team: an admin can reset it.
          </p>
        </main>
      </div>
    </div>
  )
}
