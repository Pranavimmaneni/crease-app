// App frame: phone top bar + bottom tabs, desktop top nav (docs/design.md, "Layout").
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { useState, type FormEvent } from 'react'
import { useFilters, withFilters } from '../lib/filters'
import { AccountLink, QuotaBar } from './Account'
import { OfflineBanner } from './Offline'

const TABS = [
  { to: '/', label: 'Home', end: true },
  { to: '/players', label: 'Players' },
  { to: '/matchups', label: 'Matchups' },
  { to: '/venues', label: 'Venues' },
]

const ACTIVE_DESKTOP: Record<string, string> = {
  '/players': 'bg-blue',
  '/matchups': 'bg-purple',
  '/venues': 'bg-green',
}

export function Logo() {
  return (
    <Link to="/" aria-label="Crease home" className="inline-block -skew-x-12 bg-white px-3 py-1">
      <span className="display block skew-x-12 text-[22px] text-ink uppercase">Crease</span>
    </Link>
  )
}

function SearchIcon() {
  return (
    <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2.5">
      <circle cx="10.5" cy="10.5" r="6.5" />
      <path d="M15.5 15.5 21 21" />
    </svg>
  )
}

function DesktopSearch() {
  const navigate = useNavigate()
  const [text, setText] = useState('')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (text.trim().length >= 2) navigate(`/players?q=${encodeURIComponent(text.trim())}`)
  }
  return (
    <form onSubmit={submit} role="search" className="flex h-10 w-full max-w-[510px] items-center gap-2 bg-surface px-4">
      <span className="text-muted">
        <SearchIcon />
      </span>
      <input
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="Search any player, team or ground"
        aria-label="Search players, teams and grounds"
        className="w-full bg-transparent text-sm text-paper placeholder:text-muted focus:outline-none"
      />
    </form>
  )
}

export default function Layout() {
  const [filters] = useFilters()
  const { pathname } = useLocation()
  const section = '/' + (pathname.split('/')[1] ?? '')
  return (
    <div className="min-h-screen bg-ink text-paper">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:bg-volt focus:p-2 focus:text-ink">
        Skip to content
      </a>

      {/* Phone and tablet top bar */}
      <header className="flex h-16 items-center justify-between px-4 lg:hidden">
        <Logo />
        <div className="flex items-center gap-1">
          <Link to="/players" aria-label="Search" className="flex h-11 w-11 items-center justify-center text-paper">
            <SearchIcon />
          </Link>
          <AccountLink />
        </div>
      </header>

      {/* Desktop top nav */}
      <header className="hidden h-16 items-center bg-ink lg:flex">
        <div className="mx-auto flex w-full max-w-[1440px] items-center gap-6 px-[76px]">
          <Logo />
          <DesktopSearch />
          <nav aria-label="Main" className="flex items-stretch gap-1">
            {TABS.slice(1).map((tab) => (
              <NavLink
                key={tab.to}
                to={withFilters(tab.to, filters)}
                className={({ isActive }) =>
                  `label flex h-10 -skew-x-6 items-center px-4 text-[13px] ${isActive ? `${ACTIVE_DESKTOP[tab.to]} text-white` : 'text-paper hover:text-volt'}`
                }
              >
                <span className="skew-x-6">{tab.label}</span>
              </NavLink>
            ))}
          </nav>
          <div className="ml-auto">
            <AccountLink desktop />
          </div>
        </div>
      </header>

      <OfflineBanner />
      {(section === '/' || section === '/ask') && <QuotaBar />}

      <main id="main" className="pb-24 lg:pb-16">
        <Outlet />
      </main>

      {/* Phone and tablet bottom tabs */}
      <nav
        aria-label="Main"
        className="fixed inset-x-0 bottom-0 z-40 grid h-[76px] grid-cols-4 border-t border-line bg-ink pb-[env(safe-area-inset-bottom)] lg:hidden"
      >
        {TABS.map((tab) => {
          const active = tab.end ? section === '/' : section === tab.to
          return (
            <NavLink
              key={tab.to}
              to={withFilters(tab.to, filters)}
              aria-current={active ? 'page' : undefined}
              className={`label relative flex items-center justify-center text-[11px] ${active ? 'text-white' : 'text-muted'}`}
            >
              {active && <span className="absolute inset-x-0 top-0 h-[3px] bg-blue" />}
              {tab.label}
            </NavLink>
          )
        })}
      </nav>
    </div>
  )
}
