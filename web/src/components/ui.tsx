// Shared building blocks in the Crease "Spotlight" look (design spec v2, section 3): cards with soft corners and a
// soft shadow, one gradient hero for each screen, pills for chips and filters, a flat volt main button.
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { query, useApi, type CompMeta, type Filters, type SearchResult } from '../lib/api'
import { COMPS, useFilters, withFilters } from '../lib/filters'
import { seasons } from '../lib/format'

/** The content column: 1320 px max, 16 px sides on a phone, 32 px on a desktop. */
export function Page({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <div className={`mx-auto w-full max-w-[1384px] px-4 lg:px-8 ${className}`}>{children}</div>
}

const HERO_BG = { blue: '', purple: 'hero-violet', violet: 'hero-violet', green: 'hero-green', ink: 'hero-soft' } as const

/** The one gradient block on a screen. Text inside uses the dark values in both themes (class "dark"). */
export function Hero({
  color = 'blue',
  children,
  className = '',
}: {
  color?: keyof typeof HERO_BG
  children: ReactNode
  className?: string
}) {
  return (
    <section className={`hero ${color === 'ink' ? '' : 'dark'} ${HERO_BG[color]} ${className}`}>
      {color !== 'ink' && (
        <svg aria-hidden="true" className="pointer-events-none absolute -top-24 -right-24 h-[420px] w-[420px] opacity-[0.12]" viewBox="0 0 420 420" fill="none" stroke="#fff">
          {[60, 100, 140, 180, 205].map((r) => (
            <circle key={r} cx="210" cy="210" r={r} strokeWidth="1.2" />
          ))}
        </svg>
      )}
      <div className="relative z-10">{children}</div>
    </section>
  )
}

const TAG = {
  volt: 'bg-volt text-ink',
  green: 'bg-green text-white',
  glass: 'bg-white/15 text-white',
  soft: 'bg-soft text-fg',
} as const

/** A pill with a short word: "India. Right-hand bat", "TBC". */
export function Tag({ children, tone = 'volt' }: { children: ReactNode; tone?: keyof typeof TAG }) {
  return <span className={`inline-flex items-center rounded-full px-3 py-1 text-[12px] font-bold ${TAG[tone]}`}>{children}</span>
}

export function BigName({ name }: { name: string }) {
  return <h1 className="display text-[44px] break-words uppercase sm:text-[60px] lg:text-[72px]">{name}</h1>
}

/** A row of display numbers with a small label below each one, and a 1 px line between them. Wraps on a phone. */
export function StatStrip({ items }: { items: { value: string; label: string; accent?: boolean }[] }) {
  return (
    <dl className="flex flex-wrap gap-x-5 gap-y-4 lg:gap-x-7">
      {items.map((item) => (
        <div key={item.label} className="flex flex-col-reverse border-r border-line pr-5 last:border-r-0 lg:pr-7">
          <dt className="mt-1 text-[13px] text-muted">{item.label}</dt>
          <dd className={`display text-[34px] lg:text-[52px] ${item.accent ? 'text-volt' : 'text-fg'}`}>{item.value}</dd>
        </div>
      ))}
    </dl>
  )
}

/** Card title: small wide caps, with an optional note on the right. */
export function SectionTitle({ children, note }: { children: ReactNode; note?: ReactNode }) {
  return (
    <div className="mt-8 mb-3 flex flex-wrap items-baseline justify-between gap-2">
      <h2 className="label text-[12px]">{children}</h2>
      {note && <p className="text-[13px] text-muted">{note}</p>}
    </div>
  )
}

const TILE_BG = {
  blue: 'bg-blue text-white border-transparent',
  volt: 'bg-volt text-ink border-transparent',
  purple: 'bg-purple text-white border-transparent',
  green: 'bg-green text-white border-transparent',
  red: 'bg-red text-white border-transparent',
  ink: 'bg-card text-fg border-line',
  surface: 'bg-card text-fg border-line',
} as const

/** A card with a small label, a big number and one line of text. */
export function Tile({
  tone = 'surface',
  kicker,
  value,
  line,
  sub,
  className = '',
  compact = false,
}: {
  tone?: keyof typeof TILE_BG
  kicker: ReactNode
  value: string
  line?: ReactNode
  sub?: ReactNode
  className?: string
  /** Three tiles in a row on a phone: smaller numbers there. */
  compact?: boolean
}) {
  const box = compact ? 'min-h-[96px] p-3 lg:min-h-[160px] lg:p-[22px]' : 'min-h-[150px] p-[18px] lg:p-[22px]'
  const big = compact ? 'text-[30px] sm:text-[40px] lg:text-[56px]' : 'text-[48px] lg:text-[56px]'
  return (
    <div className={`flex flex-col rounded-card border shadow-[var(--shadow-card)] ${box} ${TILE_BG[tone]} ${className}`}>
      <p className={`label ${compact ? 'order-2 mt-1 text-[9px] lg:order-none lg:mt-0 lg:text-[11px]' : 'text-[11px]'}`}>{kicker}</p>
      <p className={`display lg:mt-3 ${compact ? '' : 'mt-3'} ${big}`}>{value}</p>
      {line && <p className="mt-2 text-[14px] font-semibold">{line}</p>}
      {sub && <p className={`mt-auto pt-3 text-[13px] opacity-80 ${compact ? 'order-3 hidden lg:block' : ''}`}>{sub}</p>}
    </div>
  )
}

/** No data: say so. Never a zero in place of "no data". */
export function Empty({ children }: { children: ReactNode }) {
  return (
    <div role="status" className="card p-6 text-center text-sm text-muted">
      {children}
    </div>
  )
}

/** Skeleton blocks in the card shape. The label is for screen readers. */
export function Loading({ label = 'Loading' }: { label?: string }) {
  return (
    <div role="status" aria-busy="true" className="flex flex-col gap-3 py-4">
      <span className="sr-only">{label}…</span>
      <div aria-hidden="true" className="h-24 animate-pulse rounded-card bg-soft" />
      <div aria-hidden="true" className="grid grid-cols-3 gap-3">
        <div className="h-16 animate-pulse rounded-card bg-soft" />
        <div className="h-16 animate-pulse rounded-card bg-soft" />
        <div className="h-16 animate-pulse rounded-card bg-soft" />
      </div>
      <p aria-hidden="true" className="text-center text-[13px] text-muted">{label}…</p>
    </div>
  )
}

export function ErrorBox({ message }: { message: string }) {
  const offline = typeof navigator !== 'undefined' && !navigator.onLine
  const missing = message === 'Not found'
  return (
    <div role="alert" className="card my-6 border-l-4 border-l-red p-4 text-sm text-fg">
      {offline
        ? "You're offline, and this page was not saved on this phone yet. Connect and try again."
        : missing
          ? 'This is not in Crease. Check the link, or search for the name.'
        : `Could not load this (${message}). The server may be waking up: wait a minute, then reload.`}
    </div>
  )
}

/** Text tabs with a 3 px underline (volt on dark, blue on light). */
export function SubTabs<T extends string>({
  tabs,
  active,
  onChange,
}: {
  tabs: { id: T; label: string }[]
  active: T
  onChange: (id: T) => void
}) {
  return (
    <div role="tablist" className="scroll-x flex gap-6 border-b border-line">
      {tabs.map((tab) => (
        <button
          key={tab.id}
          role="tab"
          aria-selected={active === tab.id}
          onClick={() => onChange(tab.id)}
          className={`min-h-11 shrink-0 border-b-[3px] pb-1 text-[15px] font-bold ${
            active === tab.id ? 'border-mark text-fg' : 'border-transparent text-muted hover:text-fg'
          }`}
        >
          {tab.label}
        </button>
      ))}
    </div>
  )
}

/** Competition pills and a season range. Season bounds come from the data (/api/meta).
 *  `light` is the old name for "on a light block"; on a hero the pills are white. */
export function FilterBar({ light = false }: { light?: boolean }) {
  const [filters, setFilters] = useFilters()
  const meta = useApi<{ competitions: CompMeta[] }>('/api/meta')
  const comps = meta.data?.competitions ?? []
  const bounds = filters.comp ? comps.filter((c) => c.comp === filters.comp) : comps
  const first = Math.min(...bounds.map((c) => c.first_season))
  const last = Math.max(...bounds.map((c) => c.last_season))
  const years = Number.isFinite(first) ? Array.from({ length: last - first + 1 }, (_, i) => first + i) : []
  const select = `h-11 rounded-full border-[1.5px] border-line-strong bg-transparent px-3 text-[13px] font-bold ${light ? 'text-ink' : 'text-fg'}`
  const setComp = (comp: Filters['comp']) => {
    const inRange = (y?: number) => (y && comps.some((c) => c.comp === comp && y >= c.first_season && y <= c.last_season) ? y : undefined)
    setFilters({ comp, from: comp ? inRange(filters.from) : filters.from, to: comp ? inRange(filters.to) : filters.to })
  }
  return (
    <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
      <div className="scroll-x scroll-fade -mx-4 flex gap-2 px-4 lg:mx-0 lg:px-0" role="group" aria-label="Competition">
        {COMPS.map((c) => (
          <button
            key={c.label}
            onClick={() => setComp(c.comp)}
            aria-pressed={filters.comp === c.comp}
            className="pill min-h-11 shrink-0"
          >
            {c.label}
          </button>
        ))}
      </div>
      <div className="flex items-center gap-2">
        <label className="sr-only" htmlFor="season-from">From season</label>
        <select
          id="season-from"
          className={select}
          value={filters.from ?? ''}
          onChange={(e) => setFilters({ ...filters, from: Number(e.target.value) || undefined })}
        >
          <option value="">All seasons</option>
          {years.map((y) => (
            <option key={y} value={y} disabled={!!filters.to && y > filters.to}>
              {y}
            </option>
          ))}
        </select>
        <span className="text-[13px] text-muted">to</span>
        <label className="sr-only" htmlFor="season-to">To season</label>
        <select
          id="season-to"
          className={select}
          value={filters.to ?? ''}
          onChange={(e) => setFilters({ ...filters, to: Number(e.target.value) || undefined })}
        >
          <option value="">Latest</option>
          {years.map((y) => (
            <option key={y} value={y} disabled={!!filters.from && y < filters.from}>
              {y}
            </option>
          ))}
        </select>
      </div>
    </div>
  )
}

/** Search box with a result list. Same-name players show team and years. */
export function PlayerSearch({
  initial = '',
  autoFocus = false,
  onPick,
  placeholder = 'Search a player, team or ground',
  playersOnly = false,
}: {
  initial?: string
  autoFocus?: boolean
  onPick?: (playerId: number) => void
  placeholder?: string
  playersOnly?: boolean
}) {
  const [filters] = useFilters()
  const [text, setText] = useState(initial)
  const [q, setQ] = useState(initial)
  const timer = useRef<number | undefined>(undefined)
  useEffect(() => {
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setQ(text.trim()), 200)
    return () => window.clearTimeout(timer.current)
  }, [text])
  const result = useApi<SearchResult>(q.length >= 2 ? `/api/search${query({}, { q })}` : null)
  const data = q.length >= 2 ? result.data : undefined
  const row = 'flex min-h-12 items-center justify-between gap-3 px-4 py-2 text-left hover:bg-soft'
  return (
    <div>
      <input
        type="search"
        value={text}
        autoFocus={autoFocus}
        onChange={(e) => setText(e.target.value)}
        placeholder={placeholder}
        aria-label={placeholder}
        className="field h-12 text-[16px] focus:outline-none"
      />
      {data && (
        <ul className="card mt-2 flex flex-col divide-y divide-line overflow-hidden" aria-label="Search results">
          {data.players.map((p) => {
            const body = (
              <>
                <span>
                  <span className="font-semibold">{p.full_name}</span>
                  {p.alias && <span className="ml-2 text-xs text-accent-text">“{p.alias}”</span>}
                </span>
                <span className="text-right text-xs text-muted">
                  {p.main_team} · {seasons(p.first_season, p.last_season)}
                </span>
              </>
            )
            return (
              <li key={p.player_id}>
                {onPick ? (
                  <button className={`${row} w-full`} onClick={() => onPick(p.player_id)}>
                    {body}
                  </button>
                ) : (
                  <Link className={row} to={withFilters(`/players/${p.player_id}`, filters)}>
                    {body}
                  </Link>
                )}
              </li>
            )
          })}
          {!playersOnly &&
            data.venues.map((v) => (
              <li key={`v${v.venue_id}`}>
                <Link className={row} to={withFilters(`/venues/${v.venue_id}`, filters)}>
                  <span className="font-semibold">{v.name}</span>
                  <span className="text-xs text-muted">Ground · {v.city ?? ''} · {v.matches} matches</span>
                </Link>
              </li>
            ))}
          {!playersOnly &&
            data.teams.map((t) => (
              <li key={`t${t.team_id}`} className={row}>
                <span className="font-semibold">{t.name}</span>
                <span className="text-xs text-muted">Team · ask about it on the Ask page</span>
              </li>
            ))}
          {data.players.length + (playersOnly ? 0 : data.venues.length + data.teams.length) === 0 && (
            <li className="p-4 text-center text-sm text-muted">No match for “{q}”. Try a surname or a nickname like SKY.</li>
          )}
        </ul>
      )}
    </div>
  )
}
