// Account bits in the frame: the avatar or "Sign in" link, and the quota bar (F8, mockups PhoneAskUser and DesktopAskUser).
import { Link, useLocation } from 'react-router-dom'
import { useAuth } from '../lib/auth'

export function AccountLink({ desktop = false }: { desktop?: boolean }) {
  const { user, ready } = useAuth()
  const { pathname, search } = useLocation()
  if (!ready) return <span className="h-11 w-11" />
  if (!user) {
    const back = pathname.startsWith('/signin') ? '' : `?next=${encodeURIComponent(pathname + search)}`
    return (
      <Link to={`/signin${back}`} className="label flex h-11 items-center whitespace-nowrap px-2 text-[12px] text-paper hover:text-volt">
        Sign in
      </Link>
    )
  }
  return (
    <Link to="/account" aria-label="My account" className="flex h-11 items-center gap-3 text-paper hover:text-volt">
      {desktop && <span className="label whitespace-nowrap text-[13px]">My account</span>}
      <span className="flex h-9 w-9 items-center justify-center rounded-full bg-volt text-[15px] font-black text-ink uppercase">
        {user.email[0]}
      </span>
    </Link>
  )
}

/** "SIGNED IN ▮▮▮▯▯▯▯▯▯▯ 7 of 10 new questions left today". Shown on Home and Ask. */
export function QuotaBar() {
  const { user, quota } = useAuth()
  if (!user || !quota) return null
  const limit = quota.limit
  // Long quotas (Analyst: 50) are drawn as 10 segments.
  const shown = limit === null ? 0 : Math.min(limit, 10)
  const usedShown = limit ? Math.round((quota.used / limit) * shown) : 0
  const segments = Array.from({ length: shown }, (_, i) => i < usedShown)
  const role = user.role === 'admin' ? 'Admin' : user.role === 'analyst' ? 'Analyst' : 'Signed in'
  return (
    <div className="bg-volt text-ink">
      <div className="mx-auto flex w-full max-w-[1440px] flex-wrap items-center gap-x-6 gap-y-2 px-4 py-2.5 lg:px-[120px]">
        <span className="label text-[11px]">{role}</span>
        {shown > 0 && (
          <span className="order-last flex w-full gap-1 lg:order-none lg:w-auto" aria-hidden="true">
            {segments.map((used, i) => (
              <span key={i} className={`h-[6px] flex-1 max-w-6 lg:w-6 lg:flex-none ${used ? 'bg-ink' : 'bg-ink/20'}`} />
            ))}
          </span>
        )}
        <span className="ml-auto text-[13px] font-bold lg:ml-0" role="status">
          {limit === null ? `No daily quota · ${quota.used} new ${quota.used === 1 ? 'question' : 'questions'} today` : `${quota.left} of ${limit} new questions left today`}
        </span>
        <span className="hidden text-[13px] lg:inline">Popular and saved questions don't count.</span>
      </div>
    </div>
  )
}
