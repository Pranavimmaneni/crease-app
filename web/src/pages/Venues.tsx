// Venues tab: venues grouped by competition (PRD "Navigation").
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { query, useApi, type Comp, type VenueListItem } from '../lib/api'
import { COMPS, useFilters, withFilters } from '../lib/filters'
import { seasons } from '../lib/format'
import { Empty, ErrorBox, FilterBar, Loading, Page, SectionTitle } from '../components/ui'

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
    <Page className="py-4 lg:py-10">
      <h1 className="display text-[44px] uppercase lg:text-[72px]">Venues</h1>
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
          className="mt-1 h-12 w-full bg-surface px-3 text-[15px]"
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
          <ul className="grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
            {(all ? group.venues : group.venues.slice(0, TOP)).map((v) => (
              <li key={v.venue_id}>
                <Link
                  to={withFilters(`/venues/${v.venue_id}`, { ...filters, comp: filters.comp ?? (group.comp as Comp) })}
                  className="flex min-h-14 items-center justify-between gap-3 bg-surface px-4 py-2"
                >
                  <span>
                    <span className="block font-semibold">{v.name}</span>
                    <span className="text-xs text-muted">
                      {[v.city, v.country].filter(Boolean).join(', ')} · {seasons(v.first_season, v.last_season)}
                    </span>
                  </span>
                  <span className="text-right">
                    <span className="display block text-[24px] text-green">{v.matches}</span>
                    <span className="label text-[9px] text-muted">matches</span>
                  </span>
                </Link>
              </li>
            ))}
          </ul>
          {!all && (
            <button
              onClick={() => setOpen((o) => ({ ...o, [group.comp]: true }))}
              className="label mt-2 h-11 border border-line-strong px-4 text-[11px]"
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
