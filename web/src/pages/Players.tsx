// Players tab: search + featured players (PRD "Navigation").
import { Link, useSearchParams } from 'react-router-dom'
import { query, useApi, type Featured } from '../lib/api'
import { useFilters, withFilters } from '../lib/filters'
import { econ, sr } from '../lib/format'
import { Page, PlayerSearch, SectionTitle } from '../components/ui'

export default function Players() {
  const [params] = useSearchParams()
  const [filters] = useFilters()
  const featured = useApi<{ players: Featured[] }>(`/api/featured${query(filters)}`)
  return (
    <Page className="py-4 lg:py-10">
      <h1 className="display text-[44px] uppercase lg:text-[72px]">Players</h1>
      <p className="mt-1 mb-4 text-sm text-muted">Search by name or nickname. Players who share a name show their team and years.</p>
      <PlayerSearch key={params.get('q') ?? ''} initial={params.get('q') ?? ''} autoFocus={!!params.get('q')} />
      <SectionTitle>Featured players</SectionTitle>
      <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {featured.data?.players.map((p) => (
          <li key={p.player_id}>
            <Link
              to={withFilters(`/players/${p.player_id}`, filters)}
              className="flex min-h-16 items-center justify-between bg-surface px-4 py-3"
            >
              <span>
                <span className="block text-[16px] font-bold">{p.full_name}</span>
                <span className="label text-[10px] text-muted">{p.role}</span>
              </span>
              <span>
                <span className="display text-[28px] text-volt">{p.stat === 'SR' ? sr(p.value) : econ(p.value)}</span>
                <span className="label ml-1 text-[10px] text-muted">{p.stat}</span>
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </Page>
  )
}
