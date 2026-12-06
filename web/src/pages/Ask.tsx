// Ask answer page (F7): big number + one sentence + result table (up to 20 rows) + the SQL used.
// The answer sentence is model output: it is shown as plain text, never as HTML.
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useLocation, Link, useNavigate, useSearchParams } from 'react-router-dom'
import { postJson, type AskResult } from '../lib/api'
import { useAuth } from '../lib/auth'
import { num } from '../lib/format'
import { Empty, Loading, Page, Tag } from '../components/ui'

export const CHIPS = ['Fastest at the death', 'Who gets Kohli out?', 'Chasing at Wankhede']

const ROUTE_LABEL: Record<AskResult['route'], string> = {
  saved: 'Saved answer · no login needed',
  template: 'Popular question · no login needed',
  model: 'New question · answered by Ask',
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
      <form onSubmit={submit} className="flex h-14 max-w-[680px]" role="search" aria-label="Ask a question">
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={300}
          placeholder="Who scores fastest at the death?"
          aria-label="Ask a cricket question"
          className="min-w-0 flex-1 bg-white px-4 text-[15px] text-ink placeholder:text-[#6b7280] focus:outline-none"
        />
        <button type="submit" className="display w-24 bg-volt text-[22px] text-ink uppercase lg:w-28 lg:text-[26px]">
          Ask
        </button>
      </form>
      {!compact && (
        <div className="mt-3 flex flex-wrap gap-2">
          {CHIPS.map((chip) => (
            <button
              key={chip}
              onClick={() => go(chip)}
              className="min-h-11 border border-line-strong px-3 text-[13px] font-semibold text-paper hover:border-paper"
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
    <section className="mt-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h2 className="display text-[26px] uppercase lg:text-[40px]">
          {breakdown.sequence ? `All ${num(breakdown.balls)} balls, in order` : `${num(breakdown.balls)} balls`}
        </h2>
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
      <p className="mt-2 text-xs text-muted">Read left to right like a scorebook. {breakdown.innings} innings.</p>
    </section>
  )
}

function ResultTable({ result }: { result: AskResult }) {
  const keep = result.columns.map((c, i) => [c, i] as const).filter(([c]) => !/(^|_)id$/.test(c))
  if (result.rows.length < 2) return null
  return (
    <section className="mt-8">
      <h2 className="display text-[26px] uppercase lg:text-[32px]">The full result</h2>
      <div className="scroll-x mt-3">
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
    </section>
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
            className="min-h-11 border border-line-strong px-3 text-[13px] font-semibold hover:border-paper"
          >
            {MODE_LABEL[c]}
          </button>
        ))}
      </div>
    </div>
  )
}

/** Sample, coverage note, checks and citations under the answer sentence. */
function AnswerFacts({ result }: { result: AskResult }) {
  return (
    <div className="mt-4 max-w-[820px] space-y-3">
      <div className="flex flex-wrap gap-2">
        {result.sample_balls !== null && result.sample_balls !== undefined && (
          <Tag tone="green">
            Sample: {num(result.sample_balls)} balls{result.sample_matches ? `, ${num(result.sample_matches)} matches` : ''}
          </Tag>
        )}
        {result.sample_balls !== null && result.sample_balls !== undefined && result.sample_balls < 30 && <Tag>Low sample</Tag>}
        {result.checked && <Tag tone="green">Every number checked against the data</Tag>}
        {result.mode === 'text' && <Tag>From match stories and rules</Tag>}
      </div>
      {result.coverage_note && (
        <p role="note" className="border-l-4 border-amber pl-3 text-sm text-paper">
          {result.coverage_note}
        </p>
      )}
      {result.citations?.length > 0 && (
        <section>
          <h2 className="label text-[11px]">Sources</h2>
          <ol className="mt-1 list-decimal space-y-1 pl-5 text-sm">
            {result.citations.map((c, i) => (
              <li key={i}>
                {c.url ? (
                  <a href={c.url} target="_blank" rel="noopener noreferrer" className="underline hover:text-volt">
                    {c.label}
                  </a>
                ) : (
                  c.label
                )}{' '}
                <span className="text-xs text-muted">({c.licence})</span>
              </li>
            ))}
          </ol>
        </section>
      )}
      {result.balls_sql && (
        <details className="bg-surface p-3 text-sm">
          <summary className="label cursor-pointer text-[11px]">Analyst: the SQL behind the sample</summary>
          <pre className="scroll-x mt-2 font-mono text-[12px] whitespace-pre-wrap">{result.balls_sql}</pre>
        </details>
      )}
      <ModeChips result={result} />
    </div>
  )
}

function Answer({ result }: { result: AskResult }) {
  const [flagged, setFlagged] = useState(false)
  const [copied, setCopied] = useState(false)
  const one = result.rows.length === 1
  const extras = one
    ? result.columns
        .map((c, i) => [c, result.rows[0][i]] as const)
        .filter(([c, v]) => typeof v === 'number' && !/(^|_)(id|season)$/.test(c) && c !== result.big_column && c !== result.compare_column)
        .slice(0, 5)
    : []
  const flag = async () => {
    if (!result.query_id) return
    await postJson(`/api/ask/${result.query_id}/flag`)
    setFlagged(true)
  }
  const copy = async () => {
    await navigator.clipboard?.writeText(window.location.href)
    setCopied(true)
  }
  return (
    <>
      <section className="relative overflow-hidden bg-blue">
        <Page className="relative py-6 lg:py-12">
          <p className="label text-[11px] text-white/80">{ROUTE_LABEL[result.route]}</p>
          <p className="mt-2 text-[17px] font-semibold lg:text-[20px]">{result.question}</p>
          {result.title !== result.question && (
            <h1 className="display mt-3 text-[48px] uppercase lg:text-[96px]">{result.title}</h1>
          )}
          {result.big_value && (
            <div className="mt-5 flex flex-wrap gap-3">
              <div className="bg-volt px-5 py-4 text-ink">
                <p className="label text-[11px]">{result.big_label}</p>
                <p className="display text-[72px] lg:text-[112px]">{result.big_value}</p>
              </div>
              {result.compare_value && (
                <div className="self-end bg-white px-5 py-4 text-ink">
                  <p className="label text-[11px]">{result.compare_label}</p>
                  <p className="display text-[40px] lg:text-[60px]">{result.compare_value}</p>
                </div>
              )}
            </div>
          )}
        </Page>
      </section>
      {extras.length > 0 && (
        <dl className="scroll-x flex bg-ink">
          {extras.map(([c, v]) => (
            <div key={c} className="flex shrink-0 items-baseline gap-2 border-r-2 border-volt px-4 py-3 last:border-r-0 lg:px-6">
              <dd className="display text-[30px] lg:text-[40px]">{Number.isInteger(v) ? num(v as number) : String(v)}</dd>
              <dt className="label text-[10px] text-muted">{c.replace(/_/g, ' ')}</dt>
            </div>
          ))}
        </dl>
      )}
      <Page className="py-6">
        {result.sentence && <p className="max-w-[820px] text-[18px] leading-snug lg:text-[24px]">{result.sentence}</p>}
        <AnswerFacts result={result} />
        {result.breakdown && result.breakdown.balls > 0 && <BallStrip breakdown={result.breakdown} />}
        <ResultTable result={result} />
        {result.sql && (
          <section className="mt-8 bg-surface p-4 lg:p-6">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h2 className="label text-[11px]">How we got this · read-only</h2>
              <p className="text-xs text-muted">Ran as crease_ask (read-only) in {result.ms} ms</p>
            </div>
            <pre className="scroll-x mt-3 bg-black p-4 font-mono text-[12px] leading-relaxed whitespace-pre-wrap text-paper">
              {result.sql}
            </pre>
          </section>
        )}
        <div className="mt-4 flex flex-wrap gap-2">
          <button onClick={copy} className="display h-12 bg-white px-5 text-[20px] text-ink uppercase">
            {copied ? 'Link copied' : 'Copy link'}
          </button>
          {result.can_export && result.query_id && (
            <a href={`/api/ask/${result.query_id}/export.csv`} className="label flex h-12 items-center border border-paper px-4 text-[12px]">
              Download CSV
            </a>
          )}
          {result.query_id && (
            <button
              onClick={flag}
              disabled={flagged}
              className="h-12 border border-paper px-5 text-sm font-semibold disabled:opacity-60"
            >
              {flagged ? 'Thanks. An admin will check it.' : 'Wrong answer? Tell us'}
            </button>
          )}
        </div>
      </Page>
    </>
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
  const [result, setResult] = useState<AskResult | null>(null)
  const [error, setError] = useState('')
  const asked = useRef('')
  const { refresh } = useAuth()
  useEffect(() => {
    const key = `${mode ?? ''}:${question}`
    if (!asking || asked.current === key) return
    asked.current = key // React dev mode runs effects twice; ask once
    setResult(null)
    setError('')
    postJson<AskResult>('/api/ask', { question, mode })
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
      <Page className="py-4">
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
          <div role="alert" className="border border-orange p-4 text-sm text-orange">Ask is not answering right now ({error}). Try again soon.</div>
        </Page>
      )}
      {asking && result && (result.status === 'ok' || result.status === 'no_rows') && <Answer result={result} />}
      {asking && result && !['ok', 'no_rows'].includes(result.status) && (
        <Page className="py-6">
          <div role="status" className="bg-surface p-5">
            <p className="label text-[11px] text-volt">
              {result.status === 'sign_in' ? 'Sign in to ask' : result.status === 'quota' ? 'No new questions left today' : result.status === 'cap' ? 'Model budget used up today' : 'No answer'}
            </p>
            <p className="mt-2 text-[17px]">{result.message || 'Ask could not answer this one.'}</p>
            <ModeChips result={result} />
            {result.status === 'cap' && <p className="mt-3 text-sm text-muted">Try a popular question: {CHIPS.join(', ')}.</p>}
            {result.status === 'sign_in' && (
              <>
                <div className="mt-4 flex flex-wrap gap-2">
                  <Link
                    to={`/signin?next=${encodeURIComponent(`/ask?q=${encodeURIComponent(question)}`)}`}
                    className="display flex h-12 items-center bg-volt px-5 text-[22px] text-ink uppercase"
                  >
                    Sign in
                  </Link>
                  <Link
                    to={`/signup?next=${encodeURIComponent(`/ask?q=${encodeURIComponent(question)}`)}`}
                    className="label flex h-12 items-center border border-line-strong px-4 text-[12px] hover:border-paper"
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
