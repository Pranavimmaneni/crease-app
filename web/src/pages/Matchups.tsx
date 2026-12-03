// Matchups (F5): batter vs bowling type by phase, and head to head vs single bowlers.
import { useNavigate, useParams } from 'react-router-dom'
import { query, useApi, type Matchups as MatchupData, type Profile } from '../lib/api'
import { filterLabel, useFilters, withFilters } from '../lib/filters'
import { sr } from '../lib/format'
import { HeatGrid } from '../charts/Grids'
import { Empty, ErrorBox, FilterBar, Loading, Page, PlayerSearch, SectionTitle } from '../components/ui'
import { H2HList } from './Player'

export default function Matchups() {
  const { id } = useParams()
  const navigate = useNavigate()
  const [filters] = useFilters()
  const profile = useApi<Profile>(`/api/players/${id}`)
  const data = useApi<MatchupData>(`/api/matchups/${id}${query(filters)}`)
  const m = data.data
  if (profile.error) return <Page><ErrorBox message={profile.error} /></Page>
  const weak = m?.weakest_cell
  return (
    <>
      <section className="relative overflow-hidden bg-purple">
        <div aria-hidden="true" className="absolute top-0 right-[22%] hidden h-full w-6 -skew-x-[14deg] bg-volt lg:block" />
        <div aria-hidden="true" className="absolute top-0 -right-10 hidden h-full w-[22%] -skew-x-[14deg] bg-ink lg:block" />
        <Page className="relative grid gap-6 py-6 lg:grid-cols-[1fr_330px] lg:py-12">
          <div>
            <p className="label text-[11px] text-white/80">Matchups · batter vs bowling · {filterLabel(filters)}</p>
            <h1 className="display mt-2 text-[52px] uppercase sm:text-[80px] lg:text-[112px]">
              {profile.data?.full_name ?? '…'}
              <br />
              <span className="text-ink">vs everyone</span>
            </h1>
            <div className="mt-5 max-w-[520px]">
              <PlayerSearch
                playersOnly
                placeholder="Pick another batter"
                onPick={(pid) => navigate(withFilters(`/matchups/${pid}`, filters))}
              />
            </div>
            <div className="mt-4">
              <FilterBar />
            </div>
          </div>
          {weak && (
            <div className="self-center bg-white p-5 text-ink">
              <p className="label text-[11px] text-purple">Weakest spot</p>
              <p className="display mt-2 text-[72px] lg:text-[96px]">{Math.round(weak.strike_rate ?? 0)}</p>
              <p className="text-[15px] font-semibold">
                strike rate vs {weak.bowling_group.toLowerCase()} in the {weak.phase_name.toLowerCase()} overs
              </p>
              <p className="mt-2 text-[13px] text-[#4b5160]">
                {weak.balls} balls · {sr(m?.overall.strike_rate)} overall
              </p>
            </div>
          )}
        </Page>
      </section>

      <Page className="py-6">
        {data.error && <ErrorBox message={data.error} />}
        {!m && !data.error && <Loading />}
        {m && m.overall.balls === 0 && <Empty>No balls faced under {filterLabel(filters)}.</Empty>}
        {m && m.overall.balls > 0 && (
          <>
            <SectionTitle note="Strike rate, balls underneath. Darker violet: he scores faster.">Bowling type × phase</SectionTitle>
            <HeatGrid grid={m.grid} weakest={m.weakest_cell} />
            <p className="mt-2 text-xs text-muted">
              Volt frame: bowl here, the lowest strike rate with 30+ balls. Dashed: under 30 balls, too few to trust.
              {m.unknown_style_balls > 0 && ` ${m.unknown_style_balls} balls came from bowlers whose style is not in the data.`}
            </p>
            {m.weakest_group && (
              <p className="mt-1 text-xs text-muted">
                Weakest bowling type overall (60+ balls): {m.weakest_group.bowling_group}, strike rate {sr(m.weakest_group.strike_rate)} from {m.weakest_group.balls} balls.
              </p>
            )}
            <SectionTitle note="Outs count only wickets the bowler gets credit for">Head to head · bowlers he faced most</SectionTitle>
            <H2HList rows={m.head_to_head} filters={filters} />
          </>
        )}
      </Page>
    </>
  )
}
