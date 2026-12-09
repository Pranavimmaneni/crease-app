// Venue page (F6).
import { Link, useParams } from 'react-router-dom'
import { query, useApi, type FasterSlower, type Venue as VenueData } from '../lib/api'
import { filterLabel, useFilters, withFilters } from '../lib/filters'
import { econ, num, pct, sr } from '../lib/format'
import { SeasonBars } from '../charts/Bars'
import { BigName, Empty, ErrorBox, FilterBar, Loading, Page, SectionTitle, Tag, Tile } from '../components/ui'

/** One plain sentence from the numbers: chasing vs the league under the same filter. */
function verdict(v: VenueData): string {
  const here = v.headline.chase_win_percent
  const league = v.league.chase_win_percent
  if (here == null || league == null || v.headline.results < 10) return 'Too few results here to call it.'
  if (here >= league + 5) return `Win the toss, chase. Chasing sides win ${pct(here)} here, ${pct(league)} at all grounds.`
  if (here <= league - 5) return `Bat first. Chasing sides win only ${pct(here)} here, ${pct(league)} at all grounds.`
  return `No toss edge. Chasing sides win ${pct(here)} here, ${pct(league)} at all grounds.`
}

function PlayerList({ rows, tone, filters }: { rows: FasterSlower[]; tone: string; filters: Parameters<typeof withFilters>[1] }) {
  if (!rows.length) return <Empty>No batter has 60+ balls here and 60+ balls elsewhere under this filter.</Empty>
  return (
    <ul className="flex flex-col gap-1">
      {rows.map((r) => (
        <li key={r.player_id}>
          <Link to={withFilters(`/players/${r.player_id}`, filters)} className="grid min-h-14 grid-cols-[1fr_auto] items-center gap-x-4 bg-surface px-4 py-2 lg:grid-cols-[1fr_auto_150px]">
            <span className="font-semibold">{r.full_name}</span>
            <span className={`display text-[26px] ${tone}`}>{sr(r.strike_rate)}</span>
            <span className="col-span-2 text-xs text-muted lg:col-span-1">
              vs {sr(r.strike_rate_elsewhere)} elsewhere · {r.balls} balls here
            </span>
          </Link>
        </li>
      ))}
    </ul>
  )
}

export default function Venue() {
  const { id } = useParams()
  const [filters] = useFilters()
  const venue = useApi<VenueData>(`/api/venues/${id}${query(filters)}`)
  if (venue.error) return <Page><ErrorBox message={venue.error} /></Page>
  if (!venue.data) return <Loading />
  const v = venue.data
  const h = v.headline
  const comps = v.competitions.map((c) => c.comp).join(' / ')
  return (
    <>
      <section className="relative overflow-hidden bg-ink">
        <div aria-hidden="true" className="absolute -right-24 -bottom-40 hidden h-80 w-[640px] rounded-[50%] bg-green lg:block" />
        <Page className="relative py-6 lg:py-14">
          <Tag tone="green">
            {[v.city, comps, `${num(h.matches)} matches`].filter(Boolean).join(' · ')}
          </Tag>
          <div className="mt-3">
            <BigName name={v.name} />
          </div>
          <p className="mt-3 max-w-[620px] text-[16px] lg:text-[22px]">{verdict(v)}</p>
          <div className="mt-5">
            <FilterBar />
          </div>
        </Page>
      </section>

      <Page className="py-6">
        {h.matches === 0 ? (
          <Empty>No matches at this ground under {filterLabel(filters)}.</Empty>
        ) : (
          <>
            <div className="grid grid-cols-3 gap-2 lg:gap-4">
              <Tile compact
                tone="green"
                kicker="Chasing side wins"
                value={pct(h.chase_win_percent)}
                sub={`${h.chase_wins} of ${h.results} results · all grounds ${pct(v.league.chase_win_percent)}`}
              />
              <Tile compact
                tone="surface"
                kicker="Average first innings"
                value={num(h.first_inns_average, 1)}
                sub={`${h.first_inns_count} innings · all grounds ${num(v.league.first_inns_average, 1)}`}
              />
              <Tile compact
                tone="surface"
                className="!bg-amber !text-ink"
                kicker="Wickets to pace"
                value={pct(h.pace_wicket_percent)}
                sub={`${h.pace_wickets} pace, ${h.spin_wickets} spin${h.unknown_style_wickets ? `, ${h.unknown_style_wickets} style not known` : ''}`}
              />
            </div>
            <p className="mt-2 text-xs text-paper lg:hidden">
              {h.chase_wins} of {h.results} results won chasing · {h.first_inns_count} first innings · {h.pace_wickets} pace,{' '}
              {h.spin_wickets} spin wickets
            </p>
            <p className="mt-2 text-xs text-muted">
              {h.matches > h.results && `${num(h.matches - h.results)} of ${num(h.matches)} matches had no winner. `}
              Chase % counts matches with a winner. First-innings average leaves out no-result and rain-rule (D/L, VJD) matches.
            </p>

            <div className="grid gap-x-10 lg:grid-cols-2">
              <section>
                <SectionTitle>First innings by season</SectionTitle>
                {v.first_innings_by_season.some((s) => s.average != null) ? (
                  <SeasonBars seasons={v.first_innings_by_season} />
                ) : (
                  <Empty>No complete first innings under this filter.</Empty>
                )}
              </section>
              <section>
                <SectionTitle>Run rate by phase</SectionTitle>
                <table className="w-full border-separate border-spacing-1">
                  <caption className="sr-only">Runs per over by phase, batting first and chasing</caption>
                  <thead>
                    <tr>
                      <th />
                      <th scope="col" className="display bg-black py-2 text-[16px] uppercase lg:text-[20px]">Batting first</th>
                      <th scope="col" className="display bg-green py-2 text-[16px] uppercase lg:text-[20px]">Chasing</th>
                    </tr>
                  </thead>
                  <tbody>
                    {v.run_rate_by_phase.map((r) => (
                      <tr key={r.phase}>
                        <th scope="row" className="pr-2 text-left font-semibold">{r.name}</th>
                        <td className="display bg-surface py-3 text-center text-[26px] lg:text-[32px]">{econ(r.bat_first.run_rate)}</td>
                        <td className="display bg-green/25 py-3 text-center text-[26px] lg:text-[32px]">{econ(r.chasing.run_rate)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <p className="mt-2 text-xs text-muted">Runs per over, extras included. Leaves out rain-rule matches.</p>
              </section>
            </div>

            <div className="grid gap-x-10 lg:grid-cols-2">
              <section>
                <SectionTitle note={`60+ balls here and elsewhere${v.recent_only ? " · players of the last 3 seasons" : ""} · biggest gain first`}>Score faster here</SectionTitle>
                <PlayerList rows={v.score_faster} tone="text-green" filters={filters} />
              </section>
              <section>
                <SectionTitle note={`60+ balls here and elsewhere${v.recent_only ? " · players of the last 3 seasons" : ""} · biggest drop first`}>Slow down here</SectionTitle>
                <PlayerList rows={v.slow_down} tone="text-purple" filters={filters} />
              </section>
            </div>
          </>
        )}
      </Page>
    </>
  )
}
