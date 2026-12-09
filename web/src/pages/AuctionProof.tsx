// "Does the AI work?" (fix plan, 1 Dec, Day 4). Runs many AI-only auctions in the browser, on the pool you play
// against, with the same engine, and puts each number next to its target and next to what the real IPL auctions
// did (measured with the same rule by the API: api/app/auction/backtest.py). Code only, no model call.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import type { Player, Rules, TeamInit } from '../auction/engine'
import { CALIBRATION, calibrationValues, lapsedVeteran, runProofAsync, type ProofResult } from '../auction/proof'
import { useApi } from '../lib/api'
import { ErrorBox, Loading, Page, Tag } from '../components/ui'

interface RealSeason {
  sold: number
  lapsed_veterans: number
  lapsed_spend_share: number
  new_spend_share: number
  mega: boolean
  above_p90_share?: number
  below_p10_share?: number
  median_price_over_p50?: number
  top10_median_price_over_p50?: number
}

interface SellCard {
  model: string
  train: string
  test: string
  test_auc: number
  test_f1_at_0_5: number
  baseline_played_ipl_last_season: { f1: number; auc: number }
  test_by_year: Record<string, { register: number; sold: number; expected_sold: number }>
  limits: string[]
  coefficients_per_sd: Record<string, number>
}

interface Card {
  model: string
  train: string
  test: string
  mae_cr: number
  median_ae_cr: number
  spearman: number
  band_coverage_p10_p90: number
  baselines: { last_price: { n: number; mae_cr: number; model_mae_cr_same_rows: number }; min_base_price: { mae_cr: number } }
  assumptions: string[]
  sell_model: SellCard | null
  left_out: { name: string; why: string }[]
  expected_sold: number
  pool_band_width_median?: number
  real_auctions?: { seasons: Record<string, RealSeason>; rules: Record<string, string> }
}

interface StateData {
  pool: { version: number; label: string; derived: boolean; model_card: Card | null }
  players: Player[]
  teams: TeamInit[]
  rules: Rules
}

const RUNS = 200
const pct = (x: number | undefined) => (x === undefined ? '–' : `${(100 * x).toFixed(1)}%`)
const n2 = (x: number | undefined) => (x === undefined ? '–' : x.toFixed(2))

type Status = 'pass' | 'near' | 'miss' | 'info'
const STATUS: Record<Status, { text: string; cls: string }> = {
  pass: { text: 'Pass', cls: 'bg-green text-white' },
  near: { text: 'Near', cls: 'bg-amber text-ink' },
  miss: { text: 'Miss', cls: 'bg-orange text-ink' },
  info: { text: 'Compare', cls: 'border border-line-strong text-fg' },
}

/** Pass when inside the target; near when within a quarter of it. */
function atMost(x: number, max: number): Status {
  return x <= max + 1e-9 ? 'pass' : x <= max * 1.25 ? 'near' : 'miss'
}

/** Pass inside [lo, hi]; near when outside by a quarter of the range or less. */
function inRange(x: number, lo: number, hi: number): Status {
  const d = x < lo ? lo - x : x > hi ? x - hi : 0
  return d === 0 ? 'pass' : d <= (hi - lo) / 4 ? 'near' : 'miss'
}

interface Row {
  check: string
  how: string
  ai: string
  note?: string // small text under the AI value
  real: string
  target: string
  status: Status
}

function rows(r: ProofResult, card: Card | null): Row[] {
  const real = card?.real_auctions?.seasons ?? {}
  const yrs = Object.keys(real).sort()
  const realOf = (f: (s: RealSeason) => number | undefined, fmt: (x: number) => string) =>
    yrs
      .filter((y) => f(real[y]) !== undefined)
      .map((y) => `${y}${real[y].mega ? ' (mega)' : ''}: ${fmt(f(real[y])!)}`)
      .join(' · ') || '–'
  const left = card?.left_out ?? []
  return [
    {
      check: 'Rule breaks',
      how: 'Purse below zero, squad outside 18-25, more than 8 overseas, a player sold twice.',
      ai: String(r.violations),
      note: `in ${r.runs} auctions`,
      real: '–',
      target: '0',
      status: r.violations === 0 ? 'pass' : 'miss',
    },
    {
      check: 'Retired or banned players sold',
      how: left.length ? `Left out of the pool: ${left.map((x) => `${x.name}: ${x.why}`).join('; ')}.` : 'None on the lists.',
      ai: '0',
      real: '–',
      target: '0',
      status: 'pass',
    },
    {
      check: 'Lapsed veterans bought, per auction',
      how: 'Aged 34 or more, with no IPL match in the 2 seasons before the auction. The same rule for the real auctions.',
      ai: n2(r.lapsed_veterans_per_run),
      note: `worst auction: ${r.lapsed_veterans_worst_run}`,
      real: realOf((s) => s.lapsed_veterans, (x) => String(x)),
      target: '2 or fewer',
      status: atMost(r.lapsed_veterans_per_run, 2),
    },
    {
      check: 'Spend on lapsed players',
      how: 'Played IPL before, but no IPL match in the 2 seasons before the auction.',
      ai: pct(r.lapsed_spend_share),
      real: realOf((s) => s.lapsed_spend_share, pct),
      target: '15% or less',
      status: atMost(r.lapsed_spend_share, 0.15),
    },
    {
      check: 'Spend on players new to the IPL',
      how: 'No IPL match before the auction. Real mini auctions pay a lot for new uncapped players.',
      ai: pct(r.new_spend_share),
      real: realOf((s) => s.new_spend_share, pct),
      target: '20% to 35%',
      status: inRange(r.new_spend_share, 0.2, 0.35),
    },
    {
      check: 'Sales above P90',
      how: 'The price is above the top of the player’s band. Real bands: the model trained on 2018-2024 only.',
      ai: pct(r.above_p90_share),
      real: realOf((s) => s.above_p90_share, pct),
      target: '8% to 13%',
      status: inRange(r.above_p90_share, 0.08, 0.13),
    },
    {
      check: 'Median price / P50',
      how: 'Half the sales are above this multiple of the band middle, half below.',
      ai: n2(r.median_over_p50),
      real: realOf((s) => s.median_price_over_p50, n2),
      target: '0.90 to 1.25',
      status: r.median_over_p50 >= 0.9 && r.median_over_p50 <= 1.25 ? 'pass' : 'miss',
    },
    {
      check: 'Top 10 sales: median price / P50',
      how: 'The same, for the 10 highest prices of each auction.',
      ai: n2(r.top10_median_over_p50),
      real: realOf((s) => s.top10_median_price_over_p50, n2),
      target: '2.30 to 3.00',
      status: inRange(r.top10_median_over_p50, 2.3, 3.0),
    },
    {
      check: 'One buy of half the purse or more',
      how: 'Share of team-auctions where 1 player took 50% or more of the starting purse.',
      ai: pct(r.big_buy_share),
      real: '–',
      target: '5% or less',
      status: atMost(r.big_buy_share, 0.05),
    },
    {
      check: 'Price-push wins with no need',
      how: 'A team bids only to push the price up, then wins a player it does not need.',
      ai: String(r.push_wins_no_need),
      real: '–',
      target: '0',
      status: r.push_wins_no_need === 0 ? 'pass' : 'miss',
    },
    {
      check: 'Sales to a team that needs the role',
      how: 'The buyer has a gap for his role (need weight 0.6 or more).',
      ai: pct(r.need_fit_share),
      real: '–',
      target: '60% or more',
      status: r.need_fit_share >= 0.6 ? 'pass' : 'miss',
    },
    {
      check: 'Teams on one first choice',
      how: 'In the worst auction, the most AI teams whose first choice is the same player.',
      ai: String(r.first_choice_max_teams),
      real: '–',
      target: '3 or fewer',
      status: r.first_choice_max_teams <= 3 ? 'pass' : 'miss',
    },
    {
      check: 'Different first choices',
      how: `In the worst auction, the number of different first choices of the ${r.first_choice_teams} AI teams (average ${r.first_choice_distinct_mean}).`,
      ai: `${r.first_choice_distinct_min} of ${r.first_choice_teams}`,
      real: '–',
      target: '2 in 3 or more',
      status: r.first_choice_distinct_min * 3 >= r.first_choice_teams * 2 ? 'pass' : 'miss',
    },
    {
      check: 'AI buys with a reason',
      how: 'The buyer’s reason is there, it shows the limit, and the price is inside that limit.',
      ai: pct(r.ai_buys_with_reason / (r.ai_buys || 1)),
      note: `${r.ai_buys_with_reason} of ${r.ai_buys} buys`,
      real: '–',
      target: 'All',
      status: r.ai_buys_with_reason === r.ai_buys ? 'pass' : 'miss',
    },
    {
      check: 'Players sold, per auction',
      how: `The pool has ${r.slots} open slots. The sell model expects ${r.expected_sold} of the pool to be sold.`,
      ai: r.sold_per_run.toFixed(1),
      real: realOf((s) => s.sold, (x) => String(x)),
      target: 'No target',
      status: 'info',
    },
  ]
}

/** W-48: the calibration ranges, the real 2025 and 2026 auctions, and these mock 2027 auctions. */
function Calibration({ r, card, purseTotal }: { r: ProofResult; card: Card | null; purseTotal: number }) {
  const real = card?.real_auctions?.seasons ?? {}
  const v = calibrationValues(r, purseTotal)
  const show = (x: number | undefined, fmt: 'x' | 'pct') => (x === undefined ? '–' : fmt === 'pct' ? pct(x) : `${n2(x)}×`)
  const realOf = (y: string, key: string): number | undefined => {
    const s = real[y]
    if (!s) return undefined
    return key === 'top10_median_over_p50' ? s.top10_median_price_over_p50
      : key === 'median_over_p50' ? s.median_price_over_p50
      : key === 'new_spend_share' ? s.new_spend_share
      : key === 'above_p90_share' ? s.above_p90_share
      : undefined // purse spent: the data has the sales, not the purses
  }
  return (
    <section className="mt-8">
      <h2 className="display text-[28px] uppercase lg:text-[34px]">Calibration</h2>
      <p className="mt-2 max-w-[780px] text-[13px] text-muted">
        The ranges come from the plan. Real 2025 (a mega auction) and real 2026 (a mini auction) are measured with the
        same rules from the real sales. The data has the sales of 2025 and 2026, but not the full player list, the
        unsold players or the purses, so the engine cannot replay those auctions: it is tuned on the 2027 list. Real
        purse spent is not in the data.
      </p>
      <div className="card card-pad scroll-x mt-3">
        <table className="w-full min-w-[620px] text-left text-[14px]">
          <thead className="label text-[10px] text-muted">
            <tr>
              <th className="py-2.5 pr-3">Number</th>
              <th className="py-2.5 pr-3 text-right">Range</th>
              <th className="py-2.5 pr-3 text-right">Real 2025</th>
              <th className="py-2.5 pr-3 text-right">Real 2026</th>
              <th className="py-2.5 pr-3 text-right">Mock 2027</th>
              <th className="py-2.5 pr-3">Result</th>
            </tr>
          </thead>
          <tbody>
            {CALIBRATION.map((c) => {
              const st = inRange(v[c.key], c.lo, c.hi)
              const range = c.fmt === 'pct' ? `${pct(c.lo)} to ${pct(c.hi)}` : `${n2(c.lo)}× to ${n2(c.hi)}×`
              return (
                <tr key={c.key} className="border-t border-line">
                  <td className="py-3 pr-3 font-bold">{c.label}</td>
                  <td className="py-3 pr-3 text-right">{range}</td>
                  <td className="py-3 pr-3 text-right">{show(realOf('2025', c.key), c.fmt)}</td>
                  <td className="py-3 pr-3 text-right">{show(realOf('2026', c.key), c.fmt)}</td>
                  <td className="py-3 pr-3 text-right font-bold">{show(v[c.key], c.fmt)}</td>
                  <td className="py-3 pr-3">
                    <span className={`inline-flex h-6 items-center rounded-pill px-2.5 text-[11px] font-bold ${STATUS[st].cls}`}>{STATUS[st].text}</span>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function Checks({ r, card }: { r: ProofResult; card: Card | null }) {
  const list = rows(r, card)
  const counts = list.reduce<Record<Status, number>>((c, x) => ({ ...c, [x.status]: c[x.status] + 1 }), { pass: 0, near: 0, miss: 0, info: 0 })
  return (
    <section className="mt-8">
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <h2 className="display text-[28px] uppercase lg:text-[34px]">The checks</h2>
        <p className="text-sm text-muted">
          {counts.pass} pass · {counts.near} near · {counts.miss} miss · {counts.info} to compare only
        </p>
      </div>
      <ul className="card mt-3 divide-y divide-line px-[18px] lg:px-[22px]">
        {list.map((x) => (
          <li key={x.check} className="py-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <p className="font-bold">{x.check}</p>
                <p className="text-[12px] text-muted">{x.how}</p>
              </div>
              <span className={`inline-flex h-7 shrink-0 items-center rounded-pill px-3 text-[12px] font-bold ${STATUS[x.status].cls}`}>{STATUS[x.status].text}</span>
            </div>
            <dl className="mt-2 grid grid-cols-[1fr_1.4fr_0.8fr] gap-3">
              <div>
                <dt className="label text-[9px] text-muted">AI auctions</dt>
                <dd className="display mt-1 text-[26px] leading-tight">{x.ai}</dd>
                {x.note && <dd className="text-[11px] text-muted">{x.note}</dd>}
              </div>
              <div>
                <dt className="label text-[9px] text-muted">Real auctions</dt>
                <dd className="text-[12px]">{x.real}</dd>
              </div>
              <div>
                <dt className="label text-[9px] text-muted">Target</dt>
                <dd className="text-[12px]">{x.target}</dd>
              </div>
            </dl>
          </li>
        ))}
      </ul>
    </section>
  )
}

function WhoSells({ r, players }: { r: ProofResult; players: Player[] }) {
  const byId = useMemo(() => new Map(players.map((p) => [p.id, p])), [players])
  const med = (xs: number[]) => xs.slice().sort((x, y) => x - y)[Math.floor(xs.length / 2)]
  const most = r.players.filter((p) => p.sold).sort((x, y) => y.sold - x.sold || y.p50 - x.p50).slice(0, 10)
  const vets = r.players.filter((p) => lapsedVeteran(byId.get(p.id)!)).sort((x, y) => y.sold - x.sold).slice(0, 8)
  const vetCount = players.filter(lapsedVeteran).length
  const vetExpected = players.filter(lapsedVeteran).reduce((s, p) => s + (p.p_sell ?? 1), 0)
  return (
    <section className="mt-8 grid gap-3.5 lg:grid-cols-2 lg:gap-[18px]">
      <div className="card card-pad">
        <h2 className="label text-[12px]">Sold most often</h2>
        <p className="mt-1 text-[13px] text-muted">Share of the {r.runs} auctions where he was sold, and his median price.</p>
        <ol className="mt-2 text-[13px]">
          {most.map((p) => (
            <li key={p.id} className="flex justify-between gap-2 border-t border-line py-2 first:border-t-0">
              <span className="truncate">{p.name}</span>
              <span className="shrink-0 tabular-nums">
                <b>{pct(p.sold / r.runs)}</b> · ₹{med(p.prices).toFixed(2)} cr (P50 {p.p50})
              </span>
            </li>
          ))}
        </ol>
      </div>
      <div className="card card-pad">
        <h2 className="label text-[12px]">Lapsed veterans</h2>
        <p className="mt-1 text-[13px] text-muted">
          The pool has {vetCount} of them. The sell model gives each a chance (market interest); together it expects{' '}
          {vetExpected.toFixed(1)} to be sold. The AI teams buy {n2(r.lapsed_veterans_per_run)} per auction: a team also
          needs his role.
        </p>
        <ol className="mt-2 text-[13px]">
          {vets.map((p) => (
            <li key={p.id} className="flex justify-between gap-2 border-t border-line py-2 first:border-t-0">
              <span className="truncate">
                {p.name} ({p.age?.toFixed(0)}, last IPL {p.ipl_last_season ?? 'never'})
              </span>
              <span className="shrink-0 tabular-nums">
                sold <b>{pct(p.sold / r.runs)}</b> · interest {pct(p.p_sell)}
              </span>
            </li>
          ))}
        </ol>
      </div>
    </section>
  )
}

function Models({ card }: { card: Card }) {
  const s = card.sell_model
  const coef = s ? Object.entries(s.coefficients_per_sd).sort((x, y) => Math.abs(y[1]) - Math.abs(x[1])).slice(0, 5) : []
  return (
    <section className="mt-8 grid items-start gap-3.5 lg:grid-cols-2 lg:gap-[18px]">
      {s && (
        <div className="card card-pad text-[13px]">
          <h2 className="label text-[12px]">Who gets a bid: the sell model</h2>
          <p className="mt-2 text-muted">
            {s.model}. Trained on {s.train}; tested on {s.test} (not seen in training). Label: sold or not at that auction.
          </p>
          <dl className="mt-3 grid grid-cols-2 gap-3">
            <div className="rounded-tile border-l-4 border-mark bg-soft px-3 py-2.5">
              <dt className="label text-[9px] text-muted">AUC (test)</dt>
              <dd className="display text-[24px]">{s.test_auc}</dd>
              <dd className="text-[11px] text-muted">"Played IPL last season": {s.baseline_played_ipl_last_season.auc}</dd>
            </div>
            <div className="rounded-tile border-l-4 border-mark bg-soft px-3 py-2.5">
              <dt className="label text-[9px] text-muted">F1 at 0.5 (test)</dt>
              <dd className="display text-[24px]">{s.test_f1_at_0_5}</dd>
              <dd className="text-[11px] text-muted">Baseline {s.baseline_played_ipl_last_season.f1}; plan target 0.60</dd>
            </div>
          </dl>
          <p className="mt-3 font-semibold">Expected against real sales</p>
          <ul className="text-muted">
            {Object.entries(s.test_by_year).map(([y, v]) => (
              <li key={y}>
                {y}: {v.register} on the register, expected {v.expected_sold} sold, real {v.sold}
              </li>
            ))}
          </ul>
          <p className="mt-3 font-semibold">Strongest features (effect per standard deviation)</p>
          <p className="text-muted">{coef.map(([k, v]) => `${k.replace(/_/g, ' ')} ${v > 0 ? '+' : ''}${v}`).join(' · ')}</p>
          <p className="mt-3 font-semibold">Known limits</p>
          <ul className="list-disc pl-5 text-muted">
            {s.limits.map((l) => (
              <li key={l}>{l}</li>
            ))}
          </ul>
        </div>
      )}
      <div className="card card-pad text-[13px]">
        <h2 className="label text-[12px]">How much: the price model</h2>
        <p className="mt-2 text-muted">
          {card.model}. Trained on {card.train}; tested on {card.test}.
        </p>
        <dl className="mt-3 grid grid-cols-2 gap-3">
          <div className="rounded-tile border-l-4 border-mark bg-soft px-3 py-2.5">
            <dt className="label text-[9px] text-muted">Mean error (test)</dt>
            <dd className="display text-[24px]">₹{card.mae_cr} cr</dd>
            <dd className="text-[11px] text-muted">
              Last IPL price: ₹{card.baselines.last_price.mae_cr} cr ({card.baselines.last_price.n} sales; model on them ₹
              {card.baselines.last_price.model_mae_cr_same_rows} cr)
            </dd>
          </div>
          <div className="rounded-tile border-l-4 border-mark bg-soft px-3 py-2.5">
            <dt className="label text-[9px] text-muted">Rank correlation (test)</dt>
            <dd className="display text-[24px]">{card.spearman}</dd>
            <dd className="text-[11px] text-muted">Middle error ₹{card.median_ae_cr} cr</dd>
          </div>
          <div className="rounded-tile border-l-4 border-mark bg-soft px-3 py-2.5">
            <dt className="label text-[9px] text-muted">Prices inside P10-P90</dt>
            <dd className="display text-[24px]">{pct(card.band_coverage_p10_p90)}</dd>
            <dd className="text-[11px] text-muted">Target 75-85%</dd>
          </div>
          {card.pool_band_width_median && (
            <div className="rounded-tile border-l-4 border-warn bg-soft px-3 py-2.5">
              <dt className="label text-[9px] text-muted">Band width (median P90 / P10)</dt>
              <dd className="display text-[24px]">{card.pool_band_width_median}×</dd>
              <dd className="text-[11px] text-muted">Wide: the plan's target of 4× was cut</dd>
            </div>
          )}
        </dl>
        <p className="mt-3 font-semibold">Assumptions</p>
        <ul className="list-disc pl-5 text-muted">
          {card.assumptions.map((l) => (
            <li key={l}>{l}</li>
          ))}
        </ul>
      </div>
    </section>
  )
}

function Limits({ r, card, derived }: { r: ProofResult; card: Card | null; derived: boolean }) {
  const real = card?.real_auctions?.seasons ?? {}
  const r26 = real['2026']
  const items = [
    r26?.top10_median_price_over_p50 !== undefined && r.top10_median_over_p50 < r26.top10_median_price_over_p50 &&
      `AI teams pay less for the stars than real teams do: the top 10 sales go at ${n2(r.top10_median_over_p50)}× P50, real 2026 at ${n2(r26.top10_median_price_over_p50)}×.`,
    r26 && r.new_spend_share < r26.new_spend_share &&
      `AI teams spend less on players new to the IPL: ${pct(r.new_spend_share)} of spend, real 2026 ${pct(r26.new_spend_share)}. The data has little recent form for uncapped Indian players (SMAT data ends in December 2024).`,
    r.lapsed_veterans_per_run > 2 &&
      `Lapsed veterans: ${n2(r.lapsed_veterans_per_run)} per auction against 1-2 in the real auctions. The 2027 pool has many of them, and the sell model gives each a small chance.`,
    `The AI teams sell ${r.sold_per_run.toFixed(0)} players per auction for ${r.slots} open slots: they stop when their gaps are filled.`,
    derived && 'The pool is derived from the data, not the official register. The real register comes out before the auction.',
    !derived &&
      'Players on the official list with no match in our data get a price band from the base price only, and a low chance to be sold.',
  ].filter(Boolean) as string[]
  return (
    <section className="card card-pad mt-8">
      <h2 className="label text-[12px]">What it does not do well</h2>
      <ul className="mt-3 list-disc space-y-1.5 pl-5 text-[14px] text-muted">
        {items.map((x) => (
          <li key={x}>{x}</li>
        ))}
      </ul>
    </section>
  )
}

export default function AuctionProof() {
  const state = useApi<StateData>('/api/auction/state')
  const [seed, setSeed] = useState(1)
  const [done, setDone] = useState(0)
  const [result, setResult] = useState<ProofResult | null>(null)
  const run = useCallback(
    async (first: number) => {
      if (!state.data) return
      setResult(null)
      setDone(0)
      setSeed(first)
      const d = state.data
      setResult(await runProofAsync({ players: d.players, teams: d.teams, rules: d.rules }, RUNS, first, setDone))
    },
    [state.data],
  )
  // Run once when the pool arrives (a ref: React runs effects twice in development).
  const started = useRef(false)
  useEffect(() => {
    if (!state.data || started.current) return
    started.current = true
    void run(1)
  }, [state.data, run])

  if (state.loading && !state.data) return <Loading label="Loading the auction pool" />
  if (state.error || !state.data) return <ErrorBox message={state.error ?? 'The auction could not load.'} />
  const card = state.data.pool.model_card
  return (
    <Page className="py-6">
      <p className="label text-[12px] text-accent-text">Mock IPL 2027 auction</p>
      <h1 className="display mt-3 text-[34px] uppercase lg:text-[52px]">Does the AI work?</h1>
      <p className="mt-3 max-w-[780px] text-[15px] text-muted">
        Your browser runs {RUNS} auctions with AI teams only, on the pool you play against, with the engine you bid
        against. Each number has a target we set before the test and, where the data has it, the same number for the real
        IPL auctions of 2024-2026. Seeds {seed} to {seed + RUNS - 1}: the same seeds give the same numbers.
      </p>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        {state.data.pool.derived && <Tag tone="soft">{state.data.pool.label}</Tag>}
        <button
          onClick={() => void run(1 + Math.floor(Math.random() * 1_000_000))}
          disabled={!result}
          className="btn btn-secondary"
        >
          Run again with new seeds
        </button>
        <Link to="/auction" className="btn btn-primary">
          Back to the auction
        </Link>
      </div>

      {!result ? (
        <div className="card card-pad mt-6" role="status">
          <p className="display text-[32px] uppercase">Running auction {done} of {RUNS}</p>
          <div className="mt-4 h-1.5 rounded-full bg-soft">
            <div className="h-1.5 rounded-full bg-mark" style={{ width: `${(100 * done) / RUNS}%` }} />
          </div>
        </div>
      ) : (
        <>
          <p className="mt-4 text-[13px] text-muted">
            {result.runs} auctions in {(result.ms / 1000).toFixed(1)} s · {result.sold_per_run.toFixed(1)} players and ₹
            {result.spend_per_run.toFixed(0)} cr per auction
          </p>
          <Calibration r={result} card={card} purseTotal={state.data.teams.reduce((s, t) => s + t.purse_cr, 0)} />
          <Checks r={result} card={card} />
          <WhoSells r={result} players={state.data.players} />
          {card && <Models card={card} />}
          <Limits r={result} card={card} derived={state.data.pool.derived} />
        </>
      )}
    </Page>
  )
}
