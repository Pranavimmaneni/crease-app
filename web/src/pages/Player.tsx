// Player page: batter (F3) and bowler (F4) views, with a Batting / Bowling switch for all-rounders.
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useState } from 'react'
import {
  query,
  useApi,
  type BatPitchMap,
  type Batting,
  type BatLine,
  type Bowling,
  type BowlPitchMap,
  type Filters,
  type H2H,
  type Profile,
  type Wagon,
} from '../lib/api'
import { filterLabel, useFilters, withFilters } from '../lib/filters'
import { econ, HAND, num, pct, plural, sr } from '../lib/format'
import WagonWheel, { isLegSide, zoneName } from '../charts/WagonWheel'
import PitchDots from '../charts/PitchDots'
import { PitchGrid } from '../charts/Grids'
import { InningsBars } from '../charts/Bars'
import { BigName, Empty, ErrorBox, FilterBar, Hero, Loading, Page, SectionTitle, StatStrip, SubTabs, Tag, Tile } from '../components/ui'

type View = 'batting' | 'bowling'

export default function Player() {
  const { id } = useParams()
  const [params, setParams] = useSearchParams()
  const [filters] = useFilters()
  const profile = useApi<Profile>(`/api/players/${id}`)
  if (profile.error) return <Page><ErrorBox message={profile.error} /></Page>
  if (!profile.data) return <Loading />
  const p = profile.data
  const both = p.balls_faced > 0 && p.balls_bowled > 0
  const fallback: View = p.balls_faced >= p.balls_bowled ? 'batting' : 'bowling'
  const view: View = (params.get('view') as View) === 'bowling' && p.balls_bowled > 0 ? 'bowling' : (params.get('view') as View) === 'batting' && p.balls_faced > 0 ? 'batting' : fallback
  const setView = (next: View) => {
    const updated = new URLSearchParams(params)
    updated.set('view', next)
    updated.delete('tab')
    setParams(updated, { replace: true })
  }
  const style = view === 'batting' ? (p.batting_hand ? HAND[p.batting_hand] : 'Batter') : (p.bowling_style ?? 'Bowling style not known')
  return (
    <>
      <Hero color="blue">
        <Page className="py-6 lg:py-12">
          <Tag>{[p.country, style, filterLabel(filters)].filter(Boolean).join(' · ')}</Tag>
          <div className="mt-3">
            <BigName name={p.full_name} />
          </div>
          <div className="mt-5 flex flex-wrap items-center gap-3">
            {both && (
              <div role="group" aria-label="Batting or bowling" className="flex h-11 border-2 border-white">
                {(['batting', 'bowling'] as View[]).map((v) => (
                  <button
                    key={v}
                    aria-pressed={view === v}
                    onClick={() => setView(v)}
                    className={`px-4 text-sm font-semibold capitalize ${view === v ? 'bg-white text-blue' : 'text-white'}`}
                  >
                    {v}
                  </button>
                ))}
              </div>
            )}
            <Link
              to={`/ask?draft=${encodeURIComponent(`${p.full_name} `)}`}
              className="display flex h-11 items-center bg-white px-4 text-[20px] text-blue uppercase"
            >
              Ask about him
            </Link>
          </div>
          <div className="mt-5">
            <FilterBar />
          </div>
        </Page>
      </Hero>
      {view === 'batting' ? <BattingView profile={p} filters={filters} /> : <BowlingView profile={p} filters={filters} />}
    </>
  )
}

function useTab<T extends string>(fallback: T): [T, (t: T) => void] {
  const [params, setParams] = useSearchParams()
  const tab = (params.get('tab') as T) ?? fallback
  const set = (t: T) => {
    const updated = new URLSearchParams(params)
    updated.set('tab', t)
    setParams(updated, { replace: true })
  }
  return [tab, set]
}

function LocationNote({ balls }: { balls: number }) {
  if (balls === 0) return null // the empty state already says there is no data; "From 0 balls" adds nothing
  return <p className="mt-2 text-xs text-muted">From {num(balls)} balls with location data. Location data is missing for some matches (none for SMAT).</p>
}

// ------------------------------------------------------------------ batting

type BatTab = 'overview' | 'shots' | 'pitch' | 'phases'

function BattingView({ profile, filters }: { profile: Profile; filters: Filters }) {
  const base = `/api/players/${profile.player_id}/batting`
  const bat = useApi<Batting>(`${base}${query(filters)}`)
  const wagon = useApi<Wagon>(`${base}/wagon${query(filters)}`)
  const pitch = useApi<BatPitchMap>(`${base}/pitch-map${query(filters)}`)
  const [tab, setTab] = useTab<BatTab>('overview')
  const failed = bat.error ?? (tab !== 'overview' && tab !== 'phases' ? (tab === 'shots' ? wagon.error : pitch.error) : undefined)
  if (failed) return <Page><ErrorBox message={failed} /></Page>
  if (!bat.data) return <Loading />
  const b = bat.data
  const s = b.summary
  if (s.balls === 0 && s.outs === 0) {
    return (
      <Page className="py-6">
        <Empty>No batting under {filterLabel(filters)}. Try another competition or season.</Empty>
      </Page>
    )
  }
  return (
    <>
      <StatStrip
        items={[
          { value: sr(s.strike_rate), label: 'Strike rate', accent: true },
          { value: num(s.runs), label: 'Runs' },
          { value: num(s.average, 1), label: 'Average' },
          { value: num(s.sixes), label: 'Sixes' },
          { value: num(s.balls), label: 'Balls' },
        ]}
      />
      <Page className="pt-4 pb-8">
        <SubTabs<BatTab>
          tabs={[
            { id: 'overview', label: 'Overview' },
            { id: 'shots', label: 'Shots' },
            { id: 'pitch', label: 'Pitch map' },
            { id: 'phases', label: 'Phases' },
          ]}
          active={tab}
          onChange={setTab}
        />
        {tab === 'overview' && <BatOverview b={b} wagon={wagon.data} pitch={pitch.data} profile={profile} filters={filters} />}
        {tab === 'shots' && <Shots wagon={wagon.data} profile={profile} sixes={s.sixes} fours={s.fours} />}
        {tab === 'pitch' && <BatPitch pitch={pitch.data} />}
        {tab === 'phases' && <BatPhases b={b} />}
      </Page>
    </>
  )
}

function favoriteZone(wagon: Wagon | undefined, hand: Profile['batting_hand']) {
  if (!wagon || wagon.runs_with_location === 0) return null
  const zones = wagon.zones.filter((z) => z.zone != null)
  if (!zones.length) return null
  const top = zones.reduce((a, z) => (z.runs > a.runs ? z : a), zones[0])
  const leg = zones.filter((z) => isLegSide(z.zone!, hand)).reduce((n, z) => n + z.runs, 0)
  return {
    name: zoneName(top.zone!, hand),
    share: (top.runs * 100) / wagon.runs_with_location,
    leg: (leg * 100) / wagon.runs_with_location,
  }
}

function BatOverview({ b, wagon, pitch, profile, filters }: { b: Batting; wagon?: Wagon; pitch?: BatPitchMap; profile: Profile; filters: Filters }) {
  const strong = b.by_phase.filter((p) => !p.low_sample).reduce<(typeof b.by_phase)[number] | null>(
    (a, p) => (!a || (p.strike_rate ?? 0) > (a.strike_rate ?? 0) ? p : a),
    null,
  )
  const overs = { 1: '1 to 6', 2: '7 to 15', 3: '16 to 20' } as Record<number, string>
  const zone = favoriteZone(wagon, profile.batting_hand)
  const weak = b.weakest_group
  const last = b.last_10_innings
  return (
    <>
      <div className="mt-5 grid gap-3 lg:grid-cols-3">
        <Tile
          tone="blue"
          kicker={`Strength · ${strong ? `${strong.name} overs` : 'phase'}`}
          value={strong ? sr(strong.strike_rate) : '–'}
          sub={strong ? `strike rate in overs ${overs[strong.phase]} · ${strong.balls} balls` : 'No phase with 30+ balls'}
        />
        <Tile
          tone="volt"
          kicker={`Favorite zone${zone ? ` · ${zone.name}` : ''}`}
          value={zone ? pct(zone.share) : '–'}
          sub={zone ? `of his runs with location data · ${pct(zone.leg)} go to the leg side` : 'No location data under this filter'}
        />
        <Tile
          tone="ink"
          kicker={<span className="text-orange">Bowl here{weak ? ` · ${weak.bowling_group}` : ''}</span>}
          value={weak ? sr(weak.strike_rate) : '–'}
          sub={weak ? `strike rate · ${plural(weak.balls, 'ball')} · ${plural(weak.outs, 'out')}` : 'No bowling group with 60+ balls'}
        />
      </div>

      {wagon && pitch && wagon.balls_with_location === 0 && pitch.balls_with_location === 0 ? (
        // One line instead of two empty charts (user review 9 Dec, item 12)
        <div className="mt-6"><Empty>No shot location data for this player under this filter. Location data is missing for some matches (none for SMAT).</Empty></div>
      ) : (
      <div className="mt-6 grid gap-4 lg:grid-cols-[1fr_1fr]">
        <section className="bg-black p-5">
          <h2 className="display text-[26px] uppercase lg:text-[32px]">Where the boundaries go</h2>
          {wagon && wagon.balls_with_location > 0 ? (
            <div className="mt-3 flex flex-col items-center gap-4 sm:flex-row">
              <WagonWheel fours={wagon.fours} sixes={wagon.sixes} hand={profile.batting_hand} size={320} />
              <div>
                <p className="display text-[48px] text-amber">{wagon.sixes.length}</p>
                <p className="label text-[10px]">Sixes drawn</p>
                <p className="display mt-3 text-[48px] text-four-blue">{wagon.fours.length}</p>
                <p className="label text-[10px]">Fours drawn</p>
              </div>
            </div>
          ) : (
            <div className="mt-3">{wagon ? <Empty>No wagon-wheel data under this filter.</Empty> : <Loading />}</div>
          )}
          {wagon && <LocationNote balls={wagon.balls_with_location} />}
        </section>
        <section className="border border-line p-5">
          <h2 className="display text-[26px] uppercase lg:text-[32px]">
            {pitch?.weakest_cell ? `${pitch.weakest_cell.length_label}, ${pitch.weakest_cell.line_label}: ${Math.round(pitch.weakest_cell.strike_rate ?? 0)}` : 'Strike rate by length'}
          </h2>
          {pitch && pitch.balls_with_location > 0 ? (
            <>
              <div className="mt-3">
                <PitchGrid cells={pitch.cells} weakest={pitch.weakest_cell} />
              </div>
              <p className="mt-2 text-xs text-muted">Darker blue: he scores faster. Black frame: bowl here. Dashed: under 30 balls.</p>
            </>
          ) : (
            <div className="mt-3"><Empty>No length and line data under this filter.</Empty></div>
          )}
          {pitch && <LocationNote balls={pitch.balls_with_location} />}
        </section>
      </div>
      )}

      <SectionTitle note={`${filterLabel(filters)} · * not out`}>
        Last {last.innings.length} innings · SR {sr(last.strike_rate)}
      </SectionTitle>
      {last.innings.length ? <InningsBars innings={last.innings} /> : <Empty>No innings under this filter.</Empty>}
    </>
  )
}

function Shots({ wagon, profile, sixes, fours }: { wagon?: Wagon; profile: Profile; sixes: number; fours: number }) {
  if (!wagon) return <Loading />
  if (wagon.balls_with_location === 0) return <div className="mt-5"><Empty>No wagon-wheel data under this filter.</Empty></div>
  const zones = wagon.zones.filter((z) => z.zone != null)
  return (
    <div className="mt-5 grid gap-6 lg:grid-cols-[minmax(0,480px)_1fr]">
      <div>
        <h2 className="display text-[26px] uppercase">Where the boundaries go</h2>
        <div className="mt-3 flex justify-center bg-black p-3">
          <WagonWheel fours={wagon.fours} sixes={wagon.sixes} hand={profile.batting_hand} size={460} />
        </div>
        <div className="mt-2 grid grid-cols-2 gap-2">
          <p className="bg-surface p-3"><span className="display text-[32px] text-amber">{wagon.sixes.length}</span> <span className="label text-[10px]">sixes</span></p>
          <p className="bg-surface p-3"><span className="display text-[32px] text-four-blue">{wagon.fours.length}</span> <span className="label text-[10px]">fours</span></p>
        </div>
        <p className="mt-2 text-xs text-muted">
          Drawn: {wagon.sixes.length} of {sixes} sixes and {wagon.fours.length} of {fours} fours. The rest have no wagon data.
        </p>
        <LocationNote balls={wagon.balls_with_location} />
      </div>
      <div>
        <h2 className="display text-[26px] uppercase">Runs by zone</h2>
        <table className="mt-3 w-full text-left">
          <caption className="sr-only">Runs and balls by field zone</caption>
          <thead className="label text-[10px] text-muted">
            <tr><th className="py-2">Zone</th><th className="text-right">Runs</th><th className="text-right">Balls</th><th className="text-right">Share</th></tr>
          </thead>
          <tbody>
            {zones.sort((a, b) => b.runs - a.runs).map((z) => (
              <tr key={z.zone} className="border-t border-line">
                <td className="py-2 capitalize">{zoneName(z.zone!, profile.batting_hand)}</td>
                <td className="text-right font-semibold">{z.runs}</td>
                <td className="text-right">{z.balls}</td>
                <td className="text-right">{pct((z.runs * 100) / wagon.runs_with_location)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function BatPitch({ pitch }: { pitch?: BatPitchMap }) {
  if (!pitch) return <Loading />
  if (pitch.balls_with_location === 0) return <div className="mt-5"><Empty>No length and line data under this filter.</Empty></div>
  return (
    <div className="mt-5 max-w-[760px]">
      <h2 className="display text-[26px] uppercase">Strike rate by length and line</h2>
      <p className="mt-1 text-sm text-muted">Line is from the batter's view: off side on the left.</p>
      <div className="mt-3"><PitchGrid cells={pitch.cells} weakest={pitch.weakest_cell} /></div>
      <p className="mt-2 text-xs text-muted">Darker blue: he scores faster. Black frame: bowl here. Dashed: under 30 balls.</p>
      <LocationNote balls={pitch.balls_with_location} />
    </div>
  )
}

function LowFlag({ low }: { low: boolean }) {
  return low ? <span className="ml-2 border border-dashed border-line-strong px-1 text-[10px] text-muted">under 30 balls</span> : null
}

function BatPhases({ b }: { b: Batting }) {
  const rows = (items: { key: string; name: string; line: BatLine }[]) =>
    items.map(({ key, name, line }) => (
      <tr key={key} className={`border-t border-line ${line.low_sample ? 'text-muted' : ''}`}>
        <th scope="row" className="py-3 text-left font-semibold">{name}<LowFlag low={line.low_sample} /></th>
        <td className="display text-right text-[24px]">{sr(line.strike_rate)}</td>
        <td className="text-right">{line.runs}</td>
        <td className="text-right">{line.balls}</td>
        <td className="text-right">{line.outs}</td>
        <td className="text-right">{num(line.average, 1)}</td>
      </tr>
    ))
  const head = (
    <thead className="label text-[10px] text-muted">
      <tr><th /><th className="text-right">SR</th><th className="text-right">Runs</th><th className="text-right">Balls</th><th className="text-right">Outs</th><th className="text-right">Avg</th></tr>
    </thead>
  )
  return (
    <div className="mt-2 grid gap-x-10 lg:grid-cols-2">
      <section>
        <SectionTitle>By phase</SectionTitle>
        <table className="w-full">{head}<tbody>{rows(b.by_phase.map((p) => ({ key: String(p.phase), name: p.name, line: p })))}</tbody></table>
      </section>
      <section>
        <SectionTitle note="Unknown = bowler's style not in the data">Vs bowling type</SectionTitle>
        <table className="w-full">{head}<tbody>{rows(b.by_group.map((g) => ({ key: g.bowling_group, name: g.bowling_group, line: g })))}</tbody></table>
      </section>
    </div>
  )
}

// ------------------------------------------------------------------ bowling

type BowlTab = 'overview' | 'pitch' | 'batters' | 'phases'

function BowlingView({ profile, filters }: { profile: Profile; filters: Filters }) {
  const base = `/api/players/${profile.player_id}/bowling`
  const bowl = useApi<Bowling>(`${base}${query(filters)}`)
  const [tab, setTab] = useTab<BowlTab>('overview')
  if (bowl.error) return <Page><ErrorBox message={bowl.error} /></Page>
  if (!bowl.data) return <Loading />
  const s = bowl.data.summary
  if (s.balls === 0) {
    return (
      <Page className="py-6">
        <Empty>No bowling under {filterLabel(filters)}. Try another competition or season.</Empty>
      </Page>
    )
  }
  return (
    <>
      <StatStrip
        items={[
          { value: econ(s.economy), label: 'Economy', accent: true },
          { value: num(s.wickets), label: 'Wickets' },
          { value: num(s.balls), label: 'Balls' },
          { value: `${num(s.dot_percent, 1)}%`, label: 'Dot balls' },
          { value: num(s.average, 1), label: 'Average' },
        ]}
      />
      <Page className="pt-4 pb-8">
        <SubTabs<BowlTab>
          tabs={[
            { id: 'overview', label: 'Overview' },
            { id: 'pitch', label: 'Pitch map' },
            { id: 'batters', label: 'Vs batters' },
            { id: 'phases', label: 'Phases' },
          ]}
          active={tab}
          onChange={setTab}
        />
        {tab === 'overview' && <BowlOverview bowling={bowl.data} profile={profile} filters={filters} />}
        {tab === 'pitch' && <BowlPitch profile={profile} filters={filters} />}
        {tab === 'batters' && <VsBatters profile={profile} filters={filters} />}
        {tab === 'phases' && <BowlPhases bowling={bowl.data} />}
      </Page>
    </>
  )
}

function BowlOverview({ bowling, profile, filters }: { bowling: Bowling; profile: Profile; filters: Filters }) {
  const pitch = useApi<BowlPitchMap>(`/api/players/${profile.player_id}/bowling/pitch-map${query(filters)}`)
  const cells = pitch.data?.cells.filter((c) => !c.low_sample) ?? []
  const stock = cells.reduce<(typeof cells)[number] | null>((a, c) => (!a || c.balls > a.balls ? c : a), null)
  const hit = cells.reduce<(typeof cells)[number] | null>((a, c) => (!a || (c.economy ?? 0) > (a.economy ?? 0) ? c : a), null)
  const death = bowling.by_phase.find((p) => p.phase === 3)!
  return (
    <>
      <div className="mt-5 grid gap-3 lg:grid-cols-3">
        <Tile
          tone="green"
          kicker={`Stock ball${stock ? ` · ${stock.length_label}, ${stock.line_label}` : ''}`}
          value={stock ? num(stock.economy, 1) : '–'}
          sub={stock ? `runs an over · ${plural(stock.balls, 'ball')} · ${plural(stock.wickets, 'wicket')}` : 'No location data under this filter'}
        />
        <Tile
          tone="volt"
          kicker="Death overs · 16 to 20"
          value={pct(death.share_of_balls)}
          sub={`of his balls · economy ${econ(death.economy)} from ${death.balls} balls`}
        />
        <Tile
          tone="ink"
          kicker={<span className="text-orange">Hit him here{hit ? ` · ${hit.length_label}, ${hit.line_label}` : ''}</span>}
          value={hit ? num(hit.economy, 1) : '–'}
          sub={hit ? `runs an over · ${plural(hit.balls, 'ball')} · ${plural(hit.wickets, 'wicket')}` : 'No location data under this filter'}
        />
      </div>
      <div className="mt-6 grid gap-4 lg:grid-cols-[1.5fr_1fr]">
        <PitchPanel pitch={pitch.data} />
        <div className="flex flex-col gap-4">
          <HowOut pitch={pitch.data} />
          <LeftRight bowling={bowling} />
        </div>
      </div>
    </>
  )
}

function PitchPanel({ pitch, hand, setHand }: { pitch?: BowlPitchMap; hand?: string; setHand?: (h: string) => void }) {
  return (
    <section className="bg-black p-4 lg:p-6">
      <h2 className="display text-[26px] uppercase lg:text-[32px]">Where he lands it</h2>
      {setHand && (
        <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="Batter hand">
          {[['', 'All batters'], ['R', 'Right-handers'], ['L', 'Left-handers']].map(([h, label]) => (
            <button
              key={h}
              aria-pressed={hand === h}
              onClick={() => setHand(h)}
              className={`label h-11 border px-3 text-[11px] ${hand === h ? 'border-volt bg-volt text-ink' : 'border-line-strong'}`}
            >
              {label}
            </button>
          ))}
        </div>
      )}
      {!pitch ? (
        <Loading />
      ) : pitch.balls_with_location === 0 ? (
        <div className="mt-3"><Empty>No length and line data under this filter.</Empty></div>
      ) : (
        <>
          <div className="mt-3"><PitchDots cells={pitch.cells} balls={pitch.balls_with_location} /></div>
          <p className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-paper">
            <span><span className="inline-block h-2.5 w-2.5 rounded-full bg-green" /> Under 6 an over</span>
            <span><span className="inline-block h-2.5 w-2.5 rounded-full bg-paper" /> 6 to 8</span>
            <span><span className="inline-block h-2.5 w-2.5 rounded-full bg-orange" /> Over 8</span>
            <span><span className="inline-block h-2.5 w-2.5 rounded-full border border-dashed border-paper" /> Under 15 balls</span>
          </p>
          <p className="mt-2 text-xs text-muted">Bigger circle: more balls. The number is runs an over. Line is from the batter's view: off side on the left.</p>
        </>
      )}
      {pitch && <LocationNote balls={pitch.balls_with_location} />}
    </section>
  )
}

function HowOut({ pitch }: { pitch?: BowlPitchMap }) {
  if (!pitch) return null
  const rows = pitch.wickets_by_length.filter((r) => r.wickets > 0)
  const total = rows.reduce((n, r) => n + r.wickets, 0)
  return (
    <section className="border border-line p-5">
      <h2 className="display text-[26px] uppercase">How he gets them out</h2>
      {rows.length === 0 ? (
        <div className="mt-3"><Empty>No wickets with length data under this filter.</Empty></div>
      ) : (
        <ul className="mt-3 flex flex-col gap-3" aria-label={`${total} wickets with length data, by length`}>
          {[...rows].sort((a, b) => b.wickets - a.wickets).map((r) => (
            <li key={r.length} className="grid grid-cols-[96px_1fr_auto] items-start gap-3">
              <span className="text-sm font-semibold">{r.length_label}</span>
              <span>
                <span className="flex flex-wrap gap-1" aria-hidden="true">
                  {Array.from({ length: Math.min(r.wickets, 30) }, (_, i) => (
                    <span key={i} className="h-3 w-3 rounded-full bg-red" />
                  ))}
                </span>
                <span className="mt-1 block text-xs text-muted">
                  {Object.entries(r.kinds).map(([kind, n]) => `${n} ${kind}`).join(' · ')}
                </span>
              </span>
              <span className="display text-[26px]">{r.wickets}</span>
            </li>
          ))}
        </ul>
      )}
      <p className="mt-3 text-xs text-muted">From {total} wickets on balls with length data.</p>
    </section>
  )
}

function LeftRight({ bowling }: { bowling: Bowling }) {
  const [right, left, unknown] = ['R', 'L', 'U'].map((h) => bowling.vs_hand.find((x) => x.hand === h)!)
  const box = (title: string, line: typeof right, tone: string) => (
    <div className="bg-surface p-4">
      <p className="label text-[10px]">{title}</p>
      <p className={`display mt-2 text-[44px] ${tone}`}>{econ(line.economy)}</p>
      <p className="text-xs text-muted">runs an over · {plural(line.balls, 'ball')} · {plural(line.wickets, 'wicket')}</p>
    </div>
  )
  return (
    <section className="border border-line p-5">
      <h2 className="display text-[26px] uppercase">Left vs right</h2>
      <div className="mt-3 grid grid-cols-2 gap-2">
        {box('Vs left-handers', left, 'text-green')}
        {box('Vs right-handers', right, 'text-white')}
      </div>
      {unknown.balls > 0 && (
        <p className="mt-2 text-xs text-muted">Batting hand not known for {unknown.balls} balls and {unknown.wickets} wickets.</p>
      )}
    </section>
  )
}

function BowlPitch({ profile, filters }: { profile: Profile; filters: Filters }) {
  const [hand, setHand] = useState('')
  const pitch = useApi<BowlPitchMap>(`/api/players/${profile.player_id}/bowling/pitch-map${query(filters, { hand: hand || undefined })}`)
  return (
    <div className="mt-5 grid gap-4 lg:grid-cols-[1.5fr_1fr]">
      {pitch.error && <ErrorBox message={pitch.error} />}
      {!pitch.error && <PitchPanel pitch={pitch.data} hand={hand} setHand={setHand} />}
      <HowOut pitch={pitch.data} />
    </div>
  )
}

function VsBatters({ profile, filters }: { profile: Profile; filters: Filters }) {
  const list = useApi<{ batters: H2H[] }>(`/api/players/${profile.player_id}/bowling/vs-batters${query(filters)}`)
  if (list.error) return <div className="mt-5"><ErrorBox message={list.error} /></div>
  if (!list.data) return <Loading />
  return (
    <>
      <SectionTitle note="Outs count only wickets he gets credit for">Batters he bowled to most</SectionTitle>
      <H2HList rows={list.data.batters} filters={filters} />
    </>
  )
}

export function H2HList({ rows, filters }: { rows: H2H[]; filters: Filters }) {
  if (!rows.length) return <Empty>No balls under this filter.</Empty>
  const max = Math.max(...rows.map((r) => r.balls))
  return (
    <ul className="flex flex-col gap-1">
      {rows.map((r) => (
        <li key={r.player_id}>
          <Link
            to={withFilters(`/players/${r.player_id}`, filters)}
            className="grid min-h-16 grid-cols-[1fr_auto] items-center gap-x-4 gap-y-1 bg-surface px-4 py-2 lg:grid-cols-[220px_1fr_120px_90px]"
          >
            <span className="display text-[20px] uppercase lg:text-[24px]">{r.full_name}</span>
            <span className="display text-right text-[26px] lg:order-last lg:text-[30px]">{sr(r.strike_rate)}</span>
            <span className="col-span-2 flex items-center gap-2 lg:col-span-1">
              <span className="h-3 bg-purple" style={{ width: `${(r.balls / max) * 100}%` }} />
              <span className="shrink-0 text-xs">{r.balls} balls{r.balls < 30 ? ' · low sample' : ''}</span>
            </span>
            <span className="col-span-2 flex items-center gap-1 lg:col-span-1" aria-label={`${r.outs} outs`}>
              {r.outs === 0 ? (
                <span className="text-xs text-muted">never out</span>
              ) : (
                Array.from({ length: Math.min(r.outs, 8) }, (_, i) => (
                  <span key={i} className="flex h-6 w-6 items-center justify-center rounded-full bg-red text-[10px] font-black text-white">W</span>
                ))
              )}
              {r.outs > 0 && <span className="ml-1 text-xs">{r.outs}</span>}
            </span>
          </Link>
        </li>
      ))}
    </ul>
  )
}

function BowlPhases({ bowling }: { bowling: Bowling }) {
  return (
    <>
      <SectionTitle>Economy by phase</SectionTitle>
      <table className="w-full max-w-[720px]">
        <thead className="label text-[10px] text-muted">
          <tr><th /><th className="text-right">Econ</th><th className="text-right">Balls</th><th className="text-right">Share</th><th className="text-right">Wkts</th><th className="text-right">Dot %</th></tr>
        </thead>
        <tbody>
          {bowling.by_phase.map((p) => (
            <tr key={p.phase} className={`border-t border-line ${p.low_sample ? 'text-muted' : ''}`}>
              <th scope="row" className="py-3 text-left font-semibold">{p.name}<LowFlag low={p.low_sample} /></th>
              <td className="display text-right text-[24px]">{econ(p.economy)}</td>
              <td className="text-right">{p.balls}</td>
              <td className="text-right">{pct(p.share_of_balls)}</td>
              <td className="text-right">{p.wickets}</td>
              <td className="text-right">{num(p.dot_percent, 1)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  )
}
