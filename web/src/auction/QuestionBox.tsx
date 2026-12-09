// Question box on /auction/plan (W-20). A signed-in user asks one question about the auction pool, for example
// "best overseas finisher available". The AI uses the pool tools; code checks every player and number
// (api/app/analyst/auction.py answer_question) and adds the "N of M players have no match data in Crease" lines.
// The answer text is shown as plain text. One Ask question from the daily quota, counted only when it works.
import { useCallback, useEffect, useRef, useState } from 'react'
import { useAuth } from '../lib/auth'
import { readStream } from '../gameplan/types'
import { InfoTip } from '../ui'

interface Evidence { id: string; label: string }
interface AnswerPlayer {
  id: number
  name: string
  role: string
  overseas: boolean
  capped: boolean | null
  has_data: boolean
  set_code: string | null
  base_cr: number
  price_band_cr: [number, number, number]
  bat2y: { innings: number; sr: number | null; death_balls: number; death_sr: number | null; entry_over_median: number | null; finisher: boolean } | null
  bowl2y: { overs: number; wickets: number; econ: number | null; death_econ: number | null } | null
}
interface Answer { text: string; players: AnswerPlayer[]; labels: string[]; evidence: Evidence[] }
interface AnswerEv { stage: 'answer'; answer: Answer | null; counted: boolean; message: string | null }

const EXAMPLES = ['Best overseas finisher available', 'Uncapped keepers in the pool', 'Left-arm wrist spinners and their economy']

function numbers(p: AnswerPlayer): string {
  const parts: string[] = []
  const b = p.bat2y
  if (b && b.innings) {
    parts.push(`${b.innings} inns, SR ${b.sr ?? '–'}`)
    if (b.death_balls) parts.push(`overs 16-20: ${b.death_balls} balls, SR ${b.death_sr ?? '–'}`)
    if (b.entry_over_median != null) parts.push(`comes in over ${b.entry_over_median} (median)`)
  }
  const w = p.bowl2y
  if (w && w.overs >= 10) parts.push(`${w.overs} overs, ${w.wickets} wkts, econ ${w.econ ?? '–'}`)
  return parts.join(' · ')
}

export default function QuestionBox({ team }: { team: string }) {
  const { quota, refresh } = useAuth()
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<AnswerEv | null>(null)
  const [stop, setStop] = useState<string | null>(null)
  const abort = useRef<AbortController | null>(null)
  useEffect(() => () => abort.current?.abort(), [])

  const ask = useCallback(async () => {
    abort.current?.abort()
    const ctl = new AbortController()
    abort.current = ctl
    setResult(null)
    setStop(null)
    setBusy(true)
    try {
      const response = await fetch('/api/auction/question', {
        method: 'POST',
        signal: ctl.signal,
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'crease' },
        body: JSON.stringify({ question: question.trim(), team: team || null }),
      })
      if (!response.ok) {
        const body = (await response.json().catch(() => ({}))) as { detail?: unknown }
        setStop(response.status === 429 ? 'You have used today’s questions. Try again tomorrow.' : typeof body.detail === 'string' ? body.detail : `Request failed (${response.status}).`)
        return
      }
      let ended = false
      for await (const ev of readStream(response) as AsyncGenerator<{ stage: string }>) {
        if (ctl.signal.aborted) return
        if (ev.stage === 'answer') {
          ended = true
          setResult(ev as AnswerEv)
        }
      }
      if (!ended) setStop('The connection closed before the answer was ready. Try again.')
      refresh()
    } catch (err) {
      if (!ctl.signal.aborted) setStop(`The answer stream broke (${(err as Error).message}). Try again.`)
    } finally {
      if (abort.current === ctl) setBusy(false)
    }
  }, [question, team, refresh])

  const a = result?.answer
  return (
    <section className="mt-6 bg-surface p-4" aria-labelledby="qbox-title">
      <h2 id="qbox-title" className="display flex items-center text-[28px] uppercase">
        Ask about the pool
        <InfoTip label="Ask about the pool">
          One question about the players in the auction. Code checks every player and number in the answer.
        </InfoTip>
      </h2>
      <form
        className="mt-3 flex flex-col gap-2 sm:flex-row"
        onSubmit={(e) => {
          e.preventDefault()
          if (question.trim().length >= 3 && !busy) void ask()
        }}
      >
        <input
          value={question}
          onChange={(e) => setQuestion(e.target.value.slice(0, 300))}
          placeholder={EXAMPLES[0]}
          aria-label="Your question about the auction pool"
          className="h-12 w-full shrink-0 bg-ink px-3 text-[14px] sm:w-auto sm:flex-1"
        />
        <button type="submit" disabled={question.trim().length < 3 || busy} className="display h-12 bg-volt px-5 text-[22px] text-ink uppercase disabled:opacity-50">
          {busy ? 'Checking…' : 'Ask'}
        </button>
      </form>
      <div className="mt-2 flex flex-wrap gap-2">
        {EXAMPLES.map((x) => (
          <button key={x} type="button" onClick={() => setQuestion(x)} className="border border-line px-2 py-1 text-[12px] text-muted">
            {x}
          </button>
        ))}
        {quota?.left != null && <span className="ml-auto text-[12px] text-muted">{quota.left} questions left today</span>}
      </div>
      {busy && <p className="mt-3 text-[13px] text-muted" aria-live="polite">The AI is reading the pool. This takes up to 90 s.</p>}
      {stop && (
        <div role="alert" className="mt-3 border border-orange p-3 text-sm text-orange">
          {stop}
        </div>
      )}
      {result?.message && (
        <div role="status" className="mt-3 border border-amber p-3 text-sm">
          {result.message}
        </div>
      )}
      {a && (
        <div className="mt-4">
          <p className="text-[15px]">{a.text}</p>
          <ul className="mt-2 space-y-1">
            {a.labels.map((l) => (
              <li key={l} className="text-[12px] text-amber">
                {l}
              </li>
            ))}
          </ul>
          {a.players.length > 0 && (
            <ul className="mt-3 divide-y divide-line">
              {a.players.map((p) => (
                <li key={p.id} className="py-2">
                  <p className="text-[14px] font-semibold">
                    {p.name}
                    <span className="ml-2 text-[12px] font-normal text-muted">
                      {p.role}
                      {p.overseas ? ' · overseas' : ' · Indian'}
                      {p.capped === false ? ' · uncapped' : ''}
                      {p.set_code ? ` · set ${p.set_code}` : ''}
                      {p.bat2y?.finisher ? ' · finisher' : ''}
                    </span>
                  </p>
                  <p className="text-[12px] text-muted">
                    Base ₹{p.base_cr} cr · price band {p.price_band_cr[0]}–{p.price_band_cr[2]} cr
                    {p.has_data ? (numbers(p) ? ` · last 2 years: ${numbers(p)}` : '') : ' · no match data in Crease'}
                  </p>
                </li>
              ))}
            </ul>
          )}
          {a.evidence.length > 0 && (
            <p className="mt-2 text-[11px] text-muted">Sources: {a.evidence.map((e) => `${e.id} ${e.label}`).join(' · ')}</p>
          )}
        </div>
      )}
    </section>
  )
}
