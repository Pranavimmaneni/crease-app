// The player plan (plan v3 W-9, W-17, W-61; plan v4 A-2, A-3): a summary card, the written section 6 (at most 6
// bullets), 4 code-made charts, then the data pack sections 1-9, each closed behind Details.
// Phone first: lists, no wide tables. Rules on this page: under 30 balls, counts only (no strike rate, economy or
// percentage); dismissals are always counts. Every number comes from the pack (SQL); section 6 text was checked by
// code against the cited cells before it came here.
import type { ReactNode } from 'react'
import Chart from '../charts/Chart'
import { Badge, Details, InfoTip, SummaryCard, type Stat } from '../ui'
import { PastReportsBlock } from './DataView'
import type { CountLine, FieldTemplate, LengthRow, PackEvent, PlayerPlanEvent, Reports9, Section6, Section6Type, ZoneSide } from './playerTypes'

const MIN_BALLS = 30
const PHASE_SHORT: Record<number, string> = {
  1: 'Powerplay',
  2: 'Middle',
  3: 'Death',
}
const S6_LABEL: Record<Section6Type, string> = {
  plan_a: 'Plan A: overs 1-2',
  plan_b: 'Plan B: if he starts fast',
  first_over: 'Who bowls the first over',
  field: 'Field',
  death: 'Death overs',
}

const n1 = (x: number) => (Number.isInteger(x) ? String(x) : x.toFixed(1))
const plural = (k: number, word: string) => `${k} ${word}${k === 1 || word.endsWith('s') ? '' : word.endsWith('x') ? 'es' : 's'}`
const words = (s: string) => s.replace(/_/g, ' ').toLowerCase()

/** "SR 185.5 · 295 runs off 159 balls, 10 out", or the counts only under 30 balls. */
function countText(l: Pick<CountLine, 'balls' | 'runs' | 'outs' | 'sr'>): string {
  if (!l.balls) return 'no balls'
  const counts = `${plural(l.runs, 'run')} off ${plural(l.balls, 'ball')}, ${l.outs} out`
  if (l.balls < MIN_BALLS || l.sr == null) return counts
  return `SR ${n1(l.sr)} · ${counts}`
}

function bowlText(balls: number, wickets: number, economy: number | null | undefined): string {
  const counts = `${plural(wickets, 'wicket')} in ${plural(balls, 'ball')}`
  if (balls < MIN_BALLS || economy == null) return counts
  return `econ ${economy.toFixed(2)} · ${counts}`
}

/** W-28 sample label: H 120+ balls, M 60-119, L 30-59; under 30 balls the line shows counts only. */
function Sample({ balls }: { balls: number }) {
  if (balls === 0) return null
  if (balls < MIN_BALLS) return <span className="ml-2 text-[11px] text-amber">under {MIN_BALLS} balls: counts only</span>
  const [lab, range] = balls >= 120 ? ['H', '120+ balls'] : balls >= 60 ? ['M', '60-119 balls'] : ['L', '30-59 balls']
  return (
    <span
      title={`sample ${lab}: ${range}`}
      aria-label={`sample ${lab}, ${range}`}
      className="ml-2 inline-flex rounded-full border border-line-strong px-1.5 text-[10px] leading-4 font-bold text-muted"
    >
      {lab}
    </span>
  )
}

function Section({ id, n, title, note, children, open = false }: { id: string; n: string; title: string; note?: ReactNode; children: ReactNode; open?: boolean }) {
  return (
    <section id={id} className="scroll-mt-20" aria-label={`Section ${n}: ${title}`}>
      <Details
        open={open}
        summary={
          <>
            <span className="text-muted">{n} · </span>
            <h2 className="inline text-[11px]">{title}</h2>
          </>
        }
      >
        {note && <p className="text-xs text-muted">{note}</p>}
        <div className="mt-2">{children}</div>
      </Details>
    </section>
  )
}

function Row({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <li className="flex flex-col gap-0.5 border-b border-line py-2 sm:flex-row sm:justify-between sm:gap-4">
      <span className="font-semibold">{label}</span>
      <span className="text-sm sm:text-right">{children}</span>
    </li>
  )
}

// ---------------------------------------------------------------- sections

function Snapshot1({ e }: { e: PackEvent }) {
  const s = e.pack.sections['1_snapshot']
  const hand = s.batting_hand === 'L' ? 'Left-hand bat' : s.batting_hand === 'R' ? 'Right-hand bat' : 'Batting hand not known'
  const t = s.total
  const bd = s.boundary_dot
  const f10 = s.first_10_balls
  return (
    <Section id="pp-1" n="1" title="Snapshot" note={`Balls faced from ${s.window.from} to the day before ${e.date}. Super overs not counted.`}>
      <p className="text-sm text-muted">
        {hand}
        {s.role ? ` · ${s.role}` : ''}
        {s.usual_position ? ` · usually bats at ${Math.round(s.usual_position)} (${plural(s.innings_with_position, 'innings')})` : ''}
      </p>
      <ul className="mt-2">
        <Row label="All T20">
          {countText(t)}
          {t.balls >= MIN_BALLS && t.average != null && t.outs > 0 ? ` · avg ${n1(t.average)}` : ''} ·{' '}
          {`${t.matches} match${t.matches === 1 ? '' : 'es'}`}
          <Sample balls={t.balls} />
        </Row>
        <Row label="Last 12 months">
          {countText(s.last_12_months)}
          <Sample balls={s.last_12_months.balls} />
        </Row>
        {s.by_competition.map((c) => (
          <Row key={c.competition} label={c.competition}>
            {countText(c)} · {`${c.matches} match${c.matches === 1 ? '' : 'es'}`}
            <Sample balls={c.balls} />
          </Row>
        ))}
        {s.by_phase.map((p) => (
          <Row key={p.phase} label={PHASE_SHORT[p.phase] ?? p.phase_name}>
            {countText(p)}
            <Sample balls={p.balls} />
          </Row>
        ))}
        <Row label="First 10 balls of an innings">
          {f10.runs} runs off {plural(f10.balls, 'ball')}
          {f10.balls >= MIN_BALLS && f10.sr != null ? ` (SR ${n1(f10.sr)})` : ''} · out {f10.outs} times in {plural(f10.innings, 'innings')}
        </Row>
        <Row label="Fours, sixes, dots">
          {bd.fours} fours, {bd.sixes} sixes, {bd.dots} dots
          {bd.balls >= MIN_BALLS && bd.boundary_pct != null && bd.dot_pct != null
            ? ` · boundary ${n1(bd.boundary_pct)}%, dot ${n1(bd.dot_pct)}%`
            : ''}
        </Row>
      </ul>
      {s.t20i_opponents.length > 0 && (
        <p className="mt-2 text-xs text-muted">
          T20I balls by opponent: {s.t20i_opponents.map((o) => `${o.team} ${o.balls}${o.associate ? ' (Associate)' : ''}`).join(', ')}
        </p>
      )}
    </Section>
  )
}

function Matchups2({ e }: { e: PackEvent }) {
  const m = e.pack.sections['2_matchups']
  return (
    <Section
      id="pp-2"
      n="2"
      title="Bowler kinds by phase"
      note={`${m.columns?.all ?? 'All T20 balls in the window'}, and the last 12 months. Expected SR = the league rate for the same competition, season, kind and phase. Sample: H 120+ balls, M 60-119, L 30-59.`}
    >
      <ul className="space-y-3">
        {m.rows
          .filter((r) => r.total.balls > 0)
          .map((r) => (
            <li key={r.kind} className="rounded-tile bg-soft p-3">
              <p className="font-semibold">
                <span className="capitalize">{r.kind}</span>
                <span className="ml-2 text-sm font-normal normal-case text-muted">{countText(r.total)}</span>
                <Sample balls={r.total.balls} />
              </p>
              {r.total_12m && (
                <p className="text-xs text-muted">
                  Last 12 months: {countText(r.total_12m)}
                  <Sample balls={r.total_12m.balls} />
                </p>
              )}
              <ul className="mt-1 space-y-0.5 text-sm">
                {r.phases
                  .filter((p) => p.all.balls > 0)
                  .map((p) => (
                    <li key={p.phase}>
                      <span className="text-muted">{PHASE_SHORT[p.phase]}:</span> {countText(p.all)}
                      {p.all.balls >= MIN_BALLS && p.all.expected_sr != null ? ` · expected ${n1(p.all.expected_sr)}` : ''}
                      <Sample balls={p.all.balls} />
                      {p.last_12m && p.last_12m.balls > 0 && (
                        <span className="block pl-4 text-xs text-muted">
                          last 12 months: {countText(p.last_12m)}
                          <Sample balls={p.last_12m.balls} />
                        </span>
                      )}
                    </li>
                  ))}
              </ul>
            </li>
          ))}
      </ul>
      {m.unknown_kind_balls > 0 && <p className="mt-2 text-xs text-muted">Bowler kind not known for {plural(m.unknown_kind_balls, 'ball')}.</p>}
    </Section>
  )
}

function Dismissals3({ e }: { e: PackEvent }) {
  const d = e.pack.sections['3_dismissals']
  const chips = (rec: Record<string, number>) =>
    Object.entries(rec).map(([k, v]) => (
      <span key={k} className="mr-2 mb-2 inline-flex rounded-full bg-soft px-3 py-1 text-sm font-semibold">
        {k} {v}
      </span>
    ))
  const recent = [...d.items].reverse().slice(0, 6)
  return (
    <Section id="pp-3" n="3" title="How he gets out" note={d.note}>
      <p className="text-sm">
        {plural(d.outs, 'dismissal')} in the window · {d.in_first_10_balls} in his first 10 balls of an innings
      </p>
      <div className="mt-2">{chips(d.by_how)}</div>
      <div className="mt-2">{chips(d.by_kind)}</div>
      {d.patterns.length > 0 && (
        <ul className="mt-3 list-disc space-y-1 pl-5 text-sm">
          {d.patterns.map((p) => (
            <li key={`${p.kind}${p.phase}`}>{p.text}</li>
          ))}
        </ul>
      )}
      {recent.length > 0 && (
        <>
          <p className="label mt-3 text-[11px] text-muted">Latest dismissals</p>
          <ul className="mt-1 space-y-1 text-sm">
            {recent.map((x) => (
              <li key={x.evidence_id}>
                {x.date} {x.competition}
                {x.opponent ? ` v ${x.opponent}` : ''}: {x.how}
                {x.bowler ? `, ${x.bowler}` : ''}
                {x.bowler_kind ? ` (${x.bowler_kind})` : ''}, over {x.over}
                {x.length ? ` · ${words(x.length)}` : ''}
              </li>
            ))}
          </ul>
        </>
      )}
    </Section>
  )
}

function ZoneBlock({ title, z }: { title: string; z: ZoneSide }) {
  if (!z.balls) return <p className="text-sm text-muted">{title}: no balls with location data.</p>
  const top = [...z.zones].sort((a, b) => b.runs - a.runs).slice(0, 3)
  return (
    <div className="rounded-tile bg-soft p-3">
      <p className="font-semibold">{title}</p>
      <p className="text-xs text-muted">{z.label}</p>
      <ul className="mt-1 space-y-0.5 text-sm">
        {top.map((x) => (
          <li key={x.zone}>
            {x.name}: {plural(x.runs, 'run')}, {plural(x.sixes, 'six')}
            {z.balls >= MIN_BALLS && x.run_share_pct != null ? ` (${n1(x.run_share_pct)}% of his runs)` : ''}
          </li>
        ))}
      </ul>
    </div>
  )
}

function LengthList({ title, rows, label }: { title: string; rows: LengthRow[]; label: string }) {
  const shown = rows.filter((r) => r.balls > 0)
  return (
    <div>
      <p className="font-semibold">{title}</p>
      <p className="text-xs text-muted">{label}</p>
      {shown.length ? (
        <ul className="mt-1 space-y-0.5 text-sm">
          {shown.map((r) => (
            <li key={r.length ?? r.line}>
              <span className="capitalize">{words(r.length ?? r.line ?? '')}</span>: {plural(r.runs, 'run')} off {plural(r.balls, 'ball')},{' '}
              {plural(r.dots, 'dot')}
              {r.balls >= MIN_BALLS && r.sr != null ? ` · SR ${n1(r.sr)}` : ''}
              <Sample balls={r.balls} />
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-1 text-sm text-muted">No balls with location data.</p>
      )}
    </div>
  )
}

function Zones4({ e }: { e: PackEvent }) {
  const z = e.pack.sections['4_zones']
  return (
    <Section
      id="pp-4"
      n="4"
      title="Where he scores"
      note={`Location data covers ${z.balls_with_wagon} of his ${z.balls_faced} balls (not all competitions have it).`}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <ZoneBlock title="v pace" z={z.pace} />
        <ZoneBlock title="v spin" z={z.spin} />
      </div>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <LengthList title="By length" rows={z.by_length.rows} label={z.by_length.label} />
        <LengthList title="By line" rows={z.by_line.rows} label={z.by_line.label} />
      </div>
    </Section>
  )
}

function Options5({ e }: { e: PackEvent }) {
  const o = e.pack.sections['5_options']
  if (o.status !== 'ok') {
    return (
      <Section id="pp-5" n="5" title={`${e.opponent} bowling options`}>
        <p className="text-sm text-muted">
          No announced squad for {e.opponent} in our data
          {o.note ? `: ${o.note}` : '.'}
        </p>
      </Section>
    )
  }
  return (
    <Section
      id="pp-5"
      n="5"
      title={`${e.opponent} bowling options`}
      note={`Announced squad: ${o.mapped ?? o.squad_size} of ${o.squad_size} players found in our data. Balls in the window; v him = all matches before the date, counts only.`}
    >
      <ul className="space-y-2">
        {o.bowlers.map((b) => (
          <li key={b.player_id} className="rounded-tile bg-soft p-3 text-sm">
            <p className="font-semibold">
              {b.name ?? `Player ${b.player_id}`} <span className="font-normal text-muted">{b.kind ?? 'kind not known'}</span>
            </p>
            <p>All T20: {bowlText(b.balls, b.wickets, b.economy)}</p>
            {b.powerplay && b.powerplay.balls > 0 && <p>Powerplay: {bowlText(b.powerplay.balls, b.powerplay.wickets, b.powerplay.economy)}</p>}
            {b.v_hand && b.v_hand.balls > 0 && (
              <p>
                v {b.v_hand.hand === 'L' ? 'left' : 'right'}-handers: {bowlText(b.v_hand.balls, b.v_hand.wickets, b.v_hand.economy)}
              </p>
            )}
            <p className="text-muted">
              v him:{' '}
              {b.v_target.balls ? `${b.v_target.runs} runs off ${plural(b.v_target.balls, 'ball')}, ${b.v_target.outs} out` : 'never bowled to him'}
            </p>
          </li>
        ))}
      </ul>
      {!!o.no_bowling?.length && (
        <p className="mt-2 text-xs text-muted">Squad players with no bowling in the window: {o.no_bowling.map((x) => x.name).join(', ')}.</p>
      )}
      {o.no_data.length > 0 && <p className="mt-1 text-xs text-muted">No data in our sources: {o.no_data.join(', ')}.</p>}
    </Section>
  )
}

function Plan6({ e, plan, writing, templates }: { e: PackEvent; plan: PlayerPlanEvent | undefined; writing: boolean; templates: FieldTemplate[] }) {
  const s: Section6 | null | undefined = plan?.section6
  return (
    <section id="pp-6" className="card card-pad mt-4 scroll-mt-20" aria-labelledby="pp-6-t">
      <div className="-mt-2 flex items-center gap-1">
        <h2 id="pp-6-t" className="label text-[12px]">
          The plan
        </h2>
        <InfoTip label="How the plan is made">
          The model writes it from sections 1-5 and 7-8 only: at most 6 bullets of at most 20 words. Code checks every number against the
          cited cells and drops an item that fails.
          {templates.length > 0 && ' A field template is a suggestion, not this captain’s data.'}
        </InfoTip>
        {plan?.cached && <Badge tone="data">Earlier run</Badge>}
      </div>
      {!plan && (
        <p role="status" className="mt-1 rounded-tile bg-soft p-3 text-sm text-muted">
          {e.model ? (writing ? 'The model is writing the plan (up to 60 s).' : 'Waiting for the plan…') : 'Waiting for the result…'}
        </p>
      )}
      {plan && !s && (
        <div role="status" className="mt-1 rounded-tile border-l-4 border-l-warn bg-soft p-3 text-sm">
          <p className="label text-[11px] text-amber">{plan.reason === 'data_only' ? 'Data pack only' : 'No written plan'}</p>
          <p className="mt-1">{plan.message ?? 'The data pack on this page is complete.'}</p>
        </div>
      )}
      {s && (
        <>
          <ul className="mt-2 space-y-2">
            {s.items.map((it) => (
              <li key={it.type} className="rounded-tile border-l-[3px] border-mark bg-soft py-2 pr-2 pl-4">
                <p className="label flex items-center justify-between text-[11px] text-volt">
                  {S6_LABEL[it.type] ?? it.type}
                  <InfoTip label="Evidence">{it.evidence.map((x) => x.cell_id).join(', ')}</InfoTip>
                </p>
                <p className="pb-1 text-[15px] leading-snug">{it.text}</p>
              </li>
            ))}
          </ul>
          {s.missing.length > 0 && (
            <p className="mt-2 text-xs text-muted">Not in this plan: {s.missing.map((m) => S6_LABEL[m]).join('; ')}.</p>
          )}
        </>
      )}
    </section>
  )
}

/** A-2: the 4 code-made charts (heat map kind x phase, outs by kind, zones, venue par), then the extra ones. */
function PackCharts({ e }: { e: PackEvent }) {
  const c = e.charts
  if (!c || (!c.charts.length && !c.more.length)) return null
  return (
    <section className="mt-4" aria-label="Charts">
      <div className="grid gap-3 lg:grid-cols-2">
        {c.charts.map((x) => (
          <Chart key={x.id} spec={x.spec} title={x.title} />
        ))}
      </div>
      {c.more.length > 0 && (
        <Details summary="More charts" count={c.more.length}>
          <div className="grid gap-3 lg:grid-cols-2">
            {c.more.map((x) => (
              <Chart key={x.id} spec={x.spec} title={x.title} />
            ))}
          </div>
        </Details>
      )}
    </section>
  )
}

function Venue7({ e }: { e: PackEvent }) {
  const v = e.pack.sections['7_venue']
  const ps = v.pace_spin
  const par = (label: string, p: typeof v.par_t20i) => {
    const comps = Object.entries(p.competitions)
    return (
      <Row label={label}>
        {p.innings
          ? `${p.average != null ? `average ${n1(p.average)} ` : ''}from ${plural(p.innings, 'innings')}${p.window_from ? ` since ${p.window_from}` : ''}`
          : 'no innings'}
        {comps.length > 1 && <span className="text-muted"> (mixed competitions: {comps.map(([k, c]) => `${k} ${c}`).join(', ')})</span>}
        {p.gap_note && <span className="block text-xs text-muted">{p.gap_note}</span>}
      </Row>
    )
  }
  return (
    <Section id="pp-7" n="7" title={v.name ?? e.venue} note={v.city ? `${v.city}${v.country ? `, ${v.country}` : ''}` : undefined}>
      <ul>
        {par('First innings, T20I', v.par_t20i)}
        {par('First innings, last 5 years', v.par_recent)}
        <Row label="Chasing side won">
          {v.chase.chase_wins} of {plural(v.chase.results, 'result')} since {v.chase.window_from}
        </Row>
        <Row label="Pace">{bowlText(ps.pace.balls, ps.pace.wickets, ps.pace.economy)}</Row>
        <Row label="Spin">{bowlText(ps.spin.balls, ps.spin.wickets, ps.spin.economy)}</Row>
        <Row label="Dew">
          likely in {v.dew.dew_likely} of {`${v.dew.night_matches} night match${v.dew.night_matches === 1 ? '' : 'es'}`}{' '}
          <span className="text-muted">({v.dew.label})</span>
        </Row>
      </ul>
      <PastReportsBlock r={v.past_reports} />
    </Section>
  )
}

function Unknown8({ e }: { e: PackEvent }) {
  const u = e.pack.sections['8_unknown']
  return (
    <Section id="pp-8" n="8" title="What we do not know" note={u.data_to ? `Our data ends ${u.data_to}.` : undefined}>
      <ul className="list-disc space-y-1 pl-5 text-sm">
        {u.items.map((x) => (
          <li key={x}>{x}</li>
        ))}
      </ul>
    </Section>
  )
}

function ReportList({ items }: { items: Reports9['items'] }) {
  return (
    <ul className="mt-2 space-y-2">
      {items.map((r) => (
        <li key={r.url} className="rounded-tile bg-soft p-3 text-sm">
          <a href={r.url} target="_blank" rel="noopener noreferrer" className="font-semibold underline underline-offset-2 hover:text-volt">
            {r.headline}
          </a>
          <p className="mt-0.5 text-xs text-muted">
            {r.source} {r.kind} · {r.date}
            {r.competition ? ` · ${r.competition}` : ''}
            {r.why.length ? ` · ${r.why.join(', ')}` : ''}
          </p>
        </li>
      ))}
    </ul>
  )
}

function Reports9View({ r }: { r: Reports9 | undefined }) {
  return (
    <Section id="pp-9" n="9" title="Match reports" note={r?.source}>
      {!r ? (
        <p className="text-sm text-muted">Match reports are not available on this server.</p>
      ) : (
        <>
          <p className={`label text-[11px] ${r.status === 'found' ? 'text-volt' : 'text-amber'}`}>{r.label}</p>
          {r.quote && (
            <figure className="mt-3 border-l-[3px] border-mark pl-3">
              <blockquote className="text-[17px]">“{r.quote.text}”</blockquote>
              <figcaption className="mt-1 text-xs text-muted">
                <a href={r.quote.url} target="_blank" rel="noopener noreferrer" className="underline">
                  {r.quote.source}: {r.quote.headline}
                </a>
              </figcaption>
            </figure>
          )}
          {r.items.length > 0 && <ReportList items={r.items} />}
          {r.background.length > 0 && (
            <>
              <p className="label mt-3 text-[11px] text-muted">{r.background_label}</p>
              <ReportList items={r.background} />
            </>
          )}
        </>
      )}
    </Section>
  )
}

export default function PlayerPackView({ e, plan, writing }: { e: PackEvent; plan: PlayerPlanEvent | undefined; writing: boolean }) {
  const t = e.pack.sections['1_snapshot'].total
  const u = e.pack.sections['8_unknown']
  const stats: [Stat, Stat, Stat] = [
    t.balls >= MIN_BALLS && t.sr != null ? { value: n1(t.sr), label: 'Strike rate' } : { value: String(t.runs), label: 'Runs' },
    { value: String(t.balls), label: 'Balls', badge: t.balls < MIN_BALLS ? <Badge tone="low">Low sample</Badge> : undefined },
    { value: String(t.outs), label: 'Outs' },
  ]
  return (
    <div className="mt-6">
      <SummaryCard
        tone="blue"
        kicker={`${e.player} · v ${e.opponent}`}
        stats={stats}
        sentence={plan?.section6?.summary?.text ?? undefined}
        badges={
          <>
            <Badge tone="data">{e.competition}</Badge>
            {u.data_to && <Badge tone="data">Data to {u.data_to}</Badge>}
            {plan?.section6 && <Badge tone="good">Checked</Badge>}
          </>
        }
      />
      <p className="mt-2 text-xs text-muted">
        {e.venue} · {e.date} · all T20 in the window
      </p>
      <Plan6 e={e} plan={plan} writing={writing} templates={e.field_templates} />
      <PackCharts e={e} />
      <div className="mt-8">
        <p className="label mb-1 text-[12px] text-muted">The data pack</p>
        <Snapshot1 e={e} />
        <Matchups2 e={e} />
        <Dismissals3 e={e} />
        <Zones4 e={e} />
        <Options5 e={e} />
        <Venue7 e={e} />
        <Unknown8 e={e} />
        <Reports9View r={e.pack.sections['9_reports']} />
      </div>
    </div>
  )
}
