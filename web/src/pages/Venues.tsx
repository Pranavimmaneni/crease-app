// Venues tab: venues grouped by competition (PRD "Navigation").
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

export default function Venues() {
  const [filters] = useFilters()
  const list = useApi<{ competitions: Group[] }>(`/api/venues${query(filters)}`)
  return (
    <Page className="py-4 lg:py-10">
      <h1 className="display text-[44px] uppercase lg:text-[72px]">Venues</h1>
      <div className="mt-3">
        <FilterBar />
      </div>
      {list.error && <ErrorBox message={list.error} />}
      {list.loading && !list.data && <Loading />}
      {list.data?.competitions.length === 0 && (
        <div className="mt-6">
          <Empty>No matches under this filter.</Empty>
        </div>
      )}
      {list.data?.competitions.map((group) => (
        <section key={group.comp}>
          <SectionTitle note={`${group.venues.length} grounds`}>
            {COMPS.find((c) => c.comp === group.comp)?.label ?? group.comp}
          </SectionTitle>
          <ul className="grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
            {group.venues.map((v) => (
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
        </section>
      ))}
    </Page>
  )
}
