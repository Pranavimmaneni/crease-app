// Ask answer page (F7; plan v4 A-1, A-3): a summary card (at most 3 numbers, the sentence, badges, 1 action),
// a chart above the table when the rows fit a chart rule, and the rest (table, sources, SQL) behind Details.
// The answer sentence is model output: it is shown as plain text, never as HTML.
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useLocation, Link, useNavigate, useSearchParams } from 'react-router-dom'
import { postJson, type AskResult } from '../lib/api'
import { useAuth } from '../lib/auth'
import { num } from '../lib/format'
import { Empty, Loading, Page } from '../components/ui'
import { Badge, Details, InfoTip, ShowMore, SummaryCard, type Stat } from '../ui'
import Chart from '../charts/Chart'
import type { ChartSpec } from '../charts/chartData'

/** The Ask reply with the A-1 chart (code-made from the SQL rows; null when no chart rule fits). */
type AskAnswer = AskResult & { chart?: ChartSpec | null }

export const CHIPS = ['Fastest at the death', 'Who gets Kohli out?', 'Chasing at Wankhede']

const ROUTE_LABEL: Record<AskResult['route'], string> = {
  saved: 'Saved answer',
  template: 'Popular question',
  model: 'Answered by Ask',
  none: 'New question',
}

/** The URL that asks a question now. A link with only ?q= fills the box and waits for the Ask button. */
function askUrl(question: string, mode?: string): string {
  return `/ask?q=${encodeURIComponent(question)}${mode ? `&mode=${mode}` : ''}&go=1`
}

export function AskForm({ initial = '', compact = false }: { initial?: string; compact?: boolean }) {
  const navigate = useNavigate()
  const [text, setText] = useState(initial)
  useEffect(() => setText(initial), [initial])
  const go = (question: string) => {
    if (question.trim().length >= 3) navigate(askUrl(question.trim()))
  }
  const submit = (e: FormEvent) => {
    e.preventDefault()
    go(text)
  }
  return (
    <div>
      <form
        onSubmit={submit}
        className="flex min-h-[60px] items-center gap-2 rounded-card border border-line bg-card p-1.5 pl-4 text-fg shadow-[var(--shadow-card)]"
        role="search"
        aria-label="Ask a question"
      >
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={300}
          placeholder="Who scores fastest at the death?"
          aria-label="Ask a cricket question"
          className="h-12 min-w-0 flex-1 bg-transparent text-[16px] text-fg placeholder:text-muted focus:outline-none"
        />
        <button type="submit" className="btn btn-primary shrink-0 px-6 text-[16px]">
          Ask
        </button>
      </form>
      {!compact && (
        <div className="mt-3 flex flex-wrap gap-2">
          {CHIPS.map((chip) => (
            <button
              key={chip}
              onClick={() => go(chip)}
              className="pill min-h-11 hover:bg-soft"
            >
              {chip}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

const DOT: Record<string, string> = {
  '0': 'border border-[#9aa3b5] bg-transparent',
  '1': 'bg-[#cfd9ff]',
  '4': 'bg-blue',
  '6': 'bg-amber',
  W: 'bg-red',
}

function BallStrip({ breakdown }: { breakdown: NonNullable<AskResult['breakdown']> }) {
  const c = breakdown.counts
  const legend = [
    ['0', `Dot ${c.dot}`],
    ['1', `1 to 3 ${c.ones_to_threes}`],
    ['4', `Four ${c.four}`],
    ['6', `Six ${c.six}`],
    ['W', `Out ${c.out}`],
  ]
  return (
    <section>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <ul className="flex flex-wrap gap-3 text-xs">
          {legend.map(([code, text]) => (
            <li key={code} className="flex items-center gap-1">
              <span className={`inline-block h-3 w-3 rounded-full ${DOT[code]}`} />
              {text}
            </li>
          ))}
        </ul>
      </div>
      {breakdown.sequence ? (
        <div
          role="img"
          aria-label={`${breakdown.balls} balls: ${c.dot} dots, ${c.ones_to_threes} for 1 to 3, ${c.four} fours, ${c.six} sixes, ${c.out} outs`}
          className="mt-3 flex flex-wrap gap-[5px]"
        >
          {[...breakdown.sequence].map((code, i) => (
            <span key={i} className={`h-[14px] w-[14px] rounded-full lg:h-[18px] lg:w-[18px] ${DOT[code]}`} />
          ))}
        </div>
      ) : (
        <p className="mt-2 text-sm text-muted">Too many balls to draw one by one. The counts are above.</p>
      )}
      <p className="mt-2 text-xs text-muted">In order, like a scorebook. {breakdown.innings} innings.</p>
    </section>
  )
}

function ResultTable({ result }: { result: AskResult }) {
  const keep = result.columns.map((c, i) => [c, i] as const).filter(([c]) => !/(^|_)id$/.test(c))
  if (result.rows.length < 2) return null
  return (
    <div>
      <div className="scroll-x">
        <table className="w-full min-w-[480px] text-left text-sm">
          <thead className="label text-[10px] text-muted">
            <tr>
              {keep.map(([c]) => (
                <th key={c} className="py-2 pr-4">{c.replace(/_/g, ' ')}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {result.rows.map((row, r) => (
              <tr key={r} className="border-t border-line">
                {keep.map(([c, i]) => (
                  <td key={c} className="py-2 pr-4">{row[i] === null ? '–' : String(row[i])}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {result.row_count > result.rows.length && (
        <p className="mt-2 text-xs text-muted">Showing {result.rows.length} of {result.row_count} rows.</p>
      )}
    </div>
  )
}

const MODE_LABEL: Record<string, string> = { stats: 'Stats from the data', text: 'Match stories and rules' }

/** "Did you mean": when the router is not sure, the user picks the mode (PRD v2 4.3). */
function ModeChips({ result }: { result: AskResult }) {
  const navigate = useNavigate()
  const chips = (result.chips ?? []).filter((c) => c in MODE_LABEL)
  if (!chips.length) return null
  return (
    <div className="mt-4">
      <p className="label text-[10px] text-muted">Answer it as</p>
      <div className="mt-2 flex flex-wrap gap-2">
        {chips.map((c) => (
          <button
            key={c}
            onClick={() => navigate(askUrl(result.question, c))}
            className="pill min-h-11 hover:bg-soft"
          >
            {MODE_LABEL[c]}
          </button>
        ))}
      </div>
    </div>
  )
}

/** The labels on the summary card: sample size, low sample, checked, coverage (method text in an InfoTip). */
function AnswerBadges({ result, ballsShown }: { result: AskResult; ballsShown: boolean }) {
  const balls = result.sample_balls
  return (
    <>
      {balls !== null && balls !== undefined && !ballsShown && (
        <Badge tone="data" title={result.sample_matches ? `${num(result.sample_matches)} matches` : undefined}>
          {num(balls)} balls
        </Badge>
      )}
      {balls !== null && balls !== undefined && balls < 30 && <Badge tone="low">Low sample</Badge>}
      {result.checked && <Badge tone="good">Checked</Badge>}
      {result.mode === 'text' && <Badge tone="info">Match stories</Badge>}
      {result.coverage_note && (
        <span className="inline-flex items-center">
          <Badge tone="warn">Coverage</Badge>
          <InfoTip label="Coverage">{result.coverage_note}</InfoTip>
        </span>
      )}
    </>
  )
}

/** Up to 3 numbers for the summary card: the big value, the compare value, then the one-row extras. */
function summaryStats(result: AskResult): Stat[] {
  const stats: Stat[] = []
  if (result.big_value) stats.push({ value: result.big_value, label: result.big_label || 'Answer' })
  if (result.compare_value) stats.push({ value: result.compare_value, label: result.compare_label })
  if (result.rows.length === 1) {
    const rate = (c: string) => /(strike_rate|^sr$|economy|average|avg|_pct$|^pct$|rate$)/.test(c)
    const cols = result.columns.map((c, i) => [c, i] as const)
    // a rate first (the answer to most questions), then the counts in column order
    for (const [c, i] of [...cols.filter(([c]) => rate(c)), ...cols.filter(([c]) => !rate(c))]) {
      const v = result.rows[0][i]
      if (typeof v !== 'number' || /(^|_)(id|season)$/.test(c) || c === result.big_column || c === result.compare_column) continue
      stats.push({ value: Number.isInteger(v) ? num(v) : String(v), label: c.replace(/_/g, ' ') })
    }
  }
  return stats.slice(0, 3)
}

function Answer({ result }: { result: AskAnswer }) {
  const [flagged, setFlagged] = useState(false)
  const [copied, setCopied] = useState(false)
  const stats = summaryStats(result)
  const many = result.rows.length > 1
  // The summary card has 1 sentence (U1). The other sentences of the answer are one tap away.
  const [first, ...more] = (result.sentence || '').split(/(?<=[.!?])\s+(?=[A-Z])/)
  // With numbers on the card, a long sentence (over 30 words; template sentences are at most 25) goes behind
  // "Full answer" (U1: 1 short sentence on the summary card).
  const cardSentence = stats.length && first.split(/\s+/).length > 30 ? '' : first
  const fullHidden = more.length > 0 || (!!first && !cardSentence)
  const ballsShown = stats.some((s) => /ball/i.test(s.label))
  const flag = async () => {
    if (!result.query_id) return
    await postJson(`/api/ask/${result.query_id}/flag`)
    setFlagged(true)
  }
  const copy = async () => {
    await navigator.clipboard?.writeText(window.location.href)
    setCopied(true)
  }
  // Small text actions: in "How we got this" when there is SQL (U1: one main action on the card).
  const actions = (
    <div className="mt-2 flex flex-wrap gap-1">
      {result.can_export && result.query_id && (
        <a href={`/api/ask/${result.query_id}/export.csv`} className="label flex min-h-11 items-center px-2 text-[10px] underline-offset-4 hover:underline">
          Download CSV
        </a>
      )}
      {result.query_id && (
        <button
          onClick={flag}
          disabled={flagged}
          className="label min-h-11 px-2 text-[10px] underline-offset-4 hover:underline disabled:opacity-60"
        >
          {flagged ? 'Thanks. An admin will check it.' : 'Wrong answer? Tell us'}
        </button>
      )}
    </div>
  )
  return (
    <Page className="pt-1 pb-8 lg:pb-10">
      <h1 className="sr-only">{result.title || result.question}</h1>
      <SummaryCard
        tone="blue"
        kicker={ROUTE_LABEL[result.route]}
        stats={stats.length ? (stats as [Stat] | [Stat, Stat] | [Stat, Stat, Stat]) : undefined}
        sentence={cardSentence || undefined}
        badges={<AnswerBadges result={result} ballsShown={ballsShown} />}
        action={
          <button onClick={copy} className="btn btn-hero">
            {copied ? 'Link copied' : 'Copy link'}
          </button>
        }
      />
      <ModeChips result={result} />
      {result.chart && <Chart spec={result.chart} title="" className="mt-4" />}
      {!result.chart && many && (
        <section className="mt-6">
          <h2 className="label text-[11px]">The full result</h2>
          <div className="mt-2">
            <ResultTable result={result} />
          </div>
        </section>
      )}
      <div className="mt-6">
        {fullHidden && (
          <Details summary="Full answer">
            <p className="text-[15px] leading-snug">{result.sentence}</p>
          </Details>
        )}
        {result.breakdown && result.breakdown.balls > 0 && (
          <Details summary={`All ${num(result.breakdown.balls)} balls`}>
            <BallStrip breakdown={result.breakdown} />
          </Details>
        )}
        {result.chart && many && (
          <Details summary="Full result" count={result.row_count}>
            <ResultTable result={result} />
          </Details>
        )}
        {result.citations?.length > 0 && (
          <Details summary="Sources" count={result.citations.length}>
            <ShowMore
              items={result.citations}
              className="list-decimal space-y-1 pl-5 text-sm"
              render={(c) => (
                <>
                  {c.url ? (
                    <a href={c.url} target="_blank" rel="noopener noreferrer" className="underline underline-offset-2 hover:text-volt">
                      {c.label}
                    </a>
                  ) : (
                    c.label
                  )}{' '}
                  <span className="text-xs text-muted">({c.licence})</span>
                </>
              )}
            />
          </Details>
        )}
        {result.sql && (
          <Details summary="How we got this">
            <p className="text-xs text-muted">Ran as crease_ask (read-only) in {result.ms} ms</p>
            <pre className="dark scroll-x mt-2 rounded-tile bg-ink p-4 font-mono text-[12px] leading-relaxed whitespace-pre-wrap text-fg">
              {result.sql}
            </pre>
            {result.balls_sql && (
              <>
                <p className="label mt-3 text-[10px] text-muted">Analyst: the SQL behind the sample</p>
                <pre className="dark scroll-x mt-2 rounded-tile bg-ink p-4 font-mono text-[12px] leading-relaxed whitespace-pre-wrap text-fg">{result.balls_sql}</pre>
              </>
            )}
            {actions}
          </Details>
        )}
        {!result.sql && actions}
      </div>
    </Page>
  )
}

export default function Ask() {
  const [params] = useSearchParams()
  const { key: visit } = useLocation() // changes when the same question is asked again
  const question = params.get('q') ?? ''
  const mode = (params.get('mode') as 'stats' | 'text' | null) ?? undefined
  const draft = params.get('draft') ?? '' // "Ask about him": fill the box, do not ask yet
  // ?q= alone only fills the box (links from other pages must not spend a question). go=1 asks at once.
  const go = params.get('go') === '1'
  const asking = go && question.trim().length >= 3
  const [result, setResult] = useState<AskAnswer | null>(null)
  const [error, setError] = useState('')
  const asked = useRef('')
  const { refresh } = useAuth()
  useEffect(() => {
    const key = `${mode ?? ''}:${question}`
    if (!asking || asked.current === key) return
    asked.current = key // React dev mode runs effects twice; ask once
    setResult(null)
    setError('')
    postJson<AskAnswer>('/api/ask', { question, mode })
      .then((answer) => {
        if (asked.current !== key) return // a newer question was asked; this reply is late
        setResult(answer)
        if (answer.route === 'model' || answer.status === 'quota') refresh() // the quota bar changed
      })
      .catch((e: Error) => {
        if (asked.current !== key) return
        asked.current = '' // so that the same question can be tried again
        setError(e.message)
      })
  }, [asking, question, mode, refresh, visit])
  return (
    <>
      <Page className="pt-4 pb-3 lg:pt-6">
        {!(asking && result) && <h1 className="sr-only">Ask a cricket question</h1>}
        <AskForm initial={question || draft} compact />
      </Page>
      {!asking && (
        <Page>
          <Empty>
            {question.trim().length >= 3 || draft.trim()
              ? 'Check the question, then press Ask.'
              : "Type a question about men's T20 cricket, then press Ask."}
          </Empty>
        </Page>
      )}
      {asking && !result && !error && <Loading label="Asking" />}
      {asking && error && (
        <Page>
          <div role="alert" className="card my-6 border-l-4 border-l-red p-4 text-sm text-fg">Ask is not answering right now ({error}). Try again soon.</div>
        </Page>
      )}
      {asking && result && (result.status === 'ok' || result.status === 'no_rows') && <Answer result={result} />}
      {asking && result && !['ok', 'no_rows'].includes(result.status) && (
        <Page className="py-6">
          <div role="status" className="hero hero-soft p-[18px] lg:p-[22px]">
            <p className="label text-[11px] text-volt">
              {result.status === 'sign_in' ? 'Sign in to ask' : result.status === 'quota' ? 'No new questions left today' : result.status === 'cap' ? 'Model budget used up today' : 'No answer'}
            </p>
            <p className="mt-2 max-w-[60ch] text-[17px] leading-snug font-semibold">{result.message || 'Ask could not answer this one.'}</p>
            <ModeChips result={result} />
            {result.status === 'cap' && <p className="mt-3 text-sm text-muted">Try a popular question: {CHIPS.join(', ')}.</p>}
            {result.status === 'sign_in' && (
              <>
                <div className="mt-4 flex flex-wrap gap-2">
                  <Link
                    to={`/signin?next=${encodeURIComponent(`/ask?q=${encodeURIComponent(question)}`)}`}
                    className="btn btn-primary"
                  >
                    Sign in
                  </Link>
                  <Link
                    to={`/signup?next=${encodeURIComponent(`/ask?q=${encodeURIComponent(question)}`)}`}
                    className="flex min-h-12 items-center px-2 text-[14px] font-bold underline underline-offset-4"
                  >
                    Create a free account
                  </Link>
                </div>
                <p className="mt-3 text-sm text-muted">Or try a popular question: {CHIPS.join(', ')}.</p>
              </>
            )}
          </div>
        </Page>
      )}
    </>
  )
}
