// Sign in and create an account (F8). Look: docs/mockups/DesktopAdminSignIn.png, for everyone.
// No email check and no password reset in Phase 1; an admin resets passwords.
// Sign-up needs a single-use invite code from the admin (plan v3 W-24b). A link may carry it: /signup?code=...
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
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const isSignUp = mode === 'signup'
  const keepNext = next ? `?next=${encodeURIComponent(next)}` : ''

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setError('')
    // Checked here too, so a typo does not use one of the 5 sign-ups an hour.
    if (isSignUp && password.length < 8) return setError('Use at least 8 characters.')
    if (isSignUp && !code.trim()) return setError('Enter your invite code.')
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

  return (
    <div className="relative min-h-screen overflow-hidden bg-ink text-paper">
      <div aria-hidden="true" className="absolute inset-y-0 right-0 hidden w-[34%] bg-surface lg:block" />
      <div aria-hidden="true" className="absolute inset-y-0 right-[30%] hidden w-8 -skew-x-[14deg] bg-volt lg:block" />
      <div className="relative mx-auto max-w-[1440px] px-4 py-10 lg:px-[120px]">
        <Logo />
        <main id="main" className="mt-14 max-w-[460px]">
          <span className="label inline-block -skew-x-12 bg-volt px-3 py-1.5 text-[12px] text-ink">
            <span className="inline-block skew-x-12">{isSignUp ? 'Free account, by invite' : 'Welcome back'}</span>
          </span>
          <h1 className="display mt-3 text-[64px] uppercase lg:text-[84px]">{isSignUp ? 'Sign up' : 'Sign in'}</h1>
          <p className="mt-3 text-[16px] leading-relaxed text-paper/85">
            Stat pages, popular questions and saved answers need no account. Sign in to ask new questions:
            10 a day, free.
          </p>
          <form onSubmit={submit} className="mt-8 space-y-5" noValidate>
            {isSignUp && (
              <label className="block">
                <span className="label block text-[12px]">Invite code</span>
                <input
                  type="text"
                  autoComplete="off"
                  autoCapitalize="characters"
                  spellCheck={false}
                  required
                  maxLength={64}
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  placeholder="ABCD-EFGH-JKLM"
                  aria-describedby="invite-rule"
                  className="mt-2 h-14 w-full border-2 border-line-strong bg-surface px-4 text-[16px] tracking-widest text-paper uppercase focus:border-volt focus:outline-none"
                />
                <span id="invite-rule" className="mt-1 block text-xs text-muted">
                  Crease is invite-only for now. Each code works for one account.
                </span>
              </label>
            )}
            <label className="block">
              <span className="label block text-[12px]">Email</span>
              <input
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="mt-2 h-14 w-full border-2 border-line-strong bg-surface px-4 text-[16px] text-paper focus:border-volt focus:outline-none"
              />
            </label>
            <label className="block">
              <span className="label block text-[12px]">Password</span>
              <input
                type="password"
                autoComplete={isSignUp ? 'new-password' : 'current-password'}
                required
                minLength={isSignUp ? 8 : undefined}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                aria-describedby={isSignUp ? 'password-rule' : undefined}
                className="mt-2 h-14 w-full border-2 border-line-strong bg-surface px-4 text-[16px] text-paper focus:border-volt focus:outline-none"
              />
              {isSignUp && (
                <span id="password-rule" className="mt-1 block text-xs text-muted">
                  At least 8 characters.
                </span>
              )}
            </label>
            {error && (
              <p role="alert" className="border border-orange p-3 text-sm text-orange">
                {error}
              </p>
            )}
            <button
              type="submit"
              disabled={busy}
              className="display h-14 w-full bg-volt text-[26px] text-ink uppercase disabled:opacity-60"
            >
              {busy ? 'One moment' : isSignUp ? 'Create account' : 'Sign in'}
            </button>
          </form>
          <p className="mt-6 text-sm text-paper/85">
            {isSignUp ? 'Have an account? ' : 'No account yet? '}
            <Link to={(isSignUp ? '/signin' : '/signup') + keepNext} className="font-bold text-volt underline">
              {isSignUp ? 'Sign in' : 'Create one'}
            </Link>
          </p>
          <p className="mt-3 text-xs text-muted">
            Sessions last 30 days. Forgot your password? Ask the person who gave you your invite code: they can have it reset.
          </p>
        </main>
      </div>
    </div>
  )
}
