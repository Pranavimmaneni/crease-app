// Matchups (F5): batter vs bowling type by phase, and head to head vs single bowlers.
// Look: design spec v2, mockup 05_matchup (violet hero with the weakest spot, grid card, bowlers card).
import { useNavigate, useParams } from 'react-router-dom'
import { query, useApi, type Matchups as MatchupData, type Profile } from '../lib/api'
import { filterLabel, useFilters, withFilters } from '../lib/filters'
import { sr } from '../lib/format'
import { HeatGrid } from '../charts/Grids'
import { Empty, ErrorBox, FilterBar, Hero, Loading, Page, PlayerSearch } from '../components/ui'
import { CardHead, H2HList, ON_HERO } from './Player'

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
      <Page className="pt-4 lg:pt-5">
        <Hero color="violet" className="px-5 py-6 lg:px-[38px] lg:py-[34px]">
          <div className="grid gap-6 lg:grid-cols-[1fr_minmax(300px,470px)] lg:items-center">
            <div>
              <p className="inline-flex rounded-full bg-white/15 px-3 py-1 text-[12px] font-bold text-white">
                Matchups · batter vs bowling · {filterLabel(filters)}
              </p>
              <h1 className="display mt-3 text-[44px] break-words uppercase sm:text-[60px] lg:text-[72px]">
                {profile.data?.full_name ?? '…'}
                <br />
                vs everyone
              </h1>
              <div className="mt-5 max-w-[520px] [&_input]:border-white/30 [&_input]:bg-white/15 [&_input]:text-white [&_input]:placeholder:text-white/85 [&_.text-muted]:text-[#A3A7B3] [&_a:hover]:bg-white/10 [&_button:hover]:bg-white/10">
                <PlayerSearch
                  playersOnly
                  placeholder="Pick another batter"
                  onPick={(pid) => navigate(withFilters(`/matchups/${pid}`, filters))}
                />
              </div>
            </div>
            {weak && (
              <div className="rounded-card bg-white p-[18px] text-ink">
                <p className="text-[13px] font-bold text-[#5A2BE0]">Weakest spot</p>
                <p className="display mt-2 text-[56px] lg:text-[64px]">{Math.round(weak.strike_rate ?? 0)}</p>
                <p className="mt-1 text-[15px] font-semibold">
                  strike rate vs {weak.bowling_group.toLowerCase()} in the {weak.phase_name.toLowerCase()} overs
                </p>
                <p className="mt-2 text-[13px] text-[#5C6170]">
                  {weak.balls} balls · {sr(m?.overall.strike_rate)} overall
                </p>
              </div>
            )}
          </div>
          <div className={`mt-4 ${ON_HERO}`}>
            <FilterBar />
          </div>
        </Hero>
      </Page>

      <Page className="pt-3.5 pb-6 lg:pt-[18px]">
        {data.error && <ErrorBox message={data.error} />}
        {!m && !data.error && <Loading />}
        {m && m.overall.balls === 0 && <Empty>No balls faced under {filterLabel(filters)}.</Empty>}
        {m && m.overall.balls > 0 && (
          <div className="grid items-start gap-3.5 lg:grid-cols-[1.6fr_1fr] lg:gap-[18px]">
            <section className="card card-pad">
              <CardHead title="Bowling type × phase" note="Strike rate, balls underneath. Stronger violet: he scores faster." />
              <div className="mt-3">
                <HeatGrid grid={m.grid} weakest={m.weakest_cell} />
              </div>
              <p className="mt-2 text-xs text-muted">
                Outlined: bowl here, the lowest strike rate with 30+ balls. Dashed: under 30 balls, too few to trust.
                {m.unknown_style_balls > 0 && ` ${m.unknown_style_balls} balls came from bowlers whose style is not in the data.`}
              </p>
              {m.weakest_group && (
                <p className="mt-1 text-xs text-muted">
                  Weakest bowling type overall (60+ balls): {m.weakest_group.bowling_group}, strike rate {sr(m.weakest_group.strike_rate)} from {m.weakest_group.balls} balls.
                </p>
              )}
            </section>
            <section className="card card-pad">
              <CardHead title="Head to head · bowlers he faced most" note="Outs count only wickets the bowler gets credit for" />
              <div className="mt-2">
                <H2HList rows={m.head_to_head} filters={filters} />
              </div>
            </section>
          </div>
        )}
      </Page>
    </>
  )
}
