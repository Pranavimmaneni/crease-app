// Auction assistant (Pranav, 5 Dec 2026; collab/SPEC_agentic_analyst.md A3-A5). The user picks a team and may add a
// brief ("we need an overseas opener"). The AI reads the squad and the pool, asks its own questions through Ask,
// compares players, and plans the auction: needs in order, a first choice with a maximum bid and backups for each.
// Code checks every player, bid and number (api/app/analyst/auction.py). The API streams NDJSON: inputs, the
// questions and answers, then the plan. When the AI is off or fails, the plan is the data-only plan (rules).
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useApi } from '../lib/api'
import { useAuth } from '../lib/auth'
import { Empty, Page, Tag } from '../components/ui'
import { InfoTip } from '../ui'
import Questions, { questionsFromEvents } from '../gameplan/Questions'
import { readStream, type Question } from '../gameplan/types'
import QuestionBox from '../auction/QuestionBox'
import PlanChat, { type ChatQuota } from '../auction/PlanChat'

interface TeamOption { team: string; name: string; purse_cr: number; slots: number; overseas_slots: number }
interface Info { on: boolean; teams: TeamOption[]; deadline_s: number }
interface Evidence { id: string; label: string; question?: string; answer?: string | null }
interface Pick {
  player_id: number
  name: string
  role: string
  bowl?: string | null
  overseas: boolean
  age?: number | null
  base_cr: number
  price_band_cr: [number, number, number]
  p_sell: number
  max_bid_cr: number
  reason: string
  evidence: Evidence[]
  bat2y?: { innings: number; opened_pct: number | null; sr: number | null; pp_sr: number | null; avg: number | null } | null
  bowl2y?: { overs: number; wickets: number; econ: number | null; pp_econ: number | null; death_econ: number | null } | null
}
interface Need { need: string; priority: 'high' | 'medium' | 'low'; overseas: boolean | null; first_choice: Pick; backups: Pick[] }
interface Budget {
  purse_cr: number
  open_slots: number
  overseas_slots: number
  first_choice_total_cr: number
  reserve_other_slots_cr: number
  left_after_cr: number
  max_single_bid_cr: number
}
interface AgentPlan {
  summary: { text: string; evidence: Evidence[] }
  needs: Need[]
  budget: Budget
  risks: { text: string; evidence: Evidence[] }[]
  dropped?: unknown[]
}
interface Target { player_id: number; name: string; tier: number; max_bid_cr: number; reason: string }
interface TeamPlan {
  source: string
  targets: Target[]
  agent?: AgentPlan
  gaps?: { role: string; priority: string; count: number }[]
  data_limits?: string[] // written by code, not by the AI (W-32)
}
interface InputsEv {
  stage: 'inputs'
  team: string
  name: string
  purse_cr: number
  slots: number
  overseas_slots: number
  retained: string[]
  pool_label: string
  model: boolean
  quota_left: number | null
}
interface PlanEv {
  stage: 'plan'
  plan: TeamPlan
  model_used: boolean
  counted: boolean
  message: string | null
  questions: Question[]
  ms: number
  plan_id?: string // X-5: an AI plan is version 1; the chat makes the next versions
  version?: number
  chat?: ChatQuota
}
interface ErrorEv { stage: 'error'; message: string }
type Ev = InputsEv | PlanEv | ErrorEv | { stage: string; [k: string]: unknown }

const cr = (x: number) => `₹${x.toFixed(2)} cr`

function EvidenceList({ items }: { items: Evidence[] }) {
  if (!items.length) return null
  return (
    <ul className="mt-2 flex flex-wrap gap-1">
      {items.map((e) => (
        <li key={e.id} title={e.answer ?? undefined} className="rounded-pill bg-soft px-2.5 py-1 text-[12px] text-muted">
          <span className="mr-1 font-mono text-accent-text">{e.id}</span>
          {e.question ? `Asked: ${e.question}` : e.label}
        </li>
      ))}
    </ul>
  )
}

function Numbers({ p }: { p: Pick }) {
  const parts: string[] = []
  const b = p.bat2y
  if (b && b.innings) {
    parts.push(`${b.innings} inns`)
    if (b.opened_pct) parts.push(`opened ${b.opened_pct}%`)
    if (b.sr != null) parts.push(`SR ${b.sr}`)
    if (b.pp_sr != null) parts.push(`powerplay SR ${b.pp_sr}`)
  }
  const w = p.bowl2y
  if (w && w.overs >= 10) {
    parts.push(`${w.overs} overs, ${w.wickets} wkts`)
    if (w.econ != null) parts.push(`econ ${w.econ}`)
    if (w.death_econ != null) parts.push(`death econ ${w.death_econ}`)
  }
  if (!parts.length) return null
  return <p className="mt-1 text-[12px] text-muted">Last 2 years, all T20s: {parts.join(' · ')}</p>
}

function PickCard({ p, label, main }: { p: Pick; label: string; main?: boolean }) {
  return (
    <div className={main ? 'rounded-tile border-l-4 border-mark bg-soft px-4 py-3.5' : 'mt-1 border-t border-line px-4 py-3.5'}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-[15px] font-semibold">
          <span className={`label mr-2 text-[11px] ${main ? 'text-accent-text' : 'text-muted'}`}>{label}</span>
          {p.name}
          <span className="ml-2 text-[12px] text-muted">
            {p.role}
            {p.bowl ? ` · ${p.bowl}` : ''}
            {p.overseas ? ' · overseas' : ''}
            {p.age ? ` · ${p.age} yrs` : ''}
          </span>
        </p>
        <p className="display text-[24px] text-volt">up to {cr(p.max_bid_cr)}</p>
      </div>
      <p className="mt-1 text-[12px] text-muted">
        Base {cr(p.base_cr)} · price band {p.price_band_cr[0]}–{p.price_band_cr[2]} cr (likely {p.price_band_cr[1]}) · chance sold{' '}
        {Math.round(p.p_sell * 100)}%
      </p>
      <Numbers p={p} />
      <p className="mt-2 text-[14px]">{p.reason}</p>
      <EvidenceList items={p.evidence} />
    </div>
  )
}

function BudgetBox({ b }: { b: Budget }) {
  const rows: [string, string][] = [
    ['Purse', cr(b.purse_cr)],
    ['Open slots', `${b.open_slots} (${b.overseas_slots} overseas)`],
    ['First choices, at most', cr(b.first_choice_total_cr)],
    ['Kept for the other slots', cr(b.reserve_other_slots_cr)],
    ['Left over', cr(b.left_after_cr)],
  ]
  return (
    <dl className="card card-pad mt-3.5 grid grid-cols-2 gap-4 sm:grid-cols-5">
      {rows.map(([k, v]) => (
        <div key={k} className="flex flex-col-reverse">
          <dt className="mt-1 text-[12px] text-muted">{k}</dt>
          <dd className="display text-[24px] lg:text-[30px]">{v}</dd>
        </div>
      ))}
    </dl>
  )
}

function AgentPlanView({ plan, version }: { plan: AgentPlan; version?: number }) {
  return (
    <section className="mt-8" aria-labelledby="plan-title">
      <h2 id="plan-title" className="display text-[28px] uppercase lg:text-[34px]">
        The plan{version ? <span className="label ml-3 align-middle text-[11px] text-volt" data-testid="plan-version">Version {version}</span> : null}
      </h2>
      <p className="mt-2 text-[12px] text-muted">Written by AI · every player, bid and number checked by code</p>
      <div className="card card-pad mt-3">
        <p className="text-[15px]">{plan.summary.text}</p>
        <EvidenceList items={plan.summary.evidence} />
      </div>
      <BudgetBox b={plan.budget} />
      <ol className="mt-3.5 space-y-3.5">
        {plan.needs.map((n, i) => (
          <li key={n.first_choice.player_id} className="card card-pad">
            <p className="display text-[26px] uppercase">
              {i + 1}. {n.need}
            </p>
            <div className="mt-1 flex flex-wrap gap-2">
              <Tag tone={n.priority === 'high' ? 'volt' : 'soft'}>{n.priority} priority</Tag>
              {n.overseas !== null && <Tag tone="soft">{n.overseas ? 'overseas' : 'Indian'}</Tag>}
            </div>
            <div className="mt-3">
              <PickCard p={n.first_choice} label="First choice" main />
              {n.backups.map((b, k) => (
                <PickCard key={b.player_id} p={b} label={`Backup ${k + 1}`} />
              ))}
              {!n.backups.length && <p className="mt-2 text-[13px] text-muted">No backup in the pool for this need.</p>}
            </div>
          </li>
        ))}
      </ol>
      {plan.risks.length > 0 && (
        <div className="card card-pad mt-3.5 border-l-4 border-l-warn">
          <h3 className="label text-[12px]">Risks</h3>
          <ul className="mt-2 space-y-2">
            {plan.risks.map((r, i) => (
              <li key={i} className="text-[14px]">
                {r.text}
                <EvidenceList items={r.evidence} />
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}

function RulesPlanView({ plan }: { plan: TeamPlan }) {
  return (
    <section className="card card-pad mt-6">
      <h2 className="label text-[12px]">Data-only plan: the price model and the squad gaps</h2>
      {plan.gaps && plan.gaps.length > 0 && (
        <p className="mt-2 text-[13px] text-muted">Gaps: {plan.gaps.map((g) => `${g.role} (${g.count}, ${g.priority})`).join(', ')}</p>
      )}
      <div className="scroll-x mt-3">
        <table className="w-full min-w-[560px] text-left text-[14px]">
          <thead>
            <tr className="label text-[10px] text-muted">
              <th className="py-2.5 pr-3">Player</th>
              <th className="py-2.5 pr-3 text-right">Tier</th>
              <th className="py-2.5 pr-3 text-right">Max bid</th>
              <th className="py-2.5">Why</th>
            </tr>
          </thead>
          <tbody>
            {plan.targets.map((t) => (
              <tr key={t.player_id} className="border-t border-line align-top">
                <td className="py-3 pr-3 font-semibold">{t.name}</td>
                <td className="py-3 pr-3 text-right">{t.tier}</td>
                <td className="py-3 pr-3 text-right whitespace-nowrap">{cr(t.max_bid_cr)}</td>
                <td className="py-3 text-muted">{t.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

export default function AuctionPlan() {
  const { user, ready, game_plans, refresh } = useAuth()
  const info = useApi<Info>('/api/auction/assistant')
  const [team, setTeam] = useState('')
  const [brief, setBrief] = useState('')
  const [events, setEvents] = useState<Ev[]>([])
  const [busy, setBusy] = useState(false)
  const [stop, setStop] = useState<string | null>(null)
  const [edited, setEdited] = useState<{ plan: TeamPlan; version: number } | null>(null) // X-5: the newest version
  const abort = useRef<AbortController | null>(null)
  const onPlan = useCallback((p: unknown, version: number) => setEdited({ plan: p as TeamPlan, version }), [])
  useEffect(() => () => abort.current?.abort(), [])

  const submit = useCallback(async () => {
    abort.current?.abort()
    const ctl = new AbortController()
    abort.current = ctl
    setEvents([])
    setStop(null)
    setEdited(null)
    setBusy(true)
    try {
      const response = await fetch('/api/auction/assistant', {
        method: 'POST',
        signal: ctl.signal,
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'crease' },
        body: JSON.stringify({ team, brief: brief.trim() || null }),
      })
      if (!response.ok) {
        const body = (await response.json().catch(() => ({}))) as { detail?: unknown }
        setStop(response.status === 429 ? 'You have used today’s plans. Try again tomorrow.' : typeof body.detail === 'string' ? body.detail : `Request failed (${response.status}).`)
        return
      }
      let ended = false
      for await (const ev of readStream(response) as AsyncGenerator<Ev>) {
        if (ctl.signal.aborted) return
        if (ev.stage === 'wait') continue
        if (ev.stage === 'plan' || ev.stage === 'error') ended = true
        setEvents((list) => [...list, ev])
      }
      if (!ended) setStop('The connection closed before the plan was ready. Try again.')
      refresh()
    } catch (err) {
      if (!ctl.signal.aborted) setStop(`The plan stream broke (${(err as Error).message}). Try again.`)
    } finally {
      if (abort.current === ctl) setBusy(false)
    }
  }, [team, brief, refresh])

  const inputs = events.find((e): e is InputsEv => e.stage === 'inputs')
  const plan = events.find((e): e is PlanEv => e.stage === 'plan')
  const failed = events.find((e): e is ErrorEv => e.stage === 'error')
  const asked = plan?.questions?.length ? plan.questions : questionsFromEvents(events)
  const picked = info.data?.teams.find((t) => t.team === team)
  const shown = edited?.plan ?? plan?.plan
  const version = edited?.version ?? plan?.version

  return (
    <Page className="py-6">
      <p className="label text-[12px] text-accent-text">Mock IPL 2027 auction</p>
      <h1 className="display mt-3 text-[34px] uppercase lg:text-[52px]">Plan your auction</h1>
      <p className="mt-3 flex items-center text-[15px] text-muted">
        An AI plan for your franchise. Code checks every number.
        <InfoTip label="How the plan is made">
          The AI reads your retained squad, your purse and open slots, and the auction pool. It asks its own questions
          about the players, compares them with your squad, and sets the most to pay for each target, with backups when
          a first choice goes elsewhere. Code checks every player, bid and number.
        </InfoTip>
      </p>
      <p>
        <Link to="/auction" className="label inline-flex min-h-11 items-center text-[11px] text-muted underline underline-offset-4 hover:text-fg">
          ← Mock auction
        </Link>
      </p>

      {ready && !user ? (
        <div className="card card-pad mt-4">
          <p>Sign in to plan an auction.</p>
          <Link to="/signin?next=/auction/plan" className="btn btn-primary mt-3">
            Sign in
          </Link>
        </div>
      ) : info.data && !info.data.on ? (
        <div className="mt-6">
          <Empty>The auction assistant is not on yet.</Empty>
        </div>
      ) : (
        <form
          className="card card-pad mt-4 grid gap-4 lg:grid-cols-[280px_1fr_auto]"
          onSubmit={(e) => {
            e.preventDefault()
            if (team && !busy) void submit()
          }}
        >
          <label className="block">
            <span className="label text-[11px] text-muted">Your franchise</span>
            <select value={team} onChange={(e) => setTeam(e.target.value)} className="field mt-2" required>
              <option value="">Pick a team</option>
              {(info.data?.teams ?? []).map((t) => (
                <option key={t.team} value={t.team}>
                  {t.team} · {t.name}
                </option>
              ))}
            </select>
            {picked && (
              <span className="mt-1.5 block text-[12px] text-muted">
                ₹{picked.purse_cr} cr · {picked.slots} slots · {picked.overseas_slots} OS
              </span>
            )}
          </label>
          <label className="block">
            <span className="label text-[11px] text-muted">Your needs (optional)</span>
            <textarea
              value={brief}
              onChange={(e) => setBrief(e.target.value.slice(0, 600))}
              rows={3}
              placeholder="For example: we lost our overseas opener and need an aggressive replacement."
              className="field mt-2 py-3 text-[15px]"
            />
          </label>
          <div className="flex flex-col justify-end">
            <button type="submit" disabled={!team || busy} className="btn btn-primary">
              {busy ? 'Planning…' : 'Make plan'}
            </button>
            {game_plans?.left != null && <span className="mt-1 text-[12px] text-muted">{game_plans.left} plans left today</span>}
          </div>
        </form>
      )}

      {ready && user && !plan?.plan_id && <QuestionBox team={team} />}

      {stop && (
        <div role="alert" className="card mt-4 border-l-4 border-l-warn p-4 text-sm text-warn">
          {stop}
        </div>
      )}
      {busy && !plan && (
        <p className="mt-4 text-[14px] text-muted" aria-live="polite">
          {inputs
            ? `The AI is planning for ${inputs.name}: ₹${inputs.purse_cr} cr, ${inputs.slots} slots. This takes 1–4 minutes.`
            : 'Reading the squad and the pool…'}
        </p>
      )}
      {inputs?.model && <Questions items={asked} live={busy && !plan} />}
      {plan?.message && (
        <div role="status" className="card mt-4 border-l-4 border-l-warn p-4 text-sm">
          {plan.message}
        </div>
      )}
      {failed && (
        <div role="alert" className="card mt-4 border-l-4 border-l-warn p-4 text-sm text-warn">
          {failed.message}
        </div>
      )}
      {shown && (shown.agent ? <AgentPlanView plan={shown.agent} version={version} /> : <RulesPlanView plan={shown} />)}
      {plan?.plan_id && <PlanChat planId={plan.plan_id} quota={plan.chat ?? null} onPlan={onPlan} />}
      {shown && !!shown.data_limits?.length && (
        <div className="card card-pad mt-4 border-l-4 border-l-warn text-[13px]">
          <h3 className="label text-[11px] text-warn">What the data cannot say yet</h3>
          <ul className="mt-2 list-disc space-y-1 pl-5">
            {shown.data_limits.map((t) => (
              <li key={t}>{t}</li>
            ))}
          </ul>
        </div>
      )}
      {!events.length && !busy && !stop && user && info.data?.on && (
        <div className="mt-8">
          <Empty>Pick your franchise, add what you need, then press Make plan.</Empty>
        </div>
      )}
    </Page>
  )
}
