// Admin (F9): data health and the Ask review queue. Spotlight look (spec v2): follows the dark or light theme.
// Question text and SQL come from users and the model: React renders them as plain text, never HTML.
import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import {
  ApiError,
  getFresh,
  postJson,
  type Health,
  type Review,
  type ReviewItem,
  type ReviewKind,
  type SqlTest,
} from '../lib/api'
import { useAuth } from '../lib/auth'
import { num, nyTime, plural } from '../lib/format'
import { Logo } from '../components/Layout'
import { AdminAuction, AdminCoverage, AdminEvals, AdminSettings, AdminUsers } from './AdminOps'
import { Details } from '../ui'

// Spotlight look (spec v2 section 6): theme colours, cards and the table style. The sections keep their order.
const MUTED = 'text-muted'
const RULE = 'border-line'
const NAV = 'flex min-h-11 items-center rounded-btn px-3 text-[13px] font-bold text-muted hover:bg-soft hover:text-fg'
const FIELD = 'field mt-2 h-[50px] text-[16px]'

function Shell({ children }: { children: ReactNode }) {
  const { signOut } = useAuth()
  const navigate = useNavigate()
  return (
    <div className="min-h-screen bg-bg text-fg">
      <header className="border-b border-line bg-card">
        <div className="mx-auto flex min-h-16 w-full max-w-[1440px] flex-wrap items-center gap-x-6 gap-y-2 px-4 py-2 lg:px-8">
          <Logo />
          <nav aria-label="Admin" className="flex flex-wrap items-center gap-1">
            <a href="#health" className={NAV}>Data health</a>
            <a href="#review" className={NAV}>Ask review</a>
            <a href="#coverage" className={NAV}>Coverage</a>
            <a href="#users" className={NAV}>Users</a>
            <a href="#settings" className={NAV}>Quotas and cap</a>
            <a href="#evals" className={NAV}>Evals</a>
            <a href="#auction" className={NAV}>Auction</a>
            <Link to="/" className={NAV}>View site</Link>
          </nav>
          <button
            onClick={async () => {
              navigate('/', { replace: true }) // leave first, so this page does not send you to sign-in
              await signOut()
            }}
            className="btn btn-secondary ml-auto min-h-11 text-sm"
          >
            Sign out
          </button>
        </div>
      </header>
      <main id="main" className="mx-auto w-full max-w-[1384px] px-4 pb-20 lg:px-8">{children}</main>
    </div>
  )
}

function Heading({ step, children, id }: { step: string; children: ReactNode; id: string }) {
  return (
    <div id={id} className="scroll-mt-4 border-b border-line pt-10 pb-4">
      <p className="label text-[12px] text-muted">Admin · {step}</p>
      <h1 className="display mt-2 text-[34px] uppercase lg:text-[52px]">{children}</h1>
    </div>
  )
}

const TILE_TOP = { blue: 'border-t-blue', green: 'border-t-green', orange: 'border-t-orange', volt: 'border-t-volt' }

function Tile({ label, value, note, top }: { label: string; value: string; note: string; top: keyof typeof TILE_TOP }) {
  return (
    <div className={`card border-t-4 p-[18px] lg:p-[22px] ${TILE_TOP[top]}`}>
      <p className="label text-[11px]">{label}</p>
      <p className="display mt-3 text-[48px] lg:text-[44px] xl:text-[56px]">{value}</p>
      <p className={`mt-2 text-[13px] ${MUTED}`}>{note}</p>
    </div>
  )
}

function DataHealth() {
  const [health, setHealth] = useState<Health | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    getFresh<Health>('/api/admin/health').then(setHealth).catch((e: Error) => setError(e.message))
  }, [])
  if (error) return <p role="alert" className="card mt-6 border-l-4 border-l-red p-4 text-fg">Data health did not load: {error}</p>
  if (!health) return <p className={`mt-6 ${MUTED}`}>Counting balls…</p>
  const { total, checks } = health
  const passed = checks.filter((c) => c.result === 'PASS').length
  const noLocation = health.by_competition.filter((c) => c.with_location === 0).map((c) => c.comp)
  const today = health.ask_today
  const warehouse = health.data_source === 'warehouse'
  return (
    <>
      <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Tile top="blue" label="Balls loaded" value={num(total.balls)}
          note={`${num(total.matches)} matches · ${health.competitions} competitions`} />
        <Tile top="green" label="Data checks" value={checks.length ? `${passed}/${checks.length}` : '–'}
          note={checks.length === 0 ? 'No load recorded yet' : warehouse ? 'Checks of the October load into Postgres' : passed === checks.length ? 'All pass after the last load' : `${checks.length - passed} fail after the last load`} />
        <Tile top="orange" label="Balls with location" value={`${num((total.with_location * 100) / Math.max(total.balls, 1), 1)}%`}
          note={`${num(total.with_location)} balls${noLocation.length ? ` · none for ${noLocation.join(', ')} yet` : ''}`} />
        <Tile top="volt" label="Ask questions today" value={num(today.asked)}
          note={`${num(today.new_questions)} new · ${num(today.failed)} failed · ${num(today.flagged)} flagged`} />
      </div>

      <div className="mt-12 flex flex-wrap items-end justify-between gap-2">
        <h2 className="display text-[24px] uppercase lg:text-[30px]">Balls by competition</h2>
        <p className={`text-[13px] ${MUTED}`}>{warehouse ? 'From the DuckDB warehouse, the data of every page' : 'From deliveries'} · location from cricreadR</p>
      </div>
      <div className="card scroll-x mt-3">
        <table className="w-full min-w-[640px] text-left text-[14px]">
          <thead className="label border-b border-line text-[11px] text-muted">
            <tr>
              <th className="px-3 py-3">Competition</th>
              <th className="px-3 py-3 text-right">Matches</th>
              <th className="px-3 py-3 text-right">Balls</th>
              <th className="px-3 py-3 text-right">With location</th>
            </tr>
          </thead>
          <tbody>
            {health.by_competition.map((c) => (
              <tr key={c.comp} className={`border-b ${RULE} last:border-b-0`}>
                <td className="px-3 py-3 font-semibold">{c.name}</td>
                <td className="px-3 py-3 text-right tabular-nums">{num(c.matches)}</td>
                <td className="px-3 py-3 text-right tabular-nums">{num(c.balls)}</td>
                <td className="px-3 py-3 text-right tabular-nums">
                  {c.with_location ? `${num(c.with_location)} (${num((c.with_location * 100) / c.balls, 1)}%)` : 'None'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <details className="card mt-6">
        <summary className="label flex min-h-12 cursor-pointer items-center px-4 py-3 text-[12px] lg:px-[22px]">The {checks.length} checks {warehouse ? 'of the October load into Postgres' : 'from the last load'}</summary>
        <ol className="divide-y divide-line border-t border-line">
          {checks.map((c) => (
            <li key={c.check_no} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2 text-sm lg:px-[22px]">
              <span className={`label rounded-full px-2 py-0.5 text-[10px] text-white ${c.result === 'PASS' ? 'bg-green' : 'bg-red'}`}>{c.result}</span>
              <span>{c.check_no}. {c.name}</span>
              {c.detail && <span className={MUTED}>({c.detail})</span>}
            </li>
          ))}
        </ol>
      </details>

      <section className="card mt-8 p-[18px] lg:p-[22px]">
        <div className="flex flex-wrap items-center gap-4">
          <h2 className="display text-[24px] uppercase lg:text-[30px]">Data loads</h2>
          <p className={`flex-1 text-[13px] ${MUTED}`}>
            {warehouse
              ? 'This list is the log of the loads into Postgres (db/load.py). The live data is the warehouse inside the API image; new data needs a new image.'
              : 'Loads run from the command line (db/load.py), not from this page.'}
          </p>
        </div>
        <ul className="mt-4 space-y-2">
          {health.runs.map((run) => (
            <li key={run.run_id} className="flex flex-wrap items-center gap-x-6 gap-y-1 rounded-tile bg-soft px-4 py-3 text-sm">
              <span className="font-bold">{nyTime(run.started_at)}</span>
              <span className="flex-1">{run.source}</span>
              <span>{num(run.matches_added)} matches</span>
              <span>{num(run.deliveries_added)} balls</span>
              <span className={`label rounded-full px-2.5 py-1 text-[10px] ${run.status === 'pass' ? 'bg-volt text-ink' : 'bg-red text-white'}`}>
                {run.status === 'pass' ? 'Pass' : run.status === 'fail' ? 'Fail' : 'Running'}
              </span>
            </li>
          ))}
        </ul>
      </section>
    </>
  )
}

const KINDS: { kind: ReviewKind; label: string }[] = [
  { kind: 'all', label: 'All open' },
  { kind: 'failed', label: 'Failed' },
  { kind: 'no_rows', label: 'No rows' },
  { kind: 'time_limit', label: 'Time limit' },
  { kind: 'flagged', label: 'Flagged' },
  { kind: 'refused', label: 'Refused' },
]

function StatusTag({ item }: { item: ReviewItem }) {
  const [text, style] = item.flagged_wrong
    ? ['Flagged', 'bg-volt text-ink']
    : item.status === 'no_rows'
      ? ['No rows', 'bg-orange text-ink']
      : item.status === 'time_limit'
        ? ['Time limit', 'bg-red text-white']
        : item.status === 'refused'
          ? ['Refused', 'bg-[#5c6170] text-white']
          : ['Failed', 'bg-red text-white']
  return (
    <span className={`label inline-block rounded-full px-3 py-1 text-[10px] ${style}`}>{text}</span>
  )
}

function ResultPreview({ test }: { test: SqlTest }) {
  if (test.status === 'no_rows') return <p className="mt-3 text-sm">The SQL ran and returned no rows.</p>
  return (
    <div className="scroll-x mt-3 max-h-80 overflow-y-auto rounded-tile border border-line">
      <table className="w-full text-left text-xs">
        <thead className="sticky top-0 bg-soft text-fg">
          <tr>{test.columns.map((c) => <th key={c} className="px-2 py-2 font-mono">{c}</th>)}</tr>
        </thead>
        <tbody>
          {test.rows.map((row, i) => (
            <tr key={i} className={`border-t ${RULE}`}>
              {row.map((v, j) => <td key={j} className="px-2 py-1.5 font-mono">{v === null ? '–' : String(v)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
      <p className={`px-2 py-1 text-xs ${MUTED}`}>
        {plural(test.row_count, 'row')} in {test.ms} ms{test.row_count > test.rows.length ? ` · first ${test.rows.length} shown` : ''}
      </p>
    </div>
  )
}

function ReviewCard({ item, onDone }: { item: ReviewItem; onDone: (message: string) => void }) {
  const [open, setOpen] = useState(false)
  const [sql, setSql] = useState(item.sql_text ?? '')
  const [test, setTest] = useState<SqlTest | null>(null)
  const [testedSql, setTestedSql] = useState('')
  const [sentence, setSentence] = useState(item.saved_template ?? '')
  const [big, setBig] = useState(item.saved_shape?.big_number ?? '')
  const [unit, setUnit] = useState(item.saved_shape?.unit ?? '')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const tested = test !== null && testedSql === sql

  const call = async (work: () => Promise<void>) => {
    setError('')
    setBusy(true)
    try {
      await work()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The request failed. Try again.')
    } finally {
      setBusy(false)
    }
  }
  const runTest = () =>
    call(async () => {
      const result = await postJson<SqlTest>(`/api/admin/review/${item.query_id}/test`, { sql })
      setTest(result)
      setTestedSql(sql)
      if (!result.columns.includes(big)) setBig(result.columns.find((c) => /rate|economy|average|runs|wickets|percent/.test(c)) ?? '')
    })
  const approve = () =>
    call(async () => {
      const done = await postJson<{ example_id: number; fixed: number[]; sentence: string }>(
        `/api/admin/review/${item.query_id}/approve`,
        { sql, answer_template: sentence, big_number: big, unit },
      )
      onDone(`Approved as example ${done.example_id}. ${plural(done.fixed.length, 'open question')} fixed.${done.sentence ? ` Answer: ${done.sentence}` : ''}`)
    })
  const dismiss = () =>
    call(async () => {
      await postJson(`/api/admin/review/${item.query_id}/dismiss`)
      onDone('Dismissed.')
    })

  return (
    <li className="card p-[18px] lg:p-[22px]">
      <div className="flex flex-col gap-4 lg:flex-row">
        <div className="min-w-0 flex-1">
          <div className={`flex flex-wrap items-center gap-2 text-[13px] ${MUTED}`}>
            <StatusTag item={item} />
            <span>
              {nyTime(item.created_at)} · {item.signed_in ? 'signed-in user' : 'guest'} · {item.route}
              {item.flagged_wrong && ' · pressed "Wrong answer"'}
            </span>
          </div>
          <p className="mt-3 text-[18px] font-bold lg:text-[20px]">“{item.question}”</p>
          {item.sql_text && (
            <pre className="dark mt-3 overflow-x-auto rounded-tile bg-ink p-3 font-mono text-[12px] leading-relaxed whitespace-pre-wrap text-fg">
              {item.sql_text}
            </pre>
          )}
          {item.error_text && <p className={`mt-2 text-[13px] ${MUTED}`}>{item.error_text}</p>}
        </div>
        <div className="flex shrink-0 flex-row flex-wrap gap-2 lg:w-[200px] lg:flex-col">
          <button onClick={() => setOpen(!open)} aria-expanded={open}
            className="btn btn-secondary min-h-11 flex-1 px-3 text-sm lg:flex-none">
            {open ? 'Close editor' : 'Write correct SQL'}
          </button>
          <button
            onClick={() => (tested ? approve() : setOpen(true))}
            disabled={busy}
            className="btn btn-primary min-h-11 flex-1 px-3 text-sm lg:flex-none"
          >
            Approve as example
          </button>
          <button onClick={dismiss} disabled={busy} className="min-h-11 flex-1 rounded-btn px-3 text-sm underline hover:bg-soft disabled:opacity-50 lg:flex-none">
            Dismiss
          </button>
        </div>
      </div>

      {open && (
        <div className="mt-4 border-t border-line pt-4">
          <label className="block">
            <span className="label text-[11px]">Correct SQL (one SELECT; the same check as Ask)</span>
            <textarea
              value={sql}
              onChange={(e) => setSql(e.target.value)}
              rows={7}
              spellCheck={false}
              className="dark mt-2 w-full rounded-tile border border-line bg-ink p-3 font-mono text-[12px] text-fg"
            />
          </label>
          <button onClick={runTest} disabled={busy || sql.trim().length < 10}
            className="btn mt-2 min-h-11 bg-blue px-4 text-sm text-white">
            {busy ? 'Running…' : 'Test SQL'}
          </button>
          {test && <ResultPreview test={test} />}
          {tested && (
            <div className="mt-4 grid gap-3 lg:grid-cols-[1fr_200px_200px]">
              <label className="block">
                <span className="label text-[11px]">Answer sentence: use {'{column}'} for first-row values</span>
                <input value={sentence} onChange={(e) => setSentence(e.target.value)} maxLength={500}
                  placeholder={test.columns.length ? `{${test.columns[0]}} …` : ''}
                  className={FIELD} />
              </label>
              <label className="block">
                <span className="label text-[11px]">Big number column</span>
                <select value={big} onChange={(e) => setBig(e.target.value)} className={FIELD}>
                  <option value="">None</option>
                  {test.columns.map((c) => <option key={c} value={c}>{c}</option>)}
                </select>
              </label>
              <label className="block">
                <span className="label text-[11px]">Unit</span>
                <input value={unit} onChange={(e) => setUnit(e.target.value)} maxLength={64} placeholder="strike rate"
                  className={FIELD} />
              </label>
            </div>
          )}
          {tested && (
            <button onClick={approve} disabled={busy}
              className="btn btn-primary mt-3 min-h-11 px-4 text-sm">
              Approve as example
            </button>
          )}
          {!tested && <p className={`mt-2 text-xs ${MUTED}`}>Test the SQL first. Approve unlocks after a good test.</p>}
        </div>
      )}
      {error && <p role="alert" className="mt-3 rounded-tile border border-line border-l-4 border-l-red p-3 text-sm text-fg">{error}</p>}
    </li>
  )
}

const REVIEW_SHOWN = 5

function AskReview() {
  const [kind, setKind] = useState<ReviewKind>('all')
  const [review, setReview] = useState<Review | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [allItems, setAllItems] = useState(false) // the phone page was 35,000 px tall with 22 open items
  const load = useCallback((k: ReviewKind) => {
    getFresh<Review>(`/api/admin/review?kind=${k}`).then(setReview).catch((e: Error) => setError(e.message))
  }, [])
  useEffect(() => load(kind), [kind, load])
  return (
    <>
      <p className="mt-6 max-w-[70ch] text-[15px] leading-relaxed text-fg">
        Questions that failed, came back empty, hit the time limit, were refused by the model or were flagged. Write
        the correct SQL once and approve it: the same question then gets the fixed answer for free, and Ask uses it as
        an example for similar questions.
      </p>
      <div className="mt-6 flex flex-wrap gap-2" role="group" aria-label="Show">
        {KINDS.map(({ kind: k, label }) => (
          <button key={k} onClick={() => setKind(k)} aria-pressed={kind === k}
            className="pill min-h-11">
            {label}{review ? ` ${review.counts[k]}` : ''}
          </button>
        ))}
      </div>
      {notice && <p role="status" className="mt-4 rounded-card bg-volt p-3 text-sm font-semibold text-ink">{notice}</p>}
      {error && <p role="alert" className="card mt-4 border-l-4 border-l-red p-4 text-fg">The review queue did not load: {error}</p>}
      {!review && !error && <p className={`mt-6 ${MUTED}`}>Loading…</p>}
      {review && review.items.length === 0 && <p className="card mt-6 p-6 text-center text-muted">Nothing to review here.</p>}
      {review && review.items.length > 0 && (
        <ul className="mt-6 space-y-4">
          {(allItems ? review.items : review.items.slice(0, REVIEW_SHOWN)).map((item) => (
            <ReviewCard key={item.query_id} item={item} onDone={(message) => { setNotice(message); load(kind) }} />
          ))}
        </ul>
      )}
      {review && !allItems && review.items.length > REVIEW_SHOWN && (
        <button type="button" onClick={() => setAllItems(true)} className="btn btn-secondary mt-3">
          Show all {review.items.length}
        </button>
      )}
    </>
  )
}

export default function Admin() {
  const { user, ready } = useAuth()
  if (!ready) return <div className="min-h-screen bg-bg" />
  if (!user) return <Navigate to="/signin?next=/admin" replace />
  if (user.role !== 'admin') {
    return (
      <div className="min-h-screen bg-bg p-8 text-fg">
        <h1 className="display text-[34px] uppercase lg:text-[52px]">Admins only</h1>
        <p className="mt-2 text-muted">This account is not an admin. <Link to="/" className="text-volt underline">Back to Crease</Link></p>
      </div>
    )
  }
  return (
    <Shell>
      <Heading step="Data" id="health">Data health</Heading>
      <DataHealth />
      <Heading step="Ask" id="review">Ask review</Heading>
      <AskReview />
      {/* Closed until tapped: open, the phone page was 30,000 px tall (user review 9 Dec, item 23) */}
      <Heading step="Data" id="coverage">Coverage</Heading>
      <Details summary="Show coverage"><AdminCoverage /></Details>
      <Heading step="People" id="users">Users and roles</Heading>
      <AdminUsers />
      <Heading step="Limits" id="settings">Quotas and cap</Heading>
      <Details summary="Show quotas and spend"><AdminSettings /></Details>
      <Heading step="Quality" id="evals">Evals</Heading>
      <Details summary="Show eval suites and runs"><AdminEvals /></Details>
      <Heading step="Auction" id="auction">Auction pool and plans</Heading>
      <Details summary="Show pool, price model and team plans"><AdminAuction /></Details>
    </Shell>
  )
}
