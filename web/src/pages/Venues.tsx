// Venues tab: venues grouped by competition (PRD "Navigation").
// Look: design spec v2, section 6 (03_players layout: page title, filters, cards).
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { query, useApi, type Comp, type VenueListItem } from '../lib/api'
import { COMPS, useFilters, withFilters } from '../lib/filters'
import { seasons } from '../lib/format'
import { Empty, ErrorBox, FilterBar, Loading, Page, SectionTitle } from '../components/ui'
import { GREEN_TEXT } from './Player'

interface Group {
  comp: string
  comp_name: string
  venues: VenueListItem[]
}

const TOP = 12 // grounds shown per competition before "Show all" (user review 9 Dec: 334 grounds on one page)

function matches(v: VenueListItem, q: string) {
  return [v.name, v.city, v.country].some((x) => x?.toLowerCase().includes(q))
}

export default function Venues() {
  const [filters] = useFilters()
  const list = useApi<{ competitions: Group[] }>(`/api/venues${query(filters)}`)
  const [search, setSearch] = useState('')
  const [open, setOpen] = useState<Record<string, boolean>>({})
  const q = search.trim().toLowerCase()
  const groups = (list.data?.competitions ?? [])
    .map((g) => ({ ...g, venues: q ? g.venues.filter((v) => matches(v, q)) : g.venues }))
    .filter((g) => g.venues.length > 0)
  return (
    <Page className="py-5 lg:py-8">
      <h1 className="display text-[34px] uppercase lg:text-[52px]">Venues</h1>
      <div className="mt-3">
        <FilterBar />
      </div>
      <label htmlFor="venue-search" className="mt-4 block max-w-[420px]">
        <span className="label text-[10px] text-muted">Find a ground</span>
        <input
          id="venue-search"
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Name, city or country"
          className="field mt-1 w-full"
        />
      </label>
      {q && list.data && groups.length === 0 && (
        <div className="mt-6">
          <Empty>No ground matches "{search.trim()}".</Empty>
        </div>
      )}
      {list.error && <ErrorBox message={list.error} />}
      {list.loading && !list.data && <Loading />}
      {list.data?.competitions.length === 0 && (
        <div className="mt-6">
          <Empty>No matches under this filter.</Empty>
        </div>
      )}
      {groups.map((group) => {
        const all = !!q || open[group.comp] || group.venues.length <= TOP
        return (
        <section key={group.comp}>
          <SectionTitle note={`${group.venues.length} grounds`}>
            {COMPS.find((c) => c.comp === group.comp)?.label ?? group.comp}
          </SectionTitle>
          <ul className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3 lg:gap-3.5">
            {(all ? group.venues : group.venues.slice(0, TOP)).map((v) => (
              <li key={v.venue_id}>
                <Link
                  to={withFilters(`/venues/${v.venue_id}`, { ...filters, comp: filters.comp ?? (group.comp as Comp) })}
                  className="card flex min-h-16 items-center justify-between gap-3 px-4 py-3 hover:bg-soft lg:px-[18px]"
                >
                  <span>
                    <span className="block font-semibold">{v.name}</span>
                    <span className="text-xs text-muted">
                      {[v.city, v.country].filter(Boolean).join(', ')} · {seasons(v.first_season, v.last_season)}
                    </span>
                  </span>
                  <span className="text-right">
                    <span className={`display block text-[26px] ${GREEN_TEXT}`}>{v.matches}</span>
                    <span className="text-[12px] text-muted">matches</span>
                  </span>
                </Link>
              </li>
            ))}
          </ul>
          {!all && (
            <button
              onClick={() => setOpen((o) => ({ ...o, [group.comp]: true }))}
              className="btn btn-secondary mt-3"
            >
              Show all {group.venues.length}
            </button>
          )}
        </section>
        )
      })}
    </Page>
  )
}
