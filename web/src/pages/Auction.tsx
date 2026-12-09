// Mock IPL 2027 auction (PRD v2 4.5). The user picks 1 franchise; the 9 others are AI teams that bid with the
// engine in src/auction/engine.ts (no model call per bid). About 50 lots run live with a timer; the rest are
// simulated, and the user can jump in at any lot.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  aiStep,
  closeLot,
  createAuction,
  nextPrice,
  reserveNeeded,
  setOrderSource,
  simulateLot,
  startLot,
  summary,
  userBid,
  violations,
  type Auction as AuctionState,
  type LiveLot,
  type LotResult,
  type Player,
  type Rules,
  type TeamInit,
} from '../auction/engine'
import { buyText, priceVsBand, salaryText, setLabel, unsoldText } from '../auction/reasons'
import { ReportCard } from '../auction/report'
import { Feed, PlayerCard, Rivals, SoldBanner, TeamMark, TeamTile, WarRoom } from '../auction/ui'
import { teamColor } from '../auction/teamColors'
import { getFresh, postJson, useApi } from '../lib/api'
import { useAuth } from '../lib/auth'
import { Empty, ErrorBox, Loading, Page } from '../components/ui'
import { Badge, Details, InfoTip } from '../ui'
import { PurseBars, PurseLine, SlotLegend, SlotPips } from '../auction/charts'

interface StateTeam extends TeamInit {
  plan_status: 'reviewed' | 'draft' | 'none'
  retained: { name: string; overseas: boolean; role: string; bowl: string | null }[]
  total_purse_cr: number
}

interface AuctionData {
  pool: {
    version: number
    label: string
    source: string
    derived: boolean
    model_card: {
      mae_cr: number
      median_ae_cr: number
      spearman: number
      band_coverage_p10_p90: number
      train: string
      test: string
    } | null
  }
  players: Player[]
  teams: StateTeam[]
  rules: Rules & { increments_note: string; rtm_note: string; overseas_salary_note?: string; lot_seconds: number[] }
  plans_live: number
  require_review: boolean
}

interface SavedRun {
  run_id: number
  pool_version: number
  team: string
  seed: number
  created_at: string
  summary: ReturnType<typeof summary>
}

const cr = (x: number | null | undefined) => (x === null || x === undefined ? '–' : `₹${x.toFixed(2)} cr`)
const byIdOf = (a: AuctionState) => new Map(a.lots.map((l) => [l.player.id, l.player]))
const ROLE: Record<string, string> = { batter: 'Batter', keeper: 'Wicketkeeper', allrounder: 'All-rounder', bowler: 'Bowler' }
const LIVE_LOTS = 50

// ---------------------------------------------------------------- set-up

const WATCH_SECONDS = 3 // watch mode: a lot closes 3 s after the last bid

function Setup({ data, onStart }: { data: AuctionData; onStart: (team: string | null, seconds: number, seed: number) => void }) {
  const [team, setTeam] = useState<string | null>(null)
  const [seconds, setSeconds] = useState(10)
  const [seed] = useState(() => Math.floor(Math.random() * 1_000_000))
  const card = data.pool.model_card
  const assistantOn = !!useApi<{ on: boolean }>('/api/auction/assistant').data?.on
  const top = Math.max(...data.teams.map((t) => t.purse_cr), 1)
  return (
    <Page className="py-6">
      <p className="label text-[12px] text-accent-text">Mock IPL 2027 auction</p>
      <h1 className="display mt-3 text-[34px] uppercase lg:text-[52px]">Pick your franchise</h1>
      <p className="mt-3 flex items-center text-[15px] text-muted">
        You bid for one team. 9 AI teams bid against you.
        <InfoTip label="How the AI teams bid">
          Each AI team builds a shortlist for the gaps in its retained squad, watches which rivals need the same players
          and how much purse they have, and says why it bids, drops out or buys. A player the market does not want (no
          recent IPL, unsold last time, age) usually gets no bid. The AI bids come from code in your browser, so an
          auction costs nothing.
        </InfoTip>
      </p>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        {data.pool.derived && <Badge tone="estimate">{data.pool.label}</Badge>}
        <Badge tone="data">{data.players.length} players in the pool</Badge>
        <Link to="/auction/proof" className="pill min-h-10 bg-card text-[12px] hover:bg-soft">
          200 test auctions
        </Link>
        {assistantOn && (
          <Link to="/auction/plan" className="pill on min-h-10 text-[12px]">
            Plan with AI →
          </Link>
        )}
      </div>

      <div className="mt-6 flex flex-wrap items-center justify-between gap-2 text-[12px] text-muted">
        <span className="label text-[11px]">Purse ₹ cr · open slots</span>
        <SlotLegend />
      </div>
      <div className="mt-3 grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-5 lg:gap-3.5">
        {data.teams.map((t) => {
          const c = teamColor(t.team)
          const on = team === t.team
          return (
            <button
              key={t.team}
              onClick={() => setTeam(t.team)}
              aria-pressed={on}
              aria-label={`${t.name}: purse ₹${t.purse_cr} cr, ${t.slots} slots, ${t.overseas_slots} overseas`}
              title={t.name}
              className="card relative border-t-4 p-3.5 text-left transition-colors hover:bg-soft"
              style={{
                borderTopColor: c?.main,
                boxShadow: on ? 'inset 0 0 0 2.5px var(--mark), var(--shadow-card)' : undefined,
              }}
            >
              <span className="flex items-start justify-between gap-2">
                <span className="display text-[28px] uppercase lg:text-[30px]">{t.team}</span>
                <TeamMark code={t.team} size={26} />
              </span>
              <span className="mt-1 block text-[13px] font-bold tabular-nums">₹{t.purse_cr}</span>
              <PurseLine share={t.purse_cr / top} />
              <SlotPips slots={t.slots} overseas={t.overseas_slots} />
            </button>
          )
        })}
      </div>

      <div className="mt-5 flex flex-wrap items-end gap-3">
        <fieldset>
          <legend className="label text-[11px] text-muted">Lot timer</legend>
          <div className="mt-1.5 flex gap-1.5">
            {data.rules.lot_seconds.map((s) => (
              <button key={s} onClick={() => setSeconds(s)} aria-pressed={seconds === s} className="pill min-h-11 min-w-14">
                {s} s
              </button>
            ))}
          </div>
        </fieldset>
        <button disabled={!team} onClick={() => team && onStart(team, seconds, seed)} className="btn btn-primary">
          Open the war room
        </button>
        <button onClick={() => onStart(null, WATCH_SECONDS, seed)} className="btn btn-secondary">
          Watch the AI teams only
        </button>
      </div>
      {!team && <p className="mt-2 text-sm text-muted">Tap a team above to open the war room.</p>}

      <div className="mt-6 grid items-start gap-x-[18px] lg:grid-cols-2">
        <Details summary="Rules">
          <ul className="list-disc space-y-1 pl-5 text-sm text-muted">
            <li>
              Squad of {data.rules.squad_min} to {data.rules.squad_max} players, at most {data.rules.overseas_max} overseas.
            </li>
            <li>You must keep enough purse to reach {data.rules.squad_min} players at ₹0.30 cr each.</li>
            <li>{data.rules.increments_note}</li>
            <li>{data.rules.rtm_note}</li>
            {data.rules.overseas_salary_note && <li>{data.rules.overseas_salary_note}</li>}
            <li>
              {setOrderSource(data.players) === 'official'
                ? `Lots come in the official IPL set order (${new Set(data.players.map((p) => p.set_no).filter((n) => n != null)).size} sets). Inside a set, the order is drawn at random.`
                : 'Lots come in sets that Crease makes: the 12 players with the highest middle price first, then sets by capped status and role.'}
            </li>
            <li>About {LIVE_LOTS} lots run live. The rest are simulated quickly; press "Jump in" to bid on any of them.</li>
            <li>Seed {seed}. The same seed gives the same AI behaviour.</li>
          </ul>
        </Details>
        {card && (
          <Details summary="Price bands">
            <p className="text-sm text-muted">
              Each player has a P10-P90 price band from a model trained on IPL sales ({card.train}) and tested on{' '}
              {card.test}. On the test sales the middle error was ₹{card.median_ae_cr} cr, the rank correlation{' '}
              {card.spearman}, and {Math.round(card.band_coverage_p10_p90 * 100)}% of prices were inside the band. Prices
              are ranges, not promises.
            </p>
          </Details>
        )}
      </div>
      <SavedRuns />
    </Page>
  )
}

function SavedRuns() {
  const { user } = useAuth()
  const [runs, setRuns] = useState<SavedRun[] | null>(null)
  useEffect(() => {
    if (!user) return
    getFresh<{ runs: SavedRun[] }>('/api/auction/runs')
      .then((r) => setRuns(r.runs))
      .catch(() => setRuns([]))
  }, [user])
  if (!user || !runs?.length) return null
  return (
    <section className="card card-pad mt-6">
      <h2 className="label text-[12px]">Your saved runs</h2>
      <ul className="mt-2 divide-y divide-line">
        {runs.slice(0, 10).map((r) => {
          // A run saved by an older build (or by hand) can have no team list: show the row, never stop the page.
          const teams = Array.isArray(r.summary?.teams) ? r.summary.teams : []
          const mine = teams.find((t) => t?.team === r.team)
          return (
            <li key={r.run_id} className="flex flex-wrap items-baseline gap-x-4 py-3 text-sm">
              <span className="flex items-center gap-1.5 font-bold">
                <TeamMark code={r.team} />
                {r.team}
              </span>
              <span className="text-muted">{new Date(r.created_at).toLocaleString()}</span>
              {mine ? (
                <span>
                  {Array.isArray(mine.buys) ? mine.buys.length : 0} buys, {cr(mine.spend_cr)} spent, squad {mine.squad ?? '–'}
                </span>
              ) : (
                <span className="text-muted">No team summary saved</span>
              )}
              <span className="text-muted">seed {r.seed}</span>
            </li>
          )
        })}
      </ul>
    </section>
  )
}

// ---------------------------------------------------------------- live auction

function TeamTable({ a }: { a: AuctionState }) {
  return (
    <div className="scroll-x">
      <table className="w-full min-w-[420px] text-left text-[14px] whitespace-nowrap">
        <thead className="label text-[10px] text-muted">
          <tr>
            <th className="py-2.5 pr-3">Team</th>
            <th className="py-2.5 pr-3 text-right">Purse left</th>
            <th className="py-2.5 pr-3 text-right">Squad</th>
            <th className="py-2.5 pr-3 text-right">Overseas</th>
            <th className="py-2.5 pr-3 text-right">Buys</th>
          </tr>
        </thead>
        <tbody>
          {a.order.map((c) => {
            const t = a.teams[c]
            return (
              <tr key={c} className={`border-t border-line ${t.isUser ? 'font-bold text-accent-text' : ''}`}>
                <td className="py-3 pr-3 font-bold">
                  <TeamMark code={c} /> {c}
                  {t.isUser ? ' (you)' : ''}
                </td>
                <td className="py-3 pr-3 text-right">₹{t.purse.toFixed(2)}</td>
                <td className="py-3 pr-3 text-right">{t.squad}</td>
                <td className="py-3 pr-3 text-right">{t.overseas}</td>
                <td className="py-3 pr-3 text-right">{t.bought.length}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function Ticker({ results }: { results: LotResult[] }) {
  const last = results.slice(-8).reverse()
  if (!last.length) return null
  return (
    <ul className="space-y-1 text-[13px]">
      {last.map((r) => (
        <li key={`${r.round}-${r.no}`} className="flex justify-between gap-2 border-t border-line py-2 first:border-t-0">
          <span className="truncate">
            {r.no}. {r.name}
          </span>
          <span className={`flex shrink-0 items-center gap-1.5 tabular-nums ${r.sold ? 'font-bold' : 'text-muted'}`}>
            {r.sold && r.team ? <TeamMark code={r.team} size={12} /> : null}
            {r.sold ? `${r.team} ${cr(r.price)}` : 'Unsold'}
          </span>
        </li>
      ))}
    </ul>
  )
}

type Mode = 'live' | 'fast'

function Live({ data, team, seconds, seed, onDone }: {
  data: AuctionData
  team: string | null // null: watch the 10 AI teams
  seconds: number
  seed: number
  onDone: (a: AuctionState) => void
}) {
  // Made once: useRef(createAuction(...)) would build a new auction on every clock tick.
  const [initial] = useState(() => createAuction({ players: data.players, teams: data.teams, rules: data.rules }, { seed, userTeam: team }))
  const auction = useRef<AuctionState>(initial)
  const bannerTimer = useRef(0) // the timer that opens the next lot after the 'Sold' banner
  const lot = useRef<LiveLot | null>(null)
  const [, setTick] = useState(0)
  const bump = useCallback(() => setTick((n) => n + 1), [])
  const [mode, setMode] = useState<Mode>('live')
  const deadlineRef = useRef(0) // when the open lot closes (ms); 0 = no clock
  const setDeadline = (t: number) => {
    deadlineRef.current = t
  }
  const [now, setNow] = useState(() => Date.now())
  const [message, setMessage] = useState('')
  const [banner, setBanner] = useState<{ res: LotResult; live: LiveLot } | null>(null)
  const a = auction.current

  const begin = useCallback(() => {
    const live = startLot(auction.current)
    lot.current = live
    setMessage('')
    setDeadline(Date.now() + seconds * 1000)
    bump()
  }, [bump, seconds])

  // Start the first lot (once: React runs effects twice in development).
  const started = useRef(false)
  useEffect(() => {
    if (started.current) return
    started.current = true
    begin()
  }, [begin])

  const clearBanner = () => {
    window.clearTimeout(bannerTimer.current)
    setBanner(null)
  }
  // Leaving the page: stop the timer. A refresh or a closed tab loses the auction, so the browser asks first.
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => {
      window.removeEventListener('beforeunload', warn)
      window.clearTimeout(bannerTimer.current)
    }
  }, [])

  // Clock.
  useEffect(() => {
    if (mode !== 'live') return
    const id = window.setInterval(() => setNow(Date.now()), 100)
    return () => window.clearInterval(id)
  }, [mode])

  // AI bids: one at a time, with a short human-like pause. Each bid restarts the clock. The effect runs again
  // only when a new bid or a new lot comes in (not on every clock tick).
  const bidKey = lot.current ? `${lot.current.lot.no}:${lot.current.bids}:${auction.current.round}` : ''
  useEffect(() => {
    const live = lot.current
    if (mode !== 'live' || !live || banner) return
    const id = window.setTimeout(() => {
      const bid = aiStep(auction.current, live)
      if (bid) {
        setDeadline(Date.now() + seconds * 1000)
        bump()
      }
    }, 300 + Math.random() * 500)
    return () => window.clearTimeout(id)
  }, [bidKey, mode, banner, seconds, bump])

  const finishLot = useCallback(() => {
    const live = lot.current
    if (!live) return
    const result = closeLot(auction.current, live, true)
    lot.current = null
    setBanner({ res: result, live })
    bump()
    bannerTimer.current = window.setTimeout(() => {
      setBanner(null)
      if (auction.current.round === 'done') onDone(auction.current)
      else if (auction.current.round === 'main' && auction.current.next >= LIVE_LOTS) setMode('fast')
      else begin()
    }, result.sold ? 3200 : 1800)
  }, [begin, bump, onDone])

  // Time is up: the lot closes. The deadline is read from a ref, so a stale render never closes a new lot.
  useEffect(() => {
    const end = deadlineRef.current
    if (mode === 'live' && lot.current && !banner && end > 0 && now >= end) finishLot()
  }, [now, mode, banner, finishLot])

  // Fast mode: one simulated lot every 150 ms until the user jumps in or the auction ends.
  useEffect(() => {
    if (mode !== 'fast') return
    lot.current = null
    const id = window.setInterval(() => {
      if (auction.current.round === 'done') {
        window.clearInterval(id)
        onDone(auction.current)
        return
      }
      simulateLot(auction.current)
      bump()
    }, 150)
    return () => window.clearInterval(id)
  }, [mode, bump, onDone])

  const jumpIn = () => {
    clearBanner()
    setMode('live')
    begin()
  }
  // Pass: you stop bidding; the AI teams finish the lot at once.
  const pass = () => {
    const open = lot.current
    if (!open) return
    for (let guard = 0; guard < 400 && aiStep(auction.current, open); guard++);
    finishLot()
  }
  // You hold the bid: an AI team that still wants the player answers first. If none does, the lot closes.
  const closeNow = () => {
    const open = lot.current
    if (!open) return
    if (aiStep(auction.current, open)) {
      setDeadline(Date.now() + seconds * 1000)
      bump()
    } else finishLot()
  }
  const goFast = () => {
    clearBanner()
    const open = lot.current
    if (open) {
      for (let guard = 0; guard < 400 && aiStep(auction.current, open); guard++);
      closeLot(auction.current, open)
      lot.current = null
    }
    setMode('fast')
  }
  const toEnd = () => {
    clearBanner()
    const open = lot.current
    if (open) {
      for (let guard = 0; guard < 400 && aiStep(auction.current, open); guard++);
      closeLot(auction.current, open)
    }
    lot.current = null
    while (auction.current.round !== 'done') simulateLot(auction.current)
    onDone(auction.current)
  }

  const live = lot.current
  const me = team ? a.teams[team] : null
  const bid = () => {
    if (!live) return
    const problem = userBid(a, live)
    setMessage(problem ?? '')
    if (!problem) {
      setDeadline(Date.now() + seconds * 1000)
      bump()
    }
  }
  const left = Math.max(0, deadlineRef.current - now)
  const span = seconds * 1000 // 'Going once / twice' at 3 s / 1.5 s, or earlier for a short lot clock
  const once = Math.min(3000, 0.6 * span)
  const twice = Math.min(1500, 0.3 * span)
  const total = a.lots.length
  const reserve = me ? reserveNeeded(me, a.rules, false) : 0

  return (
    <Page className="py-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="label text-[12px] text-accent-text">
          {a.round === 'accelerated' ? 'Accelerated round' : `Lot ${Math.min(a.next + 1, total)} of ${total}`}
          {live ? ` · ${setLabel(live.lot)}` : ''}
        </p>
        <div className="flex w-full gap-2 sm:w-auto">
          {mode === 'fast' ? (
            <button onClick={jumpIn} className="btn btn-primary flex-1 px-4 sm:flex-none">
              {me ? 'Jump in' : 'Watch live'}
            </button>
          ) : (
            <button onClick={goFast} className="btn btn-secondary flex-1 px-4 sm:flex-none">
              Simulate quickly
            </button>
          )}
          <button onClick={toEnd} className="btn btn-secondary flex-1 px-4 sm:flex-none">
            Simulate to the end
          </button>
        </div>
      </div>

      <div className="mt-4 grid gap-3.5 lg:mt-5 lg:grid-cols-[1fr_380px] lg:gap-[18px] xl:grid-cols-[2fr_1fr]">
        <section className="card card-pad" aria-live="polite">
          {banner ? (
            banner.res.sold ? (
              <SoldBanner res={banner.res} p={banner.live.lot.player} />
            ) : (
              <div className="py-4">
                <p className="label text-[12px] text-muted">{banner.res.name}</p>
                <p className="display mt-3 text-[48px] uppercase lg:text-[64px]">Unsold</p>
                <p className="mt-3 text-[14px]">{unsoldText(banner.live)}</p>
              </div>
            )
          ) : mode === 'fast' || !live ? (
            <div className="py-12 text-center">
              <p className="display text-[40px] uppercase lg:text-[52px]">Simulating</p>
              <p className="mt-2 text-sm text-muted">{me ? 'Press "Jump in" to bid on the next lot.' : 'Press "Watch live" to watch the next lot.'}</p>
            </div>
          ) : (
            <>
              <p className="label mb-3 text-[11px] text-accent-text" data-testid="lot-set">{setLabel(live.lot)}</p>
              <PlayerCard p={live.lot.player} price={live.price} />
              <div className="mt-6 grid gap-5 md:grid-cols-2">
                <div>
                  <h3 className="label text-[12px]">Bids and reasons</h3>
                  <div className="mt-2.5">
                    <Feed live={live} />
                  </div>
                </div>
                <div>
                  <h3 className="label text-[12px]">Who wants him</h3>
                  <div className="mt-2.5">
                    <Rivals live={live} me={me} />
                  </div>
                </div>
              </div>
            </>
          )}
        </section>

        <aside className="space-y-3.5 lg:space-y-[18px]">
          {me ? (
            <TeamTile code={team} className="card-pad">
              <p className="label text-[11px]">You · {me.name}</p>
              <p className="display mt-2 text-[40px]">₹{me.purse.toFixed(2)} cr</p>
              <p className="mt-1 text-[13px] font-bold">
                Squad {me.squad} of {a.rules.squad_min}-{a.rules.squad_max} · overseas {me.overseas} of {a.rules.overseas_max}
              </p>
              {reserve > 0 && <p className="mt-1 text-[13px]">Keep ₹{reserve.toFixed(2)} cr for the minimum squad.</p>}
              <p className="mt-1 text-[13px]">
                Gaps: {me.needs.filter((g) => g.count > 0).map((g) => `${g.role} ${g.count}`).join(', ') || 'none'}
              </p>
              {me.bought.length > 0 && (
                <ul className="mt-2 border-t border-current/25 pt-2 text-[13px]">
                  {me.bought.map((b) => (
                    <li key={b.player_id}>
                      {b.name} · {cr(b.price)}
                      {salaryText(b.price, b.salary)}
                    </li>
                  ))}
                </ul>
              )}
            </TeamTile>
          ) : (
            <div className="card card-pad">
              <p className="label text-[11px] text-accent-text">Watching · AI teams only</p>
              <p className="mt-1.5 text-[14px]">A lot closes {seconds} s after the last bid.</p>
            </div>
          )}
          <PurseBars a={a} table={<TeamTable a={a} />} />
          <div className="card card-pad">
            <h3 className="label text-[12px]">Last lots</h3>
            <div className="mt-2">
              <Ticker results={a.results} />
            </div>
          </div>
        </aside>
      </div>

      {live && !banner && mode === 'live' && (
        <div className="sticky bottom-[76px] z-30 mt-3.5 bg-bg pt-1 pb-2 lg:bottom-0 lg:pb-4">
          <div className="card relative overflow-hidden px-4 py-3 lg:px-[18px] lg:py-4">
          <div className="absolute inset-x-0 top-0 h-1 bg-line" role="progressbar" aria-label="Time left" aria-valuenow={Math.ceil(left / 1000)} aria-valuemin={0} aria-valuemax={seconds}>
            <div className={`h-1 transition-[width] duration-100 ${left < once ? 'bg-warn' : 'bg-mark'}`} style={{ width: `${(100 * left) / (seconds * 1000)}%` }} />
          </div>
          <div className="mt-1 flex items-center gap-2">
            <div className="min-w-0 flex-1">
              <p className="truncate text-[12px] text-muted">
                {live.holder ? `${live.holder === team ? 'You hold it' : `${live.holder} holds it`}` : 'Opening bid'} ·{' '}
                {left < twice ? 'Going twice' : left < once ? 'Going once' : `${Math.ceil(left / 1000)} s`}
              </p>
              <p className="display mt-1 text-[30px] whitespace-nowrap lg:text-[34px]">{cr(live.price ?? live.lot.player.base_cr)}</p>
            </div>
            {me && (
              <>
                <button onClick={live.holder === team ? closeNow : pass} className="btn btn-secondary h-14 px-4">
                  {live.holder === team ? 'Close' : 'Pass'}
                </button>
                <button onClick={bid} disabled={live.holder === team} className="btn btn-primary h-14 px-4 whitespace-nowrap lg:px-6">
                  Bid {nextPrice(live, a.rules).toFixed(2)}
                </button>
              </>
            )}
          </div>
          {message && (
            <p role="alert" className="mt-1 text-sm text-warn">
              {message}
            </p>
          )}
          </div>
        </div>
      )}
    </Page>
  )
}

// ---------------------------------------------------------------- results

function Results({ a, poolVersion, onAgain }: { a: AuctionState; poolVersion: number; onAgain: () => void }) {
  const { user } = useAuth()
  const s = useMemo(() => summary(a), [a])
  const problems = useMemo(() => violations(a), [a])
  const [saved, setSaved] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState('')
  const mine = s.teams.find((t) => t.team === a.userTeam)
  const save = async () => {
    setSaving(true)
    setSaveError('')
    try {
      await postJson('/api/auction/runs', { pool_version: poolVersion, team: a.userTeam, seed: a.seed, summary: s })
      setSaved(true)
    } catch (e) {
      setSaveError((e as Error).message)
    } finally {
      setSaving(false)
    }
  }
  return (
    <Page className="py-6">
      <p className="label text-[12px] text-accent-text">Auction over</p>
      <h1 className="display mt-3 text-[34px] uppercase lg:text-[52px]">
        {s.sold} sold · {s.unsold} unsold
      </h1>
      <p className="mt-3 text-[15px] text-muted">
        The 10 teams spent {cr(s.spend_cr)}. {problems.length ? `Rule problems: ${problems.join('; ')}` : 'No rule was broken.'}
      </p>

      {mine && (
        <TeamTile code={a.userTeam} className="mt-6 card-pad">
          <h2 className="display text-[32px] uppercase">Your {a.userTeam} buys</h2>
          {mine.buys.length ? (
            <ul className="mt-3 grid gap-1 text-sm sm:grid-cols-2">
              {mine.buys.map((b) => (
                <li key={b.player_id}>
                  <b>{b.name}</b> · {ROLE[b.role]}
                  {b.overseas ? ' · overseas' : ''} · {cr(b.price)}
                  {salaryText(b.price, b.salary)}
                  {b.auto ? ' (auto-filled at base price)' : ''}
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-2 text-sm">You bought no players.</p>
          )}
          <p className="mt-3 text-sm font-bold">
            Spent {cr(mine.spend_cr)} · {cr(mine.purse_left_cr)} left · squad {mine.squad} · overseas {mine.overseas}
          </p>
        </TeamTile>
      )}

      <ReportCard a={a} />

      <WhyBuys a={a} />

      <section className="mt-6 grid gap-3.5 lg:grid-cols-2 lg:gap-[18px]">
        <div className="card card-pad">
          <h2 className="label text-[12px]">Top buys</h2>
          <ol className="mt-2 text-sm">
            {s.top.map((t, i) => (
              <li key={t.name} className="flex justify-between gap-2 border-t border-line py-2.5 first:border-t-0">
                <span className="min-w-0 truncate">
                  {i + 1}. {t.name}
                </span>
                <span className="flex shrink-0 items-center gap-1.5 font-bold tabular-nums">
                  <TeamMark code={t.team} size={12} />
                  {t.team} {cr(t.price)}
                </span>
              </li>
            ))}
          </ol>
        </div>
        <div className="card card-pad">
          <h2 className="label text-[12px]">Every team</h2>
          <div className="mt-2">
            <TeamTable a={a} />
          </div>
        </div>
      </section>

      <div className="mt-6 flex flex-wrap gap-2">
        <button onClick={onAgain} className="btn btn-primary">
          New auction
        </button>
        <Link to="/auction/proof" target="_blank" className="btn btn-secondary">
          Does the AI work? (new tab)
        </Link>
        {!mine ? null : user ? (
          <button onClick={save} disabled={saved || saving} className="btn btn-secondary">
            {saved ? 'Saved. You can see it under "Your saved runs".' : saving ? 'Saving' : saveError ? 'Try to save again' : 'Save this run'}
          </button>
        ) : (
          <p className="flex h-12 items-center px-2 text-sm text-muted">Sign in before your next auction to save the run.</p>
        )}
      </div>
      {saveError && <p role="alert" className="mt-2 text-sm text-warn">Not saved: {saveError}</p>}
    </Page>
  )
}

function WhyBuys({ a }: { a: AuctionState }) {
  const byId = useMemo(() => byIdOf(a), [a])
  const sold = a.results.filter((r) => r.sold && r.team !== a.userTeam)
  const top = sold.slice().sort((x, y) => (y.price ?? 0) - (x.price ?? 0)).slice(0, 8)
  const steals = sold.filter((r) => r.price! < byId.get(r.player_id)!.p10 - 1e-9)
  const over = sold.filter((r) => r.price! > byId.get(r.player_id)!.p90 + 1e-9)
  return (
    <section className="mt-8">
      <h2 className="display text-[28px] uppercase lg:text-[34px]">Why the AI teams bought</h2>
      <ul className="mt-3 grid gap-3 lg:grid-cols-2">
        {top.map((r) => (
          <li key={r.player_id} className="card border-t-4 p-4 text-[13px]" style={{ borderTopColor: teamColor(r.team)?.main }}>
            <p className="flex items-center gap-2 text-[14px] font-bold">
              <TeamMark code={r.team ?? ''} size={12} />
              {r.name} · {r.team} {cr(r.price)}
            </p>
            {buyText(r, byId.get(r.player_id)!).map((line) => (
              <p key={line} className="text-muted">
                {line}
              </p>
            ))}
          </li>
        ))}
      </ul>
      <div className="mt-3 grid gap-3 text-[13px] lg:grid-cols-2">
        <div className="card card-pad">
          <h3 className="label text-[12px]">Steals (below P10): {steals.length}</h3>
          <ul className="mt-2 space-y-1 text-muted">
            {steals.slice(0, 6).map((r) => (
              <li key={r.player_id}>{`${r.name} (${r.team}): ${priceVsBand(r.price!, byId.get(r.player_id)!)}`}</li>
            ))}
          </ul>
        </div>
        <div className="card card-pad">
          <h3 className="label text-[12px]">Overpays (above P90): {over.length}</h3>
          <ul className="mt-2 space-y-1 text-muted">
            {over.slice(0, 6).map((r) => (
              <li key={r.player_id}>{`${r.name} (${r.team}): ${priceVsBand(r.price!, byId.get(r.player_id)!)}`}</li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  )
}

// ---------------------------------------------------------------- page

export default function Auction() {
  const state = useApi<AuctionData>('/api/auction/state')
  const [run, setRun] = useState<{ team: string | null; seconds: number; seed: number; ready: boolean } | null>(null)
  const [done, setDone] = useState<AuctionState | null>(null)
  if (state.loading && !state.data) return <Loading label="Loading the auction" />
  if (state.error || !state.data) return <ErrorBox message={state.error ?? 'The auction could not load.'} />
  if (!state.data.players.length) return <Empty>The auction pool is empty.</Empty>
  if (done) return <Results a={done} poolVersion={state.data.pool.version} onAgain={() => { setDone(null); setRun(null) }} />
  if (run && run.ready) return <Live data={state.data} {...run} onDone={setDone} />
  if (run && run.team) {
    const d = state.data
    const preview = createAuction({ players: d.players, teams: d.teams, rules: d.rules }, { seed: run.seed, userTeam: run.team })
    return (
      <Page>
        <WarRoom
          a={preview}
          team={run.team}
          retained={d.teams.find((t) => t.team === run.team)?.retained ?? []}
          onStart={() => setRun({ ...run, ready: true })}
          onBack={() => setRun(null)}
        />
      </Page>
    )
  }
  return <Setup data={state.data} onStart={(team, seconds, seed) => setRun({ team, seconds, seed, ready: team === null })} />
}
