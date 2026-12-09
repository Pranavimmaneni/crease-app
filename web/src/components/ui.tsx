// Shared building blocks in the Crease look: square corners, no shadows, no gradients.
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { query, useApi, type CompMeta, type Filters, type SearchResult } from '../lib/api'
import { COMPS, useFilters, withFilters } from '../lib/filters'
import { seasons } from '../lib/format'

export function Page({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <div className={`mx-auto w-full max-w-[1440px] px-4 lg:px-[120px] ${className}`}>{children}</div>
}

const HERO_BG = { blue: 'bg-blue', purple: 'bg-purple', green: 'bg-green', ink: 'bg-ink' } as const

/** Color block with the cut corner and the skewed volt stripe on the right. */
export function Hero({ color = 'blue', children }: { color?: keyof typeof HERO_BG; children: ReactNode }) {
  return (
    <section className={`hero-cut relative overflow-hidden ${HERO_BG[color]}`}>
      <div
        aria-hidden="true"
        className="absolute top-0 -right-6 h-full w-14 -skew-x-[14deg] bg-volt sm:right-10 sm:w-20 lg:right-24 lg:w-28"
      />
      <div className="relative z-10 pr-16 sm:pr-40">{children}</div>
    </section>
  )
}

export function Tag({ children, tone = 'volt' }: { children: ReactNode; tone?: 'volt' | 'green' }) {
  const bg = tone === 'volt' ? 'bg-volt text-ink' : 'bg-green text-white'
  return <span className={`label inline-block -skew-x-12 px-3 py-1 ${bg}`}><span className="inline-block skew-x-12">{children}</span></span>
}

export function BigName({ name }: { name: string }) {
  return <h1 className="display text-[52px] break-words uppercase sm:text-[80px] lg:text-[120px]">{name}</h1>
}

export function StatStrip({ items }: { items: { value: string; label: string; accent?: boolean }[] }) {
  return (
    <dl className="scroll-x scroll-fade flex border-y border-line bg-ink">
      {items.map((item) => (
        <div key={item.label} className="flex shrink-0 items-baseline gap-2 border-r-2 border-blue px-4 py-3 last:border-r-0 lg:px-6 lg:py-4">
          <dd className={`display text-[30px] lg:text-[44px] ${item.accent ? 'text-volt' : 'text-white'}`}>{item.value}</dd>
          <dt className="label text-[10px] text-muted lg:text-paper">{item.label}</dt>
        </div>
      ))}
    </dl>
  )
}

export function SectionTitle({ children, note }: { children: ReactNode; note?: ReactNode }) {
  return (
    <div className="mt-8 mb-3 flex flex-wrap items-end justify-between gap-2">
      <h2 className="display text-[26px] uppercase lg:text-[40px]">{children}</h2>
      {note && <p className="text-xs text-muted">{note}</p>}
    </div>
  )
}

const TILE_BG = {
  blue: 'bg-blue text-white',
  volt: 'bg-volt text-ink',
  purple: 'bg-purple text-white',
  green: 'bg-green text-white',
  red: 'bg-red text-white',
  ink: 'bg-ink text-white border border-line',
  surface: 'bg-surface text-white',
} as const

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
  const box = compact ? 'min-h-[96px] p-3 lg:min-h-[220px] lg:p-5' : 'min-h-[180px] p-5 lg:min-h-[220px]'
  const big = compact ? 'text-[30px] sm:text-[44px] lg:text-[84px]' : 'text-[64px] lg:text-[84px]'
  return (
    <div className={`flex flex-col ${box} ${TILE_BG[tone]} ${className}`}>
      <p className={`label ${compact ? 'order-2 mt-1 text-[9px] lg:order-none lg:mt-0 lg:text-[11px]' : 'text-[11px]'}`}>{kicker}</p>
      <p className={`display lg:mt-3 ${compact ? '' : 'mt-3'} ${big}`}>{value}</p>
      {line && <p className="mt-2 text-[15px] font-semibold">{line}</p>}
      {sub && <p className={`mt-auto pt-3 text-[13px] opacity-80 ${compact ? 'order-3 hidden lg:block' : ''}`}>{sub}</p>}
    </div>
  )
}

export function Empty({ children }: { children: ReactNode }) {
  return (
    <div role="status" className="border border-dashed border-line-strong p-6 text-center text-sm text-muted">
      {children}
    </div>
  )
}

export function Loading({ label = 'Loading' }: { label?: string }) {
  return (
    <div role="status" aria-busy="true" className="py-10 text-center text-sm text-muted">
      {label}…
    </div>
  )
}

export function ErrorBox({ message }: { message: string }) {
  const offline = typeof navigator !== 'undefined' && !navigator.onLine
  const missing = message === 'Not found'
  return (
    <div role="alert" className="my-6 border border-orange p-4 text-sm text-orange">
      {offline
        ? "You're offline, and this page was not saved on this phone yet. Connect and try again."
        : missing
          ? 'This is not in Crease. Check the link, or search for the name.'
        : `Could not load this (${message}). The server may be waking up: wait a minute, then reload.`}
    </div>
  )
}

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
          className={`display min-h-11 shrink-0 border-b-[3px] pb-1 text-[20px] uppercase lg:text-[24px] ${
            active === tab.id ? 'border-volt text-white' : 'border-transparent text-muted'
          }`}
        >
          {tab.label}
        </button>
      ))}
    </div>
  )
}

/** Competition chips and a season range. Season bounds come from the data (/api/meta). */
export function FilterBar({ light = false }: { light?: boolean }) {
  const [filters, setFilters] = useFilters()
  const meta = useApi<{ competitions: CompMeta[] }>('/api/meta')
  const comps = meta.data?.competitions ?? []
  const bounds = filters.comp ? comps.filter((c) => c.comp === filters.comp) : comps
  const first = Math.min(...bounds.map((c) => c.first_season))
  const last = Math.max(...bounds.map((c) => c.last_season))
  const years = Number.isFinite(first) ? Array.from({ length: last - first + 1 }, (_, i) => first + i) : []
  const chip = (active: boolean) =>
    active ? 'bg-volt text-ink border-volt' : light ? 'border-ink text-ink' : 'border-line-strong text-paper'
  const select = `h-11 border bg-transparent px-2 text-sm ${light ? 'border-ink text-ink' : 'border-line-strong text-paper'}`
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
            className={`label h-11 shrink-0 border px-3 text-[11px] ${chip(filters.comp === c.comp)}`}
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
        <span className={light ? 'text-ink' : 'text-muted'}>to</span>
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
  const row = 'flex min-h-12 items-center justify-between gap-3 bg-surface px-4 py-2 text-left hover:bg-line'
  return (
    <div>
      <input
        type="search"
        value={text}
        autoFocus={autoFocus}
        onChange={(e) => setText(e.target.value)}
        placeholder={placeholder}
        aria-label={placeholder}
        className="h-12 w-full bg-white px-4 text-[15px] text-ink placeholder:text-[#6b7280] focus:outline-none"
      />
      {data && (
        <ul className="mt-2 flex flex-col gap-1" aria-label="Search results">
          {data.players.map((p) => {
            const body = (
              <>
                <span>
                  <span className="font-semibold">{p.full_name}</span>
                  {p.alias && <span className="ml-2 text-xs text-volt">“{p.alias}”</span>}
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
            <li>
              <Empty>No match for “{q}”. Try a surname or a nickname like SKY.</Empty>
            </li>
          )}
        </ul>
      )}
    </div>
  )
}
