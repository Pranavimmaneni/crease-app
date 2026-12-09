// Venue page (F6).
// Look: design spec v2, mockup 06_venue (green hero with the 3D ground model, 3 tiles, season bars, phase table, faster and slower lists).
import { Link, useParams } from 'react-router-dom'
import { query, useApi, type FasterSlower, type Venue as VenueData } from '../lib/api'
import { filterLabel, useFilters, withFilters } from '../lib/filters'
import { econ, num, pct, sr } from '../lib/format'
import { SeasonBars } from '../charts/Bars'
import Ground3D from '../charts/Ground3D'
import { BigName, Empty, ErrorBox, FilterBar, Hero, Loading, Page, Tag, Tile } from '../components/ui'
import { CardHead, GREEN_TEXT, ON_HERO, VIOLET_TEXT } from './Player'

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
    <ul className="flex flex-col">
      {rows.map((r) => (
        <li key={r.player_id} className="border-t border-line first:border-t-0">
          <Link
            to={withFilters(`/players/${r.player_id}`, filters)}
            className="-mx-2 grid min-h-14 grid-cols-[1fr_auto] items-center gap-x-4 rounded-btn px-2 py-3 hover:bg-soft lg:grid-cols-[1fr_auto_170px]"
          >
            <span className="font-bold">{r.full_name}</span>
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

const GAP = 'gap-3.5 lg:gap-[18px]'

export default function Venue() {
  const { id } = useParams()
  const [filters] = useFilters()
  const venue = useApi<VenueData>(`/api/venues/${id}${query(filters)}`)
  if (venue.error) return <Page><ErrorBox message={venue.error} /></Page>
  if (!venue.data) return <Page><Loading /></Page>
  const v = venue.data
  const h = v.headline
  const comps = v.competitions.map((c) => c.comp).join(' / ')
  return (
    <>
      <Page className="pt-4 lg:pt-5">
        <Hero color="green" className="px-5 py-6 lg:px-[38px] lg:py-[34px]">
          <div className="grid items-center gap-2 lg:grid-cols-[minmax(0,1fr)_340px] lg:gap-6">
          <div className="min-w-0">
          <Tag tone="glass">
            {[v.city, comps, `${num(h.matches)} matches`].filter(Boolean).join(' · ')}
          </Tag>
          <div className="mt-3">
            <BigName name={v.name} />
          </div>
          <p className="mt-3 max-w-[620px] text-[16px] text-white lg:text-[18px]">{verdict(v)}</p>
          <div className={`mt-5 ${ON_HERO}`}>
            <FilterBar />
          </div>
          </div>
          <Ground3D className="mt-2 lg:mt-0" />
          </div>
        </Hero>
      </Page>

      <Page className="pt-3.5 pb-6 lg:pt-[18px]">
        {h.matches === 0 ? (
          <Empty>No matches at this ground under {filterLabel(filters)}.</Empty>
        ) : (
          <>
            <div className={`grid grid-cols-3 gap-2 lg:gap-[18px]`}>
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
                tone="volt"
                kicker="Wickets to pace"
                value={pct(h.pace_wicket_percent)}
                sub={`${h.pace_wickets} pace, ${h.spin_wickets} spin${h.unknown_style_wickets ? `, ${h.unknown_style_wickets} style not known` : ''}`}
              />
            </div>
            <p className="mt-2 text-xs text-fg lg:hidden">
              {h.chase_wins} of {h.results} results won chasing · {h.first_inns_count} first innings · {h.pace_wickets} pace,{' '}
              {h.spin_wickets} spin wickets
            </p>
            <p className="mt-2 text-xs text-muted">
              {h.matches > h.results && `${num(h.matches - h.results)} of ${num(h.matches)} matches had no winner. `}
              Chase % counts matches with a winner. First-innings average leaves out no-result and rain-rule (D/L, VJD) matches.
            </p>

            <div className={`mt-3.5 grid lg:mt-[18px] lg:grid-cols-[1.6fr_1fr] ${GAP}`}>
              <section className="card card-pad">
                <CardHead title="First innings by season" />
                <div className="mt-4">
                  {v.first_innings_by_season.some((s) => s.average != null) ? (
                    <SeasonBars seasons={v.first_innings_by_season} />
                  ) : (
                    <Empty>No complete first innings under this filter.</Empty>
                  )}
                </div>
              </section>
              <section className="card card-pad">
                <CardHead title="Run rate by phase" />
                <table className="mt-3 w-full text-[15px]">
                  <caption className="sr-only">Runs per over by phase, batting first and chasing</caption>
                  <thead>
                    <tr className="label text-[10px] text-muted">
                      <th />
                      <th scope="col" className="pb-2 text-right">Batting first</th>
                      <th scope="col" className="pb-2 text-right">Chasing</th>
                    </tr>
                  </thead>
                  <tbody>
                    {v.run_rate_by_phase.map((r) => (
                      <tr key={r.phase} className="border-t border-line">
                        <th scope="row" className="py-3 pr-2 text-left font-semibold">{r.name}</th>
                        <td className="display text-right text-[24px]">{econ(r.bat_first.run_rate)}</td>
                        <td className={`display text-right text-[24px] ${GREEN_TEXT}`}>{econ(r.chasing.run_rate)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <p className="mt-2 text-xs text-muted">Runs per over, extras included. Leaves out rain-rule matches.</p>
              </section>
            </div>

            <div className={`mt-3.5 grid lg:mt-[18px] lg:grid-cols-2 ${GAP}`}>
              <section className="card card-pad">
                <CardHead title="Score faster here" note={`60+ balls here and elsewhere${v.recent_only ? ' · players of the last 3 seasons' : ''} · biggest gain first`} />
                <div className="mt-2"><PlayerList rows={v.score_faster} tone={GREEN_TEXT} filters={filters} /></div>
              </section>
              <section className="card card-pad">
                <CardHead title="Slow down here" note={`60+ balls here and elsewhere${v.recent_only ? ' · players of the last 3 seasons' : ''} · biggest drop first`} />
                <div className="mt-2"><PlayerList rows={v.slow_down} tone={VIOLET_TEXT} filters={filters} /></div>
              </section>
            </div>
          </>
        )}
      </Page>
    </>
  )
}
