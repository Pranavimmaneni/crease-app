// Plan chat (plan v4 X-5). After the AI makes a plan, the user talks to it: a question ("why him first?") or a
// change ("bid up to 12 cr for an opener"). Code checks every answer and every new plan
// (api/app/auction/plan_chat.py). A change that passes is the next version; the diff shows what moved. A change that
// breaks the purse or the slots is refused, with the rules it breaks. 10 turns a day; a repeated message is free.
// Text from the AI is shown as plain text.
import { useCallback, useEffect, useRef, useState } from 'react'
import { readStream } from '../gameplan/types'
import { Badge, InfoTip } from '../ui'

export interface ChatQuota { used: number; limit: number | null; left: number | null }
interface DiffPick { player_id: number; name: string; need: string; tier: string; max_bid_cr: number; from?: string; to?: string }
export interface PlanDiffData {
  added: DiffPick[]
  dropped: DiffPick[]
  moved: DiffPick[]
  bids: { player_id: number; name: string; from_cr: number; to_cr: number }[]
  budget: Record<string, { from: number; to: number }>
  changed: boolean
}
interface TurnEv {
  stage: 'turn'
  status: 'answer' | 'change' | 'refused' | 'failed'
  answer: { text: string; evidence: { id: string; label: string }[] } | null
  problems: string[]
  plan: unknown
  version: number | null
  parent: number
  diff?: PlanDiffData
  message: string | null
  counted: boolean
  cached: boolean
  chat: ChatQuota
}
interface Turn { message: string; ev: TurnEv | null; error?: string }

const EXAMPLES = ['Why is the first choice first?', 'Raise the top bid by 1 cr', 'Swap the last backup for a spinner']
const BUDGET_LABEL: Record<string, string> = {
  first_choice_total_cr: 'First choices, at most',
  reserve_other_slots_cr: 'Kept for the other slots',
  left_after_cr: 'Left over',
}
const cr = (x: number) => `₹${x.toFixed(2)} cr`

export function PlanDiff({ d, version, parent }: { d: PlanDiffData; version: number; parent: number }) {
  const rows: { key: string; text: string; tone: string }[] = [
    ...d.added.map((p) => ({ key: `a${p.player_id}`, text: `+ ${p.name}: ${p.tier} for ${p.need}, up to ${cr(p.max_bid_cr)}`, tone: 'text-green' })),
    ...d.dropped.map((p) => ({ key: `d${p.player_id}`, text: `− ${p.name} (was ${p.tier} for ${p.need})`, tone: 'text-orange' })),
    ...d.moved.map((p) => ({ key: `m${p.player_id}`, text: `↔ ${p.name}: ${p.from} → ${p.to}`, tone: '' })),
    ...d.bids.map((b) => ({ key: `b${b.player_id}`, text: `${b.name}: ${cr(b.from_cr)} → ${cr(b.to_cr)}`, tone: '' })),
  ]
  const budget = Object.entries(d.budget)
  return (
    <div className="mt-2 border-l-4 border-volt pl-3" data-testid="plan-diff">
      <p className="label text-[10px] text-volt">
        Version {version} · changes from version {parent}
      </p>
      {rows.length ? (
        <ul className="mt-1 space-y-0.5 text-[13px]">
          {rows.map((r) => (
            <li key={r.key} className={r.tone}>
              {r.text}
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-1 text-[13px] text-muted">No target or bid changed (only the text).</p>
      )}
      {budget.length > 0 && (
        <p className="mt-1 text-[12px] text-muted">
          {budget.map(([k, v]) => `${BUDGET_LABEL[k] ?? k} ${cr(v.from)} → ${cr(v.to)}`).join(' · ')}
        </p>
      )}
    </div>
  )
}

function TurnView({ t }: { t: Turn }) {
  const ev = t.ev
  return (
    <li className="py-3">
      <p className="text-[13px] text-muted">
        <span className="label mr-2 text-[10px]">You</span>
        {t.message}
      </p>
      {t.error && (
        <p role="alert" className="mt-1 text-[13px] text-orange">
          {t.error}
        </p>
      )}
      {!ev && !t.error && <p className="mt-1 text-[13px] text-muted">Checking…</p>}
      {ev?.status === 'answer' && ev.answer && (
        <div className="mt-1">
          <p className="text-[14px]">{ev.answer.text}</p>
          {ev.answer.evidence.length > 0 && (
            <p className="mt-1 text-[11px] text-muted">Sources: {ev.answer.evidence.map((e) => `${e.id} ${e.label}`).join(' · ')}</p>
          )}
        </div>
      )}
      {ev?.status === 'change' && ev.diff && ev.version != null && <PlanDiff d={ev.diff} version={ev.version} parent={ev.parent} />}
      {ev?.status === 'refused' && (
        <div role="alert" className="mt-1 border border-orange p-2 text-[13px]" data-testid="chat-refused">
          <p className="text-orange">{ev.message}</p>
          <ul className="mt-1 list-disc pl-5">
            {ev.problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </div>
      )}
      {ev?.status === 'failed' && <p className="mt-1 text-[13px] text-amber">{ev.message}</p>}
      {ev?.cached && <p className="mt-1 text-[11px] text-muted">{ev.message}</p>}
    </li>
  )
}

export default function PlanChat({
  planId,
  quota,
  onPlan,
}: {
  planId: string
  quota: ChatQuota | null
  onPlan: (plan: unknown, version: number) => void
}) {
  const [text, setText] = useState('')
  const [turns, setTurns] = useState<Turn[]>([])
  const [left, setLeft] = useState<number | null>(quota?.left ?? null)
  const [busy, setBusy] = useState(false)
  const abort = useRef<AbortController | null>(null)
  useEffect(() => () => abort.current?.abort(), [])
  useEffect(() => {
    setTurns([])
    setLeft(quota?.left ?? null)
  }, [planId, quota])

  const send = useCallback(async () => {
    const message = text.trim()
    abort.current?.abort()
    const ctl = new AbortController()
    abort.current = ctl
    setBusy(true)
    setText('')
    setTurns((list) => [...list, { message, ev: null }])
    const settle = (patch: Partial<Turn>) =>
      setTurns((list) => list.map((t, i) => (i === list.length - 1 ? { ...t, ...patch } : t)))
    try {
      const response = await fetch(`/api/auction/plan/${planId}/chat`, {
        method: 'POST',
        signal: ctl.signal,
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'crease' },
        body: JSON.stringify({ message }),
      })
      if (!response.ok) {
        const body = (await response.json().catch(() => ({}))) as { detail?: unknown }
        settle({ error: typeof body.detail === 'string' ? body.detail : `Request failed (${response.status}).` })
        return
      }
      for await (const ev of readStream(response) as AsyncGenerator<{ stage: string }>) {
        if (ctl.signal.aborted) return
        if (ev.stage !== 'turn') continue
        const turn = ev as TurnEv
        settle({ ev: turn })
        setLeft(turn.chat.left)
        if (turn.status === 'change' && turn.plan && turn.version != null) onPlan(turn.plan, turn.version)
        return
      }
      settle({ error: 'The connection closed before the answer was ready. Try again.' })
    } catch (err) {
      if (!ctl.signal.aborted) settle({ error: `The chat stream broke (${(err as Error).message}). Try again.` })
    } finally {
      if (abort.current === ctl) setBusy(false)
    }
  }, [text, planId, onPlan])

  return (
    <section className="mt-6 bg-surface p-4" aria-labelledby="chat-title">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="chat-title" className="display flex items-center text-[28px] uppercase">
          Talk to your plan
          <InfoTip label="Plan chat">
            Ask about the plan or the pool, or ask for a change. Code checks every answer and every new plan. A change
            that breaks the purse, the slots or the overseas slots is not made.
          </InfoTip>
        </h2>
        {left != null && <Badge tone="data">{left} turns left today</Badge>}
      </div>
      {turns.length > 0 && <ol className="mt-2 divide-y divide-line">{turns.map((t, i) => <TurnView key={i} t={t} />)}</ol>}
      <form
        className="mt-3 flex flex-col gap-2 sm:flex-row"
        onSubmit={(e) => {
          e.preventDefault()
          if (text.trim().length >= 2 && !busy) void send()
        }}
      >
        <input
          value={text}
          onChange={(e) => setText(e.target.value.slice(0, 400))}
          placeholder={EXAMPLES[0]}
          aria-label="Your message about the plan"
          className="h-12 w-full shrink-0 bg-ink px-3 text-[14px] sm:w-auto sm:flex-1"
        />
        <button type="submit" disabled={text.trim().length < 2 || busy} className="display h-12 bg-volt px-5 text-[22px] text-ink uppercase disabled:opacity-50">
          {busy ? 'Checking…' : 'Send'}
        </button>
      </form>
      <div className="mt-2 flex flex-wrap gap-2">
        {EXAMPLES.map((x) => (
          <button key={x} type="button" onClick={() => setText(x)} className="border border-line px-2 py-1 text-[12px] text-muted">
            {x}
          </button>
        ))}
      </div>
    </section>
  )
}
