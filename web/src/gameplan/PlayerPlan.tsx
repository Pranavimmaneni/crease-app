// The "Player plan" tab of the game plan page (plan v3 W-9, W-17, W-61): a plan against one batter.
// POST /api/gameplan/player streams the data pack (about 1 s) and then section 6 (one model call, up to 60 s).
// The pickers send IDs. The player comes from the search box (players only).
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { query, useApi, type Quota, type SearchResult } from '../lib/api'
import { seasons } from '../lib/format'
import { QuotaNotice, RequestNotice } from './Notices'
import PlayerPackView from './PlayerPackView'
import type { PackEvent, PlayerErrorEvent, PlayerPlanEvent, PlayerPlanRequest, PlayerStreamEvent } from './playerTypes'
import { readStream, type Options } from './types'

type Stop = { kind: 'quota' } | { kind: 'request'; status: number | null; message: string }

const EMPTY: PlayerPlanRequest = {
  player_id: '',
  player_name: '',
  opponent: '',
  venue: '',
  date: '',
}
const EXAMPLE: PlayerPlanRequest & { label: string } = {
  label: 'Vaibhav Suryavanshi v Sri Lanka, Rajkot, 22 Dec 2026',
  player_id: '1566',
  player_name: 'Vaibhav Suryavanshi',
  opponent: '168',
  venue: '77',
  date: '2026-12-22',
}
const field = 'h-12 w-full bg-white px-3 text-[15px] text-ink disabled:opacity-60'

function shortDate(iso: string): string {
  return new Date(`${iso}T12:00:00`).toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
  })
}

function PlayerPicker({ value, onPick, disabled }: { value: PlayerPlanRequest; onPick: (id: string, name: string) => void; disabled: boolean }) {
  const [text, setText] = useState('')
  const [q, setQ] = useState('')
  const timer = useRef<number | undefined>(undefined)
  useEffect(() => {
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setQ(text.trim()), 200)
    return () => window.clearTimeout(timer.current)
  }, [text])
  const result = useApi<SearchResult>(q.length >= 2 ? `/api/search${query({}, { q })}` : null)
  const players = q.length >= 2 ? (result.data?.players ?? []).slice(0, 6) : []
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor="pp-player" className="label text-[10px] text-muted">
        Batter {value.player_name && <span className="normal-case text-volt">· {value.player_name}</span>}
      </label>
      <input
        id="pp-player"
        type="search"
        value={text}
        disabled={disabled}
        onChange={(e) => setText(e.target.value)}
        placeholder={value.player_name ? 'Search another batter' : 'Search a batter'}
        className={field}
        autoComplete="off"
      />
      {players.length > 0 && (
        <ul className="flex flex-col gap-1" aria-label="Players">
          {players.map((p) => (
            <li key={p.player_id}>
              <button
                type="button"
                onClick={() => {
                  onPick(String(p.player_id), p.full_name)
                  setText('')
                }}
                className="flex min-h-12 w-full items-center justify-between gap-3 bg-surface px-3 py-2 text-left hover:bg-line"
              >
                <span className="font-semibold">{p.full_name}</span>
                <span className="text-right text-xs text-muted">
                  {p.main_team} · {seasons(p.first_season, p.last_season)}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function quotaLine(q: Quota | null | undefined): string {
  if (!q) return 'A failed plan is not counted.'
  // L-3: "Data pack free" is on the "Data pack only" button (title); the line keeps it only when no plan is left.
  if (q.limit === null) return 'No daily limit.'
  const left = q.left ?? 0
  if (left <= 0) return `0 of ${q.limit} plans left. Data pack free.`
  return `${left} of ${q.limit} plans left.`
}

export default function PlayerPlan({
  options,
  quota,
  refresh,
}: {
  options: Options | undefined
  quota: Quota | null | undefined
  refresh: () => void
}) {
  const [form, setForm] = useState<PlayerPlanRequest>(EMPTY)
  const [pack, setPack] = useState<PackEvent | null>(null)
  const [plan, setPlan] = useState<PlayerPlanEvent | undefined>(undefined)
  const [failed, setFailed] = useState<PlayerErrorEvent | null>(null)
  const [writing, setWriting] = useState(false)
  const [busy, setBusy] = useState(false)
  const [stop, setStop] = useState<Stop | null>(null)
  const abort = useRef<AbortController | null>(null)
  useEffect(() => () => abort.current?.abort(), [])

  const teams = options?.teams ?? []
  const venues = options?.venues ?? []
  const loading = !options
  const noneLeft = !!quota && quota.limit !== null && (quota.left ?? 0) <= 0
  const fixtures = (options?.fixtures ?? []).flatMap((f) =>
    [
      [f.team1_id, f.team1, f.team2],
      [f.team2_id, f.team2, f.team1],
    ].map(([oppId, opp, own]) => ({
      value: `${f.fixture_id}:${oppId}`,
      group: `${f.league}: ${f.team1} v ${f.team2}, ${shortDate(f.date)}, ${f.city ?? f.venue}`,
      label: `He bats for ${own} (v ${opp})`,
      pick: {
        opponent: String(oppId),
        venue: String(f.venue_id),
        date: f.date,
      },
    })),
  )
  const fixtureValue =
    fixtures.find((c) => c.pick.opponent === form.opponent && c.pick.venue === form.venue && c.pick.date === form.date)?.value ?? ''
  const set = (key: keyof PlayerPlanRequest) => (v: string) => setForm((f) => ({ ...f, [key]: v }))

  const run = useCallback(
    async (dataOnly: boolean) => {
      abort.current?.abort()
      const ctl = new AbortController()
      abort.current = ctl
      setPack(null)
      setPlan(undefined)
      setFailed(null)
      setWriting(false)
      setStop(null)
      setBusy(true)
      try {
        const response = await fetch('/api/gameplan/player', {
          method: 'POST',
          signal: ctl.signal,
          credentials: 'same-origin',
          headers: {
            'Content-Type': 'application/json',
            'X-Requested-With': 'crease',
          },
          body: JSON.stringify({
            player: form.player_id,
            opponent: form.opponent,
            venue: form.venue,
            date: form.date,
            data_only: dataOnly,
          }),
        })
        if (!response.ok) {
          const body = (await response.json().catch(() => ({}))) as {
            detail?: unknown
          }
          const detail = typeof body.detail === 'string' ? body.detail : `Request failed (${response.status}).`
          setStop(response.status === 429 ? { kind: 'quota' } : { kind: 'request', status: response.status, message: detail })
          return
        }
        let ended = false
        for await (const raw of readStream(response)) {
          if (ctl.signal.aborted) return
          const ev = raw as unknown as PlayerStreamEvent
          if (ev.stage === 'pack') setPack(ev)
          else if (ev.stage === 'writing') setWriting(true)
          else if (ev.stage === 'plan') {
            ended = true
            setPlan(ev)
          } else if (ev.stage === 'error') {
            ended = true
            setFailed(ev)
          }
        }
        if (!ended)
          setStop({
            kind: 'request',
            status: null,
            message: 'The connection closed before the plan was ready. Try again.',
          })
        refresh()
      } catch (err) {
        if (ctl.signal.aborted) return
        const offline = typeof navigator !== 'undefined' && !navigator.onLine
        setStop({
          kind: 'request',
          status: null,
          message: offline ? 'You are offline. Connect and try again.' : `The plan stream broke (${(err as Error).message}). Try again.`,
        })
      } finally {
        if (abort.current === ctl) {
          setBusy(false)
          setWriting(false)
        }
      }
    },
    [form, refresh],
  )

  const ready = !!form.player_id && !!form.opponent && !!form.venue && !!form.date
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (ready) run(noneLeft)
  }

  return (
    <div>
      <form onSubmit={submit} className="mt-4" aria-describedby="pp-quota">
        <div className="grid gap-3 lg:grid-cols-2">
          <PlayerPicker value={form} disabled={busy} onPick={(id, name) => setForm((f) => ({ ...f, player_id: id, player_name: name }))} />
          {fixtures.length > 0 && (
            <label htmlFor="pp-fixture" className="flex flex-col gap-1">
              <span className="label text-[10px] text-muted">Fixture (optional)</span>
              <select
                id="pp-fixture"
                value={fixtureValue}
                disabled={loading || busy}
                onChange={(e) => {
                  const c = fixtures.find((x) => x.value === e.target.value)
                  if (c) setForm((f) => ({ ...f, ...c.pick }))
                }}
                className={field}
              >
                <option value="">Pick a fixture</option>
                {/* One group per match, then the batter's side: each match is listed once (user review 9 Dec) */}
                {[...new Set(fixtures.map((c) => c.group))].map((g) => (
                  <optgroup key={g} label={g}>
                    {fixtures.filter((c) => c.group === g).map((c) => (
                      <option key={c.value} value={c.value}>
                        {c.label}
                      </option>
                    ))}
                  </optgroup>
                ))}
              </select>
            </label>
          )}
        </div>
        <div className="mt-3 grid gap-3 sm:grid-cols-3">
          <label htmlFor="pp-opp" className="flex flex-col gap-1">
            <span className="label text-[10px] text-muted">Bowling side</span>
            <select
              id="pp-opp"
              value={form.opponent}
              onChange={(e) => set('opponent')(e.target.value)}
              disabled={loading || busy}
              required
              className={field}
            >
              <option value="">{loading ? 'Loading…' : 'Pick one'}</option>
              {teams.map((t) => (
                <option key={t.team_id} value={t.team_id}>
                  {t.name}
                </option>
              ))}
            </select>
          </label>
          <label htmlFor="pp-venue" className="flex flex-col gap-1">
            <span className="label text-[10px] text-muted">Venue</span>
            <select
              id="pp-venue"
              value={form.venue}
              onChange={(e) => set('venue')(e.target.value)}
              disabled={loading || busy}
              required
              className={field}
            >
              <option value="">{loading ? 'Loading…' : 'Pick one'}</option>
              {venues.map((v) => (
                <option key={v.venue_id} value={v.venue_id}>
                  {v.name}
                  {v.city ? `, ${v.city}` : ''}
                </option>
              ))}
            </select>
          </label>
          <label htmlFor="pp-date" className="flex flex-col gap-1">
            <span className="label text-[10px] text-muted">Match date</span>
            <input
              id="pp-date"
              type="date"
              value={form.date}
              onChange={(e) => set('date')(e.target.value)}
              required
              disabled={busy}
              className={field}
            />
          </label>
        </div>
        <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
          <button disabled={busy || !ready} className="display h-12 bg-volt px-6 text-[22px] text-ink uppercase disabled:opacity-50">
            {busy ? 'Working' : noneLeft ? 'Make data pack' : 'Make plan'}
          </button>
          {!noneLeft && (
            <button
              type="button"
              disabled={busy || !ready}
              onClick={() => run(true)}
              title="Free: the data pack does not use a plan."
              className="display h-12 border border-line-strong px-5 text-[20px] uppercase disabled:opacity-50"
            >
              Data pack only
            </button>
          )}
          <p id="pp-quota" className="text-sm text-muted">
            {quotaLine(quota)}
          </p>
        </div>
        {!form.player_id && (
        <div className="mt-2 flex flex-wrap items-center gap-x-3 text-xs text-muted">
          <span>Try:</span>
          <button type="button" disabled={busy} onClick={() => setForm(EXAMPLE)} className="min-h-11 underline">
            {EXAMPLE.label}
          </button>
        </div>
        )}
      </form>

      {stop?.kind === 'quota' && <QuotaNotice limit={quota?.limit ?? null} onDataOnly={() => run(true)} />}
      {stop?.kind === 'request' && <RequestNotice status={stop.status} message={stop.message} />}
      {failed && (
        <div role="alert" className="mt-4 border border-orange p-4 text-sm text-orange">
          {failed.message}
        </div>
      )}
      {busy && !pack && !stop && (
        <p role="status" className="mt-4 bg-surface p-3 text-sm text-muted">
          Reading the data (about 1 s)…
        </p>
      )}
      {pack && <PlayerPackView e={pack} plan={plan} writing={writing} />}
    </div>
  )
}
