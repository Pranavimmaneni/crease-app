// Game plan (PRD v2 4.4): a pre-match plan against a named opponent at a named venue.
// The API streams newline-delimited JSON: the data inputs first (likely XI, weak spots, bowlers, venue), then the
// plan. Code builds every plan item from rules, with evidence cells; the model may only rewrite an item's text, and
// code checks its numbers. Without the model (or when it fails) the text is the data-only version. All numbers
// come from SQL.
import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../lib/auth'
import { Empty, Page, Tag } from '../components/ui'

// A cell compares the batter with the expected rate: the league rate for the same competition, season, bowler
// kind and phase as the balls he faced. The API sends only cells below expected in `weakest`.
interface Cell {
  evidence_id: string
  scope: 'all' | 'ipl'
  kind: string
  phase: number
  phase_name: string
  balls: number
  sr: number
  sr_shrunk: number
  expected_sr: number
  delta: number
  below_expected: boolean
  outs_per_100: number
  expected_outs_per_100: number
  low_sample: boolean
}

interface PhaseLine {
  evidence_id: string
  phase: number
  phase_name: string
  balls: number
  wickets: number
  economy: number
  expected_economy: number | null
  low_sample: boolean
}

interface DataView {
  batters: { player_id: number; name: string; usual_position: number; balls: number; runs: number; outs: number; sr: number; weakest: Cell[] }[]
  bowlers: { player_id: number; name: string; bowl_kind: string; balls: number; wickets: number; economy: number; by_phase: PhaseLine[] }[]
  venue: {
    name: string
    city: string | null
    window: { from: string; seasons: number; innings: number; widened: boolean }
    first_innings: { innings: number; avg_first_innings: number | null; avg_pp: number | null; avg_middle: number | null; avg_death: number | null }
    toss_chase: { results: number; chase_wins: number; chose_field: number; toss_winner_won: number }
    dew_night: { night_matches: number; avg_dew_gap_inn2_c: number | null; dew_likely_matches: number; dew_chase_wins: number; no_dew_chase_wins: number; basis: string; note: string } | null
  }
  bench: string[]
  xi_label: string | null
}

interface InputsEvent {
  stage: 'inputs'
  opponent: string
  venue: string
  date: string
  likely_xi: string[]
  window: { from: string; to_before: string }
  ms: number
  data: DataView
}

// One plan item (fix plan of 1 Dec, section 3). Every number in `text` comes from the item's own evidence cells.
interface PlanItem {
  id: string
  type: 'weakness' | 'threat' | 'phase' | 'toss' | 'conditions'
  player_id?: number
  text: string
  text_source: 'rules' | 'model'
  evidence: { cell_id: string; numbers: Record<string, number> }[]
  low_sample: boolean
}

interface Plan {
  items: PlanItem[]
  source: 'rules' | 'model' | 'mixed'
  xi_label: string | null
}

type PlanEvent = { stage: 'plan'; plan: Plan; model_used: boolean; counted: boolean; reason: string | null; message: string | null; ms: number }

type Event = InputsEvent | PlanEvent | { stage: 'error'; message: string; reason?: string; counted?: boolean }

const PHASE = ['', 'Powerplay', 'Middle', 'Death']
const EXAMPLES = [
  { opponent: 'Chennai Super Kings', venue: 'Wankhede Stadium', date: '2026-05-01' },
  { opponent: 'Mumbai Indians', venue: 'M Chinnaswamy Stadium', date: '2026-04-20' },
]

async function* readStream(response: Response): AsyncGenerator<Event> {
  const reader = response.body!.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    buffer += decoder.decode(value ?? new Uint8Array(), { stream: !done })
    let nl
    while ((nl = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, nl).trim()
      buffer = buffer.slice(nl + 1)
      if (line) yield JSON.parse(line) as Event
    }
    if (done) break
  }
}

function Inputs({ e }: { e: InputsEvent }) {
  const v = e.data.venue
  const tc = v.toss_chase
  const dew = v.dew_night
  return (
    <>
      <section className="mt-6">
        <h2 className="display text-[30px] uppercase lg:text-[40px]">Likely XI · {e.opponent}</h2>
        <p className="mt-1 text-xs text-muted">
          Squad players with the most games in their last 10 matches before {e.date}, in batting order. No team news is used.
          {e.data.xi_label ? ` ${e.data.xi_label}` : ''}
        </p>
        <ol className="mt-3 flex flex-wrap gap-2 text-sm">
          {e.likely_xi.map((n, i) => (
            <li key={n} className="bg-surface px-3 py-2">
              {i + 1}. {n}
            </li>
          ))}
        </ol>
      </section>

      <section className="mt-8">
        <h2 className="display text-[30px] uppercase lg:text-[40px]">Where their batters are weakest</h2>
        <p className="mt-1 text-xs text-muted">
          Strike rate against each bowler kind and phase, shrunk toward the batter's own level (60-ball prior), against the
          expected rate: the league rate for the same competition, season, kind and phase as the balls he faced. Only cells
          below expected are listed. Data from {e.window.from} to the day before the match.
        </p>
        <div className="scroll-x mt-3">
          <table className="w-full min-w-[640px] text-left text-sm">
            <thead className="label text-[10px] text-muted">
              <tr>
                <th className="py-2 pr-3">Batter</th>
                <th className="py-2 pr-3">Balls · SR</th>
                <th className="py-2 pr-3">Below expected (shrunk SR vs expected)</th>
              </tr>
            </thead>
            <tbody>
              {e.data.batters.map((b) => (
                <tr key={b.player_id} className="border-t border-line align-top">
                  <td className="py-2 pr-3 font-bold">{b.name}</td>
                  <td className="py-2 pr-3">{b.balls ? `${b.balls} · ${b.sr}` : 'No balls'}</td>
                  <td className="py-2 pr-3">
                    {b.weakest.length ? (
                      <ul className="space-y-1">
                        {b.weakest.map((c) => (
                          <li key={c.evidence_id}>
                            <span className="font-semibold">{c.kind}, {c.phase_name}</span>: {c.sr_shrunk} vs {c.expected_sr} ({c.balls} balls)
                            {c.scope === 'ipl' && <span className="label ml-2 text-[9px] text-muted">IPL only</span>}
                            {c.low_sample && <span className="label ml-2 text-[9px] text-amber">Low sample</span>}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <span className="text-muted">{b.balls ? 'No cell below expected' : 'Not enough balls in any cell'}</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="mt-8">
        <h2 className="display text-[30px] uppercase lg:text-[40px]">Their bowlers</h2>
        <div className="scroll-x mt-3">
          <table className="w-full min-w-[640px] text-left text-sm">
            <thead className="label text-[10px] text-muted">
              <tr>
                <th className="py-2 pr-3">Bowler</th>
                <th className="py-2 pr-3">Kind</th>
                <th className="py-2 pr-3">Balls · wkts · econ</th>
                <th className="py-2 pr-3">Economy by phase (expected)</th>
              </tr>
            </thead>
            <tbody>
              {e.data.bowlers.map((w) => (
                <tr key={w.player_id} className="border-t border-line align-top">
                  <td className="py-2 pr-3 font-bold">{w.name}</td>
                  <td className="py-2 pr-3">{w.bowl_kind}</td>
                  <td className="py-2 pr-3">
                    {w.balls} · {w.wickets} · {w.economy}
                  </td>
                  <td className="py-2 pr-3">
                    {w.by_phase.map((p) => (
                      <span key={p.evidence_id} className="mr-3 inline-block">
                        {PHASE[p.phase]} {p.economy} ({p.expected_economy ?? '–'}){p.low_sample ? '*' : ''}
                      </span>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-1 text-xs text-muted">* low sample (under 30 balls).</p>
      </section>

      <section className="mt-8 grid gap-4 lg:grid-cols-3">
        <div className="bg-surface p-4">
          <p className="label text-[10px] text-muted">First innings at {v.name}</p>
          <p className="display mt-1 text-[44px]">{v.first_innings.avg_first_innings ?? '–'}</p>
          <p className="text-sm">
            average in {v.first_innings.innings} innings, last {v.window.seasons} seasons · powerplay {v.first_innings.avg_pp ?? '–'}, death {v.first_innings.avg_death ?? '–'}
          </p>
        </div>
        <div className="bg-surface p-4">
          <p className="label text-[10px] text-muted">Toss and chase</p>
          <p className="display mt-1 text-[44px]">
            {tc.chase_wins} of {tc.results}
          </p>
          <p className="text-sm">
            results won by the chasing side. {tc.chose_field} toss winners chose to field; {tc.toss_winner_won} toss winners won.
          </p>
        </div>
        <div className="bg-surface p-4">
          <p className="label text-[10px] text-muted">Dew (night matches)</p>
          {dew ? (
            <>
              <p className="display mt-1 text-[44px]">{dew.dew_likely_matches} of {dew.night_matches}</p>
              <p className="text-sm">
                night matches with dew likely. Chasing sides won {dew.dew_chase_wins} of them. {dew.note}. Basis: {dew.basis}.
              </p>
            </>
          ) : (
            <p className="mt-2 text-sm text-muted">No dew estimate for this ground.</p>
          )}
        </div>
      </section>
    </>
  )
}

const SECTIONS: { type: PlanItem['type']; title: string }[] = [
  { type: 'weakness', title: 'Their batters' },
  { type: 'threat', title: 'Their threats' },
  { type: 'phase', title: 'Bowling plan' },
  { type: 'toss', title: 'Toss' },
  { type: 'conditions', title: 'Conditions' },
]

function PlanView({ plan }: { plan: Plan }) {
  return (
    <section className="mt-8 bg-blue p-4 lg:p-6">
      <p className="label text-[11px] text-white/80">
        Plan · {plan.source === 'rules' ? 'data-only text' : 'every number checked against its evidence cells'}
      </p>
      {SECTIONS.map(({ type, title }) => {
        const items = plan.items.filter((it) => it.type === type)
        if (!items.length) return null
        return (
          <div key={type}>
            <h3 className="label mt-4 text-[11px]">{title}</h3>
            <ul className="mt-1 space-y-2 text-sm">
              {items.map((it) => (
                <li key={it.id} className="bg-ink/40 p-3">
                  {it.text}
                  {it.low_sample && <span className="label ml-2 text-[9px] text-amber">Low sample</span>}
                  <span className="mt-1 block text-[10px] text-white/60">
                    Evidence: {it.evidence.map((e) => e.cell_id).join(', ')}
                    {it.text_source === 'model' ? ' · text edited by the model' : ''}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )
      })}
    </section>
  )
}

export default function GamePlan() {
  const { user, ready, game_plans, refresh } = useAuth()
  const [form, setForm] = useState({ opponent: '', venue: '', date: '', own_team: '' })
  const [events, setEvents] = useState<Event[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setEvents([])
    setError('')
    setBusy(true)
    try {
      const response = await fetch('/api/gameplan', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'crease' },
        body: JSON.stringify({ ...form, own_team: form.own_team || null }),
      })
      if (!response.ok) {
        const body = await response.json().catch(() => ({}))
        throw new Error(typeof body.detail === 'string' ? body.detail : `Request failed (${response.status})`)
      }
      for await (const ev of readStream(response)) setEvents((list) => [...list, ev])
      refresh()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const inputs = events.find((e): e is InputsEvent => e.stage === 'inputs')
  const plan = events.find((e): e is PlanEvent => e.stage === 'plan')
  const stop = events.find((e) => e.stage === 'error') as Extract<Event, { stage: 'error' }> | undefined
  const field = (key: keyof typeof form, label: string, type = 'text', placeholder = '') => (
    <label className="flex flex-col gap-1">
      <span className="label text-[10px] text-muted">{label}</span>
      <input
        type={type}
        value={form[key]}
        placeholder={placeholder}
        onChange={(ev) => setForm({ ...form, [key]: ev.target.value })}
        required={key !== 'own_team'}
        className="h-12 bg-white px-3 text-[15px] text-ink placeholder:text-[#6b7280]"
      />
    </label>
  )

  return (
    <Page className="py-6">
      <p className="label text-[11px] text-volt">Game plan</p>
      <h1 className="display mt-2 text-[44px] uppercase lg:text-[80px]">Plan a match</h1>
      <p className="mt-2 max-w-[760px] text-muted">
        Name the opponent, the ground and the match date. Crease reads only data from before that date: their likely XI,
        where each batter is weakest, their bowlers by phase, and the ground's record.
      </p>
      {ready && !user ? (
        <div className="mt-6 bg-surface p-5">
          <p>Sign in to make a game plan.</p>
          <Link to="/signin?next=/gameplan" className="display mt-3 inline-flex h-12 items-center bg-volt px-5 text-[22px] text-ink uppercase">
            Sign in
          </Link>
        </div>
      ) : (
        <>
          <form onSubmit={submit} className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-5 lg:items-end">
            {field('opponent', 'Opponent', 'text', 'Chennai Super Kings')}
            {field('venue', 'Ground', 'text', 'Wankhede Stadium')}
            {field('date', 'Match date', 'date')}
            {field('own_team', 'Your team (optional)', 'text', 'Mumbai Indians')}
            <button disabled={busy} className="display h-12 bg-volt text-[22px] text-ink uppercase disabled:opacity-50">
              {busy ? 'Working' : 'Make plan'}
            </button>
          </form>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-muted">
            <span>Try:</span>
            {EXAMPLES.map((x) => (
              <button key={x.opponent} type="button" onClick={() => setForm({ ...x, own_team: '' })} className="underline">
                {x.opponent} at {x.venue}
              </button>
            ))}
            {game_plans && (
              <Tag tone="green">
                {game_plans.limit === null ? 'No daily limit' : `${game_plans.left} of ${game_plans.limit} written plans left today`}
              </Tag>
            )}
          </div>
        </>
      )}
      {error && (
        <div role="alert" className="mt-6 border border-orange p-4 text-sm text-orange">
          {error}
        </div>
      )}
      {busy && !inputs && <p className="mt-6 text-sm text-muted">Reading the data…</p>}
      {inputs && <Inputs e={inputs} />}
      {busy && inputs && !plan && !stop && <p className="mt-6 text-sm text-muted">Writing the plan…</p>}
      {plan?.message && (
        <div role="status" className="mt-8 bg-surface p-5 text-sm">
          {plan.message}
        </div>
      )}
      {plan && <PlanView plan={plan.plan} />}
      {stop && (
        <div role="status" className="mt-8 bg-surface p-5 text-sm">
          {stop.message}
        </div>
      )}
      {!events.length && !busy && !error && user && (
        <div className="mt-8">
          <Empty>Fill in the form, then press Make plan.</Empty>
        </div>
      )}
    </Page>
  )
}
