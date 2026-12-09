// Player page: batter (F3) and bowler (F4) views, with a Batting / Bowling switch for all-rounders.
// Look: design spec v2, mockup 04_player_batting. The hero holds the name, the switch, the stat strip and the filters.
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useState, type ReactNode } from 'react'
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
import { BigName, Empty, ErrorBox, FilterBar, Hero, Loading, Page, StatStrip, SubTabs, Tag, Tile } from '../components/ui'

type View = 'batting' | 'bowling'

/** Filter pills and season selects on a gradient hero: white glass in place of the card line. */
export const ON_HERO =
  '[&_.pill:not([aria-pressed=true])]:border-white/30 [&_.pill:not([aria-pressed=true])]:bg-white/10 [&_.pill:not([aria-pressed=true])]:text-white [&_select]:border-white/30 [&_select]:bg-white/10 [&_select]:text-white [&_.text-muted]:text-white [&_.text-fg]:text-white [&_.border-line-strong]:border-white/30'
/** StatStrip on a hero: white numbers and labels, glass dividers. (text-fg resolves at :root, so a .dark box in the
 *  light theme still gets dark text from the utility; see notes/stat_pages.md.) */
export const STRIP_ON_HERO = '[&_dl>div]:border-white/20 [&_dt]:text-white [&_dd]:text-white'
/** Green and violet text with 4.5:1 on the card in both themes (the fills stay #0B7A55 and #6A3BF5). */
export const GREEN_TEXT = 'text-[#3DCB97] [.light_&]:text-green'
export const VIOLET_TEXT = 'text-[#A58BFF] [.light_&]:text-violet'
/** Grid gap and the space between cards (spec: 14 px phone, 18 px desktop). */
const GAP = 'gap-3.5 lg:gap-[18px]'

/** Card title in the small caps style, with an optional note on the right. */
export function CardHead({ title, note }: { title: ReactNode; note?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
      <h2 className="label text-[12px]">{title}</h2>
      {note && <p className="text-[13px] text-muted">{note}</p>}
    </div>
  )
}

export default function Player() {
  const { id } = useParams()
  const [params, setParams] = useSearchParams()
  const [filters] = useFilters()
  const profile = useApi<Profile>(`/api/players/${id}`)
  if (profile.error) return <Page><ErrorBox message={profile.error} /></Page>
  if (!profile.data) return <Page><Loading /></Page>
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
  /** The hero. Each view passes its stat strip when its numbers are in. */
  const hero = (strip?: ReactNode) => (
    <Page className="pt-4 lg:pt-5">
      <Hero color="blue" className="px-5 py-6 lg:px-[38px] lg:py-[34px]">
        <Tag tone="glass">{[p.country, style, filterLabel(filters)].filter(Boolean).join(' · ')}</Tag>
        <div className="mt-3">
          <BigName name={p.full_name} />
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-3">
          {both && (
            <div role="group" aria-label="Batting or bowling" className="flex rounded-full bg-white/15 p-1">
              {(['batting', 'bowling'] as View[]).map((v) => (
                <button
                  key={v}
                  aria-pressed={view === v}
                  onClick={() => setView(v)}
                  className={`min-h-10 rounded-full px-4 text-sm font-bold capitalize ${view === v ? 'bg-white text-[#1D46D6]' : 'text-white hover:bg-white/10'}`}
                >
                  {v}
                </button>
              ))}
            </div>
          )}
          <Link to={`/ask?draft=${encodeURIComponent(`${p.full_name} `)}`} className="btn btn-hero">
            Ask about him
          </Link>
        </div>
        {strip && <div className={`mt-5 ${STRIP_ON_HERO}`}>{strip}</div>}
        <div className={`mt-5 ${ON_HERO}`}>
          <FilterBar />
        </div>
      </Hero>
    </Page>
  )
  return view === 'batting' ? <BattingView profile={p} filters={filters} hero={hero} /> : <BowlingView profile={p} filters={filters} hero={hero} />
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

type HeroSlot = (strip?: ReactNode) => ReactNode

// ------------------------------------------------------------------ batting

type BatTab = 'overview' | 'shots' | 'pitch' | 'phases'

function BattingView({ profile, filters, hero }: { profile: Profile; filters: Filters; hero: HeroSlot }) {
  const base = `/api/players/${profile.player_id}/batting`
  const bat = useApi<Batting>(`${base}${query(filters)}`)
  const wagon = useApi<Wagon>(`${base}/wagon${query(filters)}`)
  const pitch = useApi<BatPitchMap>(`${base}/pitch-map${query(filters)}`)
  const [tab, setTab] = useTab<BatTab>('overview')
  const failed = bat.error ?? (tab !== 'overview' && tab !== 'phases' ? (tab === 'shots' ? wagon.error : pitch.error) : undefined)
  if (failed) return <>{hero()}<Page><ErrorBox message={failed} /></Page></>
  if (!bat.data) return <>{hero()}<Page><Loading /></Page></>
  const b = bat.data
  const s = b.summary
  if (s.balls === 0 && s.outs === 0) {
    return (
      <>
        {hero()}
        <Page className="py-6">
          <Empty>No batting under {filterLabel(filters)}. Try another competition or season.</Empty>
        </Page>
      </>
    )
  }
  return (
    <>
      {hero(
        <StatStrip
          items={[
            { value: sr(s.strike_rate), label: 'Strike rate' },
            { value: num(s.runs), label: 'Runs' },
            { value: num(s.average, 1), label: 'Average' },
            { value: num(s.sixes), label: 'Sixes' },
            { value: num(s.balls), label: 'Balls' },
          ]}
        />,
      )}
      <Page className="pt-5 pb-8">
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

/** Fours and sixes drawn, in the line colours of the wagon wheel. */
function Drawn({ wagon }: { wagon: Wagon }) {
  return (
    <div className="flex gap-6">
      <div>
        <p className="display text-[40px] text-six">{wagon.sixes.length}</p>
        <p className="label mt-1 text-[10px]">Sixes drawn</p>
      </div>
      <div>
        <p className="display text-[40px] text-four">{wagon.fours.length}</p>
        <p className="label mt-1 text-[10px]">Fours drawn</p>
      </div>
    </div>
  )
}

const PITCH_KEY = 'Stronger blue: he scores faster. Outlined: bowl here. Dashed: under 30 balls.'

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
      <div className={`mt-5 grid lg:grid-cols-3 ${GAP}`}>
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
          kicker={<span className="text-warn">Bowl here{weak ? ` · ${weak.bowling_group}` : ''}</span>}
          value={weak ? sr(weak.strike_rate) : '–'}
          sub={weak ? `strike rate · ${plural(weak.balls, 'ball')} · ${plural(weak.outs, 'out')}` : 'No bowling group with 60+ balls'}
        />
      </div>

      {wagon && pitch && wagon.balls_with_location === 0 && pitch.balls_with_location === 0 ? (
        // One line instead of two empty charts (user review 9 Dec, item 12)
        <div className="mt-3.5 lg:mt-[18px]"><Empty>No shot location data for this player under this filter. Location data is missing for some matches (none for SMAT).</Empty></div>
      ) : (
      <div className={`mt-3.5 grid lg:mt-[18px] lg:grid-cols-2 ${GAP}`}>
        <section className="card card-pad">
          <CardHead title="Where the boundaries go" />
          {wagon && wagon.balls_with_location > 0 ? (
            <>
              <div className="mt-3 flex justify-center rounded-card bg-stage p-3">
                <WagonWheel fours={wagon.fours} sixes={wagon.sixes} hand={profile.batting_hand} size={320} />
              </div>
              <div className="mt-4">
                <Drawn wagon={wagon} />
              </div>
            </>
          ) : (
            <div className="mt-3">{wagon ? <Empty>No wagon-wheel data under this filter.</Empty> : <Loading />}</div>
          )}
          {wagon && <LocationNote balls={wagon.balls_with_location} />}
        </section>
        <section className="card card-pad">
          <CardHead
            title={pitch?.weakest_cell ? `${pitch.weakest_cell.length_label}, ${pitch.weakest_cell.line_label}: ${Math.round(pitch.weakest_cell.strike_rate ?? 0)}` : 'Strike rate by length'}
          />
          {pitch && pitch.balls_with_location > 0 ? (
            <>
              <div className="mt-3">
                <PitchGrid cells={pitch.cells} weakest={pitch.weakest_cell} />
              </div>
              <p className="mt-2 text-xs text-muted">{PITCH_KEY}</p>
            </>
          ) : (
            <div className="mt-3"><Empty>No length and line data under this filter.</Empty></div>
          )}
          {pitch && <LocationNote balls={pitch.balls_with_location} />}
        </section>
      </div>
      )}

      <section className="card card-pad mt-3.5 lg:mt-[18px]">
        <CardHead title={`Last ${last.innings.length} innings · SR ${sr(last.strike_rate)}`} note={`${filterLabel(filters)} · * not out`} />
        <div className="mt-4">{last.innings.length ? <InningsBars innings={last.innings} /> : <Empty>No innings under this filter.</Empty>}</div>
      </section>
    </>
  )
}

function Shots({ wagon, profile, sixes, fours }: { wagon?: Wagon; profile: Profile; sixes: number; fours: number }) {
  if (!wagon) return <Loading />
  if (wagon.balls_with_location === 0) return <div className="mt-5"><Empty>No wagon-wheel data under this filter.</Empty></div>
  const zones = wagon.zones.filter((z) => z.zone != null)
  return (
    <div className={`mt-5 grid lg:grid-cols-[minmax(0,1.2fr)_1fr] ${GAP}`}>
      <section className="card card-pad">
        <CardHead title="Where the boundaries go" />
        <div className="mt-3 flex justify-center rounded-card bg-stage p-3">
          <WagonWheel fours={wagon.fours} sixes={wagon.sixes} hand={profile.batting_hand} size={460} />
        </div>
        <div className="mt-4">
          <Drawn wagon={wagon} />
        </div>
        <p className="mt-3 text-xs text-muted">
          Drawn: {wagon.sixes.length} of {sixes} sixes and {wagon.fours.length} of {fours} fours. The rest have no wagon data.
        </p>
        <LocationNote balls={wagon.balls_with_location} />
      </section>
      <section className="card card-pad self-start">
        <CardHead title="Runs by zone" />
        <table className="mt-3 w-full text-left text-[14px]">
          <caption className="sr-only">Runs and balls by field zone</caption>
          <thead className="label text-[10px] text-muted">
            <tr><th className="py-2">Zone</th><th className="text-right">Runs</th><th className="text-right">Balls</th><th className="text-right">Share</th></tr>
          </thead>
          <tbody>
            {zones.sort((a, b) => b.runs - a.runs).map((z) => (
              <tr key={z.zone} className="border-t border-line">
                <td className="py-2.5 capitalize">{zoneName(z.zone!, profile.batting_hand)}</td>
                <td className="text-right font-semibold">{z.runs}</td>
                <td className="text-right">{z.balls}</td>
                <td className="text-right">{pct((z.runs * 100) / wagon.runs_with_location)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  )
}

function BatPitch({ pitch }: { pitch?: BatPitchMap }) {
  if (!pitch) return <Loading />
  if (pitch.balls_with_location === 0) return <div className="mt-5"><Empty>No length and line data under this filter.</Empty></div>
  return (
    <section className="card card-pad mt-5">
      <CardHead title="Strike rate by length and line" note="Line is from the batter's view: off side on the left." />
      <div className="mt-3 max-w-[860px]"><PitchGrid cells={pitch.cells} weakest={pitch.weakest_cell} /></div>
      <p className="mt-2 text-xs text-muted">{PITCH_KEY}</p>
      <LocationNote balls={pitch.balls_with_location} />
    </section>
  )
}

function LowFlag({ low }: { low: boolean }) {
  return low ? <span className="ml-2 inline-block rounded-full border border-dashed border-line-strong px-2 text-[10px] font-normal text-muted">under 30 balls</span> : null
}

const TABLE = 'w-full min-w-[340px] text-[14px]'
const TH = 'label text-[10px] text-muted'

function BatPhases({ b }: { b: Batting }) {
  const rows = (items: { key: string; name: string; line: BatLine }[]) =>
    items.map(({ key, name, line }) => (
      <tr key={key} className={`border-t border-line ${line.low_sample ? 'text-muted' : ''}`}>
        <th scope="row" className="py-3 pr-2 text-left font-semibold">{name}<LowFlag low={line.low_sample} /></th>
        <td className="display text-right text-[22px]">{sr(line.strike_rate)}</td>
        <td className="text-right">{line.runs}</td>
        <td className="text-right">{line.balls}</td>
        <td className="text-right">{line.outs}</td>
        <td className="text-right">{num(line.average, 1)}</td>
      </tr>
    ))
  const head = (
    <thead className={TH}>
      <tr><th /><th className="pb-2 text-right">SR</th><th className="text-right">Runs</th><th className="text-right">Balls</th><th className="text-right">Outs</th><th className="text-right">Avg</th></tr>
    </thead>
  )
  return (
    <div className={`mt-5 grid lg:grid-cols-2 ${GAP}`}>
      <section className="card card-pad">
        <CardHead title="By phase" />
        <div className="scroll-x mt-3"><table className={TABLE}>{head}<tbody>{rows(b.by_phase.map((p) => ({ key: String(p.phase), name: p.name, line: p })))}</tbody></table></div>
      </section>
      <section className="card card-pad">
        <CardHead title="Vs bowling type" note="Unknown = bowler's style not in the data" />
        <div className="scroll-x mt-3"><table className={TABLE}>{head}<tbody>{rows(b.by_group.map((g) => ({ key: g.bowling_group, name: g.bowling_group, line: g })))}</tbody></table></div>
      </section>
    </div>
  )
}

// ------------------------------------------------------------------ bowling

type BowlTab = 'overview' | 'pitch' | 'batters' | 'phases'

function BowlingView({ profile, filters, hero }: { profile: Profile; filters: Filters; hero: HeroSlot }) {
  const base = `/api/players/${profile.player_id}/bowling`
  const bowl = useApi<Bowling>(`${base}${query(filters)}`)
  const [tab, setTab] = useTab<BowlTab>('overview')
  if (bowl.error) return <>{hero()}<Page><ErrorBox message={bowl.error} /></Page></>
  if (!bowl.data) return <>{hero()}<Page><Loading /></Page></>
  const s = bowl.data.summary
  if (s.balls === 0) {
    return (
      <>
        {hero()}
        <Page className="py-6">
          <Empty>No bowling under {filterLabel(filters)}. Try another competition or season.</Empty>
        </Page>
      </>
    )
  }
  return (
    <>
      {hero(
        <StatStrip
          items={[
            { value: econ(s.economy), label: 'Economy' },
            { value: num(s.wickets), label: 'Wickets' },
            { value: num(s.balls), label: 'Balls' },
            { value: `${num(s.dot_percent, 1)}%`, label: 'Dot balls' },
            { value: num(s.average, 1), label: 'Average' },
          ]}
        />,
      )}
      <Page className="pt-5 pb-8">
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
      <div className={`mt-5 grid lg:grid-cols-3 ${GAP}`}>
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
          kicker={<span className="text-warn">Hit him here{hit ? ` · ${hit.length_label}, ${hit.line_label}` : ''}</span>}
          value={hit ? num(hit.economy, 1) : '–'}
          sub={hit ? `runs an over · ${plural(hit.balls, 'ball')} · ${plural(hit.wickets, 'wicket')}` : 'No location data under this filter'}
        />
      </div>
      <div className={`mt-3.5 grid lg:mt-[18px] lg:grid-cols-[1.5fr_1fr] ${GAP}`}>
        <PitchPanel pitch={pitch.data} />
        <div className={`flex flex-col ${GAP}`}>
          <HowOut pitch={pitch.data} />
          <LeftRight bowling={bowling} />
        </div>
      </div>
    </>
  )
}

function PitchPanel({ pitch, hand, setHand }: { pitch?: BowlPitchMap; hand?: string; setHand?: (h: string) => void }) {
  return (
    <section className="card card-pad">
      <CardHead title="Where he lands it" />
      {setHand && (
        <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="Batter hand">
          {[['', 'All batters'], ['R', 'Right-handers'], ['L', 'Left-handers']].map(([h, label]) => (
            <button key={h} aria-pressed={hand === h} onClick={() => setHand(h)} className="pill min-h-11">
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
          <div className="mt-3 flex justify-center rounded-card bg-stage p-3"><PitchDots cells={pitch.cells} balls={pitch.balls_with_location} /></div>
          <p className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-fg">
            <span><span className="inline-block h-2.5 w-2.5 rounded-full bg-green" /> Under 6 an over</span>
            <span><span className="inline-block h-2.5 w-2.5 rounded-full border border-line-strong bg-paper" /> 6 to 8</span>
            <span><span className="inline-block h-2.5 w-2.5 rounded-full bg-orange" /> Over 8</span>
            <span><span className="inline-block h-2.5 w-2.5 rounded-full border border-dashed border-fg" /> Under 15 balls</span>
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
    <section className="card card-pad">
      <CardHead title="How he gets them out" />
      {rows.length === 0 ? (
        <div className="mt-3"><Empty>No wickets with length data under this filter.</Empty></div>
      ) : (
        <ul className="mt-3 flex flex-col" aria-label={`${total} wickets with length data, by length`}>
          {[...rows].sort((a, b) => b.wickets - a.wickets).map((r) => (
            <li key={r.length} className="grid grid-cols-[88px_1fr_auto] items-start gap-3 border-t border-line py-2.5 first:border-t-0">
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
              <span className="display text-[24px]">{r.wickets}</span>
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
    <div className="rounded-tile bg-soft p-4">
      <p className="label text-[10px]">{title}</p>
      <p className={`display mt-2 text-[40px] ${tone}`}>{econ(line.economy)}</p>
      <p className="text-xs text-muted">runs an over · {plural(line.balls, 'ball')} · {plural(line.wickets, 'wicket')}</p>
    </div>
  )
  return (
    <section className="card card-pad">
      <CardHead title="Left vs right" />
      <div className="mt-3 grid grid-cols-2 gap-2">
        {box('Vs left-handers', left, GREEN_TEXT)}
        {box('Vs right-handers', right, 'text-fg')}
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
    <div className={`mt-5 grid lg:grid-cols-[1.5fr_1fr] ${GAP}`}>
      {pitch.error && <ErrorBox message={pitch.error} />}
      {!pitch.error && <PitchPanel pitch={pitch.data} hand={hand} setHand={setHand} />}
      <div><HowOut pitch={pitch.data} /></div>
    </div>
  )
}

function VsBatters({ profile, filters }: { profile: Profile; filters: Filters }) {
  const list = useApi<{ batters: H2H[] }>(`/api/players/${profile.player_id}/bowling/vs-batters${query(filters)}`)
  if (list.error) return <div className="mt-5"><ErrorBox message={list.error} /></div>
  if (!list.data) return <Loading />
  return (
    <section className="card card-pad mt-5">
      <CardHead title="Batters he bowled to most" note="Outs count only wickets he gets credit for" />
      <div className="mt-2">
        <H2HList rows={list.data.batters} filters={filters} />
      </div>
    </section>
  )
}

/** Head-to-head rows (spec 4.5): name and strike rate, a thin bar for balls, one red dot for each out. */
export function H2HList({ rows, filters }: { rows: H2H[]; filters: Filters }) {
  if (!rows.length) return <Empty>No balls under this filter.</Empty>
  const max = Math.max(...rows.map((r) => r.balls))
  return (
    <ul className="flex flex-col">
      {rows.map((r) => (
        <li key={r.player_id} className="border-t border-line first:border-t-0">
          <Link
            to={withFilters(`/players/${r.player_id}`, filters)}
            className="-mx-2 grid min-h-16 grid-cols-[1fr_auto] items-center gap-x-4 gap-y-1.5 rounded-btn px-2 py-3 hover:bg-soft"
          >
            <span className="min-w-0 text-[15px] font-bold break-words">{r.full_name}</span>
            <span className="display text-right text-[24px] lg:text-[28px]">{sr(r.strike_rate)}</span>
            <span className="flex min-w-0 items-center gap-2">
              <span className="min-w-0 flex-1">
                <span className="block h-1.5 rounded-full bg-violet" style={{ width: `${(r.balls / max) * 100}%` }} />
              </span>
              <span className="shrink-0 text-xs text-muted">{r.balls} balls{r.balls < 30 ? ' · low sample' : ''}</span>
            </span>
            <span className="flex items-center justify-end gap-1" aria-label={`${r.outs} outs`}>
              {r.outs === 0 ? (
                <span className="text-xs text-muted">never out</span>
              ) : (
                Array.from({ length: Math.min(r.outs, 8) }, (_, i) => <span key={i} className="h-3 w-3 rounded-full bg-red" />)
              )}
              {r.outs > 0 && <span className="ml-1 text-xs text-muted">{r.outs}</span>}
            </span>
          </Link>
        </li>
      ))}
    </ul>
  )
}

function BowlPhases({ bowling }: { bowling: Bowling }) {
  return (
    <section className="card card-pad mt-5 max-w-[760px]">
      <CardHead title="Economy by phase" />
      <div className="scroll-x mt-3">
        <table className={TABLE}>
          <thead className={TH}>
            <tr><th /><th className="pb-2 text-right">Econ</th><th className="text-right">Balls</th><th className="text-right">Share</th><th className="text-right">Wkts</th><th className="text-right">Dot %</th></tr>
          </thead>
          <tbody>
            {bowling.by_phase.map((p) => (
              <tr key={p.phase} className={`border-t border-line ${p.low_sample ? 'text-muted' : ''}`}>
                <th scope="row" className="py-3 pr-2 text-left font-semibold">{p.name}<LowFlag low={p.low_sample} /></th>
                <td className="display text-right text-[22px]">{econ(p.economy)}</td>
                <td className="text-right">{p.balls}</td>
                <td className="text-right">{pct(p.share_of_balls)}</td>
                <td className="text-right">{p.wickets}</td>
                <td className="text-right">{num(p.dot_percent, 1)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
