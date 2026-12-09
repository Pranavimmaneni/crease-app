// App frame (design spec v2, section 2): desktop left rail + top bar with search; phone top bar + 5 bottom tabs.
// One nav list for both sizes. The phone shows 5 tabs; the More page lists the rest.
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { useState, type FormEvent } from 'react'
import { useApi } from '../lib/api'
import { useFilters, withFilters } from '../lib/filters'
import { num } from '../lib/format'
import { AccountLink, QuotaBar } from './Account'
import { ICONS, type IconName } from './icons'
import { OfflineBanner } from './Offline'

interface NavItem {
  to: string
  label: string
  icon: IconName
  /** The accessible name when the short label is not the page name ("Plan" is the Game plan page). */
  name?: string
  end?: boolean
}

// Desktop rail: every section.
const RAIL: NavItem[] = [
  { to: '/', label: 'Home', icon: 'home', end: true },
  { to: '/ask', label: 'Ask', icon: 'ask' },
  { to: '/players', label: 'Players', icon: 'players' },
  { to: '/matchups', label: 'Matchups', icon: 'matchups' },
  { to: '/venues', label: 'Venues', icon: 'venues' },
  { to: '/auction', label: 'Auction', icon: 'auction' },
  { to: '/fantasy', label: 'Fantasy', icon: 'fantasy' },
  { to: '/gameplan', label: 'Plan', icon: 'plan', name: 'Game plan' },
  { to: '/fixtures', label: 'Fixtures', icon: 'fixtures' },
]
// Phone: 5 bottom tabs.
const TABS: NavItem[] = [
  { to: '/', label: 'Home', icon: 'home', end: true },
  { to: '/players', label: 'Players', icon: 'players' },
  { to: '/ask', label: 'Ask', icon: 'ask' },
  { to: '/auction', label: 'Auction', icon: 'auction' },
  { to: '/more', label: 'More', icon: 'more' },
]
// Sections that the More tab covers on a phone.
const MORE = ['/more', '/matchups', '/venues', '/gameplan', '/fantasy', '/fixtures', '/about', '/account']

/** Volt tile with 3 bars, and the word in the display style. */
export function Logo({ word = true }: { word?: boolean }) {
  return (
    <Link to="/" aria-label="Crease home" className="inline-flex items-center gap-2">
      <span aria-hidden="true" className="flex h-8 w-8 items-end justify-center gap-[3px] rounded-[9px] bg-volt pb-[8px]">
        <span className="h-[12px] w-[3px] rounded-sm bg-ink" />
        <span className="h-[16px] w-[3px] rounded-sm bg-ink" />
        <span className="h-[10px] w-[3px] rounded-sm bg-ink" />
      </span>
      {word && <span className="display text-[24px] uppercase">Crease</span>}
    </Link>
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
    <form
      onSubmit={submit}
      role="search"
      className="flex h-12 w-full max-w-[440px] items-center gap-3 rounded-[10px] border border-line bg-card px-4"
    >
      <span className="text-muted">{ICONS.search}</span>
      <input
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="Search a player, team or ground"
        aria-label="Search players, teams and grounds"
        className="w-full bg-transparent text-[15px] text-fg placeholder:text-muted focus:outline-none"
      />
    </form>
  )
}

interface DataMeta {
  data?: { pages: { matches: number; last_date: string }; ask: { matches: number; last_date: string } | null }
}

/** Scope chip in the desktop top bar. /api/meta gives the match count; it has no ball count and no auction date,
 *  so those 2 chips of the spec are not shown (spec v2 section 11: real values or no chip). */
function ScopeChips() {
  const d = useApi<DataMeta>('/api/meta').data?.data
  if (!d) return null
  const all = d.ask ?? d.pages
  return (
    <div className="ml-auto flex items-center gap-2">
      <span className="pill border-line bg-card font-semibold text-muted">
        <b className="mr-1 text-fg">{num(all.matches)}</b> matches
      </span>
    </div>
  )
}

const STAT_PAGES = ['/', '/players', '/matchups', '/venues']

/** The stat pages and Ask read two copies of the data, so their totals can differ. */
function DataNote() {
  const d = useApi<DataMeta>('/api/meta').data?.data
  if (!d) return null
  return (
    <p className="text-[12px] text-muted">
      Stat pages use {num(d.pages.matches)} matches, up to {d.pages.last_date}.
      {d.ask && d.ask.matches !== d.pages.matches && ` Ask and Game plan use ${num(d.ask.matches)} matches, up to ${d.ask.last_date}, so a total can differ.`}
    </p>
  )
}

export default function Layout() {
  const [filters] = useFilters()
  const { pathname } = useLocation()
  const section = '/' + (pathname.split('/')[1] ?? '')
  return (
    <div className="min-h-screen bg-bg text-fg lg:pl-[84px]">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:rounded-btn focus:bg-volt focus:p-2 focus:text-ink">
        Skip to content
      </a>

      {/* Desktop left rail */}
      <aside className="fixed inset-y-0 left-0 z-40 hidden w-[84px] flex-col items-center border-r border-line bg-card py-5 lg:flex">
        <div className="mb-4">
          <Logo word={false} />
        </div>
        <nav aria-label="Main" className="flex flex-col items-center gap-1.5">
          {RAIL.map((item) => {
            const active = item.end ? section === '/' : section === item.to
            return (
              <NavLink
                key={item.to}
                to={withFilters(item.to, filters)}
                aria-label={item.name}
                aria-current={active ? 'page' : undefined}
                className={`flex h-[54px] w-16 flex-col items-center justify-center gap-0.5 rounded-btn text-[10px] font-semibold transition-colors ${
                  active ? 'bg-volt text-ink' : 'text-muted hover:bg-soft hover:text-fg'
                }`}
              >
                {ICONS[item.icon]}
                <span>{item.label}</span>
              </NavLink>
            )
          })}
        </nav>
        <div className="mt-auto">
          <AccountLink rail />
        </div>
      </aside>

      {/* Phone and tablet top bar */}
      <header className="flex h-16 items-center justify-between px-4 lg:hidden">
        <Logo />
        <div className="flex items-center gap-2">
          <Link
            to="/players"
            aria-label="Search"
            className="flex h-11 w-11 items-center justify-center rounded-btn border border-line bg-card text-fg"
          >
            {ICONS.search}
          </Link>
          <AccountLink />
        </div>
      </header>

      {/* Desktop top bar */}
      <header className="mx-auto hidden w-full max-w-[1384px] items-center gap-4 px-8 pt-[22px] pb-2 lg:flex">
        <DesktopSearch />
        <ScopeChips />
      </header>

      <OfflineBanner />
      {(section === '/' || section === '/ask') && <QuotaBar />}

      <main id="main" className="pb-28 lg:pb-16">
        <Outlet />
        <footer className="mx-auto mt-12 flex w-full max-w-[1384px] flex-col gap-2 px-4 lg:px-8">
          {STAT_PAGES.includes(section) && <DataNote />}
          <p className="flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-muted">
            <Link to="/about" className="hover:text-fg">About, sources and licences</Link>
            <Link to="/fixtures" className="hover:text-fg">Fixtures</Link>
            <Link to="/gameplan" className="hover:text-fg">Game plan</Link>
          </p>
        </footer>
      </main>

      {/* Phone and tablet bottom tabs */}
      <nav
        aria-label="Main"
        className="fixed inset-x-0 bottom-0 z-40 grid h-[76px] grid-cols-5 border-t border-line bg-card pb-[env(safe-area-inset-bottom)] lg:hidden"
      >
        {TABS.map((tab) => {
          const active = tab.end ? section === '/' : tab.to === '/more' ? MORE.includes(section) : section === tab.to
          return (
            <NavLink
              key={tab.to}
              to={withFilters(tab.to, filters)}
              aria-current={active ? 'page' : undefined}
              className={`flex flex-col items-center justify-center gap-1 text-[11px] font-semibold ${active ? 'text-mark' : 'text-muted'}`}
            >
              {ICONS[tab.icon]}
              {tab.label}
            </NavLink>
          )
        })}
      </nav>
    </div>
  )
}
