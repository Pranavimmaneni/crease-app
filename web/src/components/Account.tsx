// Account bits in the frame: the avatar or "Sign in" link, and the role and quota bar (spec v2 section 2).
import { Link, useLocation } from 'react-router-dom'
import { useAuth } from '../lib/auth'

export function AccountLink({ desktop = false, rail = false }: { desktop?: boolean; rail?: boolean }) {
  const { user, ready } = useAuth()
  const { pathname, search } = useLocation()
  if (!ready) return <span className="h-11 w-11" />
  if (!user) {
    const back = pathname.startsWith('/signin') ? '' : `?next=${encodeURIComponent(pathname + search)}`
    return (
      <Link
        to={`/signin${back}`}
        className={
          rail
            ? 'flex h-11 w-16 items-center justify-center rounded-btn bg-soft text-[11px] font-bold text-fg hover:bg-line'
            : 'flex h-11 items-center whitespace-nowrap rounded-btn px-3 text-[14px] font-bold text-fg hover:text-volt'
        }
      >
        Sign in
      </Link>
    )
  }
  return (
    <Link to="/account" aria-label="My account" className="flex h-11 items-center gap-3 text-fg hover:text-volt">
      {desktop && <span className="whitespace-nowrap text-[14px] font-bold">My account</span>}
      <span className="flex h-10 w-10 items-center justify-center rounded-[10px] bg-accent-bg text-[15px] font-black text-accent-text uppercase">
        {user.email.slice(0, 2)}
      </span>
    </Link>
  )
}

/** "Signed in ▮▮▮▯▯▯▯▯▯▯ 7 of 10 new questions left today". Shown on Home and Ask. */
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
    <div className="mx-auto w-full max-w-[1384px] px-4 pt-1 lg:px-8">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 rounded-[10px] border border-line bg-soft px-4 py-2 text-[13px]">
        <span className="label text-[10px] text-muted">{role}</span>
        {shown > 0 && (
          <span className="order-last flex w-full gap-1 lg:order-none lg:w-auto" aria-hidden="true">
            {segments.map((used, i) => (
              <span key={i} className={`h-[6px] max-w-6 flex-1 rounded-full lg:w-6 lg:flex-none ${used ? 'bg-blue' : 'bg-line-strong'}`} />
            ))}
          </span>
        )}
        <span className="ml-auto font-bold lg:ml-0" role="status">
          {limit === null ? `No daily quota · ${quota.used} new ${quota.used === 1 ? 'question' : 'questions'} today` : `${quota.left} of ${limit} new questions left today`}
        </span>
        <span className="hidden text-muted lg:inline">Popular and saved questions don't count.</span>
      </div>
    </div>
  )
}
