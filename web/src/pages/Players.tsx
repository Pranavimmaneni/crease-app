// Players tab: search + featured players (PRD "Navigation").
// Look: design spec v2, mockup 03_players (plain page title, search field, featured player cards).
import { Link, useSearchParams } from 'react-router-dom'
import { query, useApi, type Featured } from '../lib/api'
import { useFilters, withFilters } from '../lib/filters'
import { econ, sr } from '../lib/format'
import { Page, PlayerSearch, SectionTitle } from '../components/ui'

/** Two letters for the round mark next to a name. Decoration only: hidden from screen readers. */
function initials(name: string): string {
  const parts = name.split(' ').filter(Boolean)
  return ((parts[0]?.[0] ?? '') + (parts.length > 1 ? parts[parts.length - 1][0] : '')).toUpperCase()
}

/** A featured player card: initials, name, role and the main number (SR or economy). Home uses it too, with no role line
 *  (Home did not show the role before). */
export function FeaturedCard({ p, to, role = true }: { p: Featured; to: string; role?: boolean }) {
  return (
    <Link to={to} className="card flex min-h-[76px] items-center gap-3.5 px-4 py-3 hover:bg-soft lg:px-[22px] lg:py-4">
      <span aria-hidden="true" className="flex h-11 w-11 shrink-0 items-center justify-center rounded-btn bg-accent-bg text-[14px] font-bold text-accent-text">
        {initials(p.full_name)}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[16px] font-bold">{p.full_name}</span>
        {role && <span className="block text-[13px] text-muted">{p.role}</span>}
      </span>
      <span className="text-right">
        <span className="display block text-[28px] text-fg">{p.stat === 'SR' ? sr(p.value) : econ(p.value)}</span>
        <span className="block text-[12px] text-muted">{p.stat}</span>
      </span>
    </Link>
  )
}

export default function Players() {
  const [params] = useSearchParams()
  const [filters] = useFilters()
  const featured = useApi<{ players: Featured[] }>(`/api/featured${query(filters)}`)
  return (
    <Page className="py-5 lg:py-8">
      <h1 className="display text-[34px] uppercase lg:text-[52px]">Players</h1>
      <p className="mt-2 mb-4 text-[14px] text-muted lg:text-[15px]">Search by name or nickname. Players who share a name show their team and years.</p>
      <PlayerSearch key={params.get('q') ?? ''} initial={params.get('q') ?? ''} autoFocus={!!params.get('q')} />
      <SectionTitle>Featured players</SectionTitle>
      <ul className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3 lg:gap-[18px]">
        {featured.data?.players.map((p) => (
          <li key={p.player_id}>
            <FeaturedCard p={p} to={withFilters(`/players/${p.player_id}`, filters)} />
          </li>
        ))}
      </ul>
    </Page>
  )
}
