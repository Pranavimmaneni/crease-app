// "Does this work?": many AI-only auctions on the pool you play against, measured with the same rules as the real
// auctions in the API's model card (api/app/auction/backtest.py). Code only, no model call. The same seeds give
// the same numbers. web/tests/engine.test.ts runs the gates on these numbers.
import {
  aiStep,
  closeLot,
  createAuction,
  needWeight,
  startLot,
  violations,
  type Player,
  type Rules,
  type TeamInit,
} from './engine.ts'

/** W-48 calibration ranges (plan v3). The proof tab table and web/tests/engine.test.ts use these. */
export const CALIBRATION = [
  { key: 'top10_median_over_p50', label: 'Top 10 sales: median price / P50', lo: 2.3, hi: 3.0, fmt: 'x' },
  { key: 'new_spend_share', label: 'Spend on players new to the IPL', lo: 0.2, hi: 0.35, fmt: 'pct' },
  { key: 'purse_spent_share', label: 'Purse spent', lo: 0.85, hi: 0.95, fmt: 'pct' },
  { key: 'above_p90_share', label: 'Sales above P90', lo: 0.08, hi: 0.13, fmt: 'pct' },
  { key: 'median_over_p50', label: 'Median price / P50', lo: 0.9, hi: 1.25, fmt: 'x' },
] as const
export type CalibrationKey = (typeof CALIBRATION)[number]['key']

/** The calibration numbers of a proof result. Purse spent = spend per auction / the teams' starting purses. */
export function calibrationValues(r: ProofResult, purseTotal: number): Record<CalibrationKey, number> {
  return {
    top10_median_over_p50: r.top10_median_over_p50,
    new_spend_share: r.new_spend_share,
    purse_spent_share: purseTotal ? Math.round((r.spend_per_run / purseTotal) * 1000) / 1000 : 0,
    above_p90_share: r.above_p90_share,
    median_over_p50: r.median_over_p50,
  }
}

export const AUCTION_SEASON = 2027
export const VETERAN_AGE = 34
// "Lapsed": played IPL before, but no IPL match in the 2 seasons before the auction (2025, 2026).
export const lapsed = (p: Player) => !!p.ipl_last_season && p.ipl_last_season < AUCTION_SEASON - 2
export const isNew = (p: Player) => !p.ipl_last_season
export const lapsedVeteran = (p: Player) => (lapsed(p) || isNew(p)) && (p.age ?? 0) >= VETERAN_AGE

export interface ProofInput {
  players: Player[]
  teams: TeamInit[]
  rules: Rules
}

export interface PlayerTally {
  id: number
  name: string
  age: number | null
  ipl_last_season: number | null
  p_sell: number
  p50: number
  sold: number // runs in which he was sold
  prices: number[]
}

export interface ProofResult {
  runs: number
  first_seed: number
  ms: number
  slots: number
  expected_sold: number // sum of p_sell over the pool
  violations: number
  violation_examples: string[]
  sold_per_run: number
  spend_per_run: number
  lapsed_veterans_per_run: number
  lapsed_veterans_worst_run: number
  lapsed_spend_share: number
  new_spend_share: number
  above_p90_share: number
  below_p10_share: number
  big_buy_share: number // team-runs where one buy is 50% or more of the starting purse
  push_wins_no_need: number
  need_fit_share: number // sales to a team whose need weight for him is 0.6 or more
  median_over_p50: number
  top10_median_over_p50: number
  ai_buys: number
  ai_buys_with_reason: number // the buyer's reason is there, shows the engine's limit (or a stretch), and the price is within it
  // X-4: AI teams' first choices (shortlist teams only; a team with plan targets has none)
  first_choice_teams: number // AI teams with a first choice, per run
  first_choice_max_teams: number // the most AI teams with the same first choice, in the worst run
  first_choice_distinct_min: number // the fewest different first choices in one run
  first_choice_distinct_mean: number
  players: PlayerTally[]
}

const median = (xs: number[]) => {
  if (!xs.length) return 0
  const s = xs.slice().sort((x, y) => x - y)
  return s[Math.floor(s.length / 2)]
}

/** One AI-only auction, added to the running totals. */
function runOne(input: ProofInput, seed: number, acc: Acc) {
  const a = createAuction(input, { seed, userTeam: null })
  const firsts = new Map<number, number>()
  let withFirst = 0
  for (const code of a.order) {
    const f = a.teams[code].first
    if (a.teams[code].isUser || f === null) continue
    withFirst++
    firsts.set(f, (firsts.get(f) ?? 0) + 1)
  }
  acc.firstTeams = Math.max(acc.firstTeams, withFirst)
  acc.firstMax = Math.max(acc.firstMax, 0, ...firsts.values())
  acc.firstDistinct.push(firsts.size)
  const sales: { pid: number; team: string; price: number }[] = []
  while (a.round !== 'done') {
    const live = startLot(a)
    if (!live) break
    for (let g = 0; g < 400; g++) if (!aiStep(a, live)) break
    let fit = 0
    let pushed = false
    if (live.holder) {
      fit = needWeight(a.teams[live.holder], live.lot.player)
      pushed = (live.limits[live.holder] ?? 0) < (live.price ?? 0) - 1e-9
    }
    const holder = live.holder
    const stretched = live.events.some((e) => e.team === holder && e.kind === 'stretch')
    const engineLimit = holder ? Math.max(live.limits[holder] ?? 0, live.enforcer[holder] ?? 0) : 0
    const r = closeLot(a, live)
    if (!r.sold || !holder || r.price === null) continue
    sales.push({ pid: r.player_id, team: holder, price: r.price })
    if (pushed && fit <= 0.4) acc.pushNoNeed++
    if (fit >= 0.6) acc.fit++
    acc.aiBuys++
    // The buyer's reason is there, the price is within the engine's limit, and the reason shows that limit
    // (or the feed shows the stretch that raised it). A push bid is within the push price (engineLimit).
    const why = r.why
    const shown = !!why && (Math.abs(why.limit_cr - (live.limits[holder] ?? 0)) < 0.005 || stretched)
    if (shown && r.price <= engineLimit + 1e-9) acc.withReason++
  }
  const v = violations(a)
  acc.violations += v.length
  if (v.length && acc.examples.length < 5) acc.examples.push(`seed ${seed}: ${v[0]}`)
  let vets = 0
  for (const s of sales) {
    const p = acc.byId.get(s.pid)!
    acc.sold++
    acc.spend += s.price
    if (lapsed(p)) acc.lapsedSpend += s.price
    if (isNew(p)) acc.newSpend += s.price
    if (lapsedVeteran(p)) vets++
    if (s.price > p.p90 + 1e-9) acc.over++
    if (s.price < p.p10 - 1e-9) acc.under++
    if (s.price / acc.purse[s.team] >= 0.5) acc.bigBuys.add(`${seed}:${s.team}`)
    acc.ratio.push(s.price / p.p50)
    const t = acc.tally.get(s.pid)!
    t.sold++
    t.prices.push(s.price)
  }
  acc.vets += vets
  acc.worstVets = Math.max(acc.worstVets, vets)
  for (const s of sales.slice().sort((x, y) => y.price - x.price).slice(0, 10)) acc.topRatio.push(s.price / acc.byId.get(s.pid)!.p50)
  acc.teamRuns += a.order.length
}

interface Acc {
  byId: Map<number, Player>
  purse: Record<string, number>
  tally: Map<number, PlayerTally>
  sold: number
  spend: number
  lapsedSpend: number
  newSpend: number
  vets: number
  worstVets: number
  over: number
  under: number
  bigBuys: Set<string>
  teamRuns: number
  pushNoNeed: number
  fit: number
  aiBuys: number
  withReason: number
  violations: number
  examples: string[]
  ratio: number[]
  topRatio: number[]
  firstTeams: number
  firstMax: number
  firstDistinct: number[]
}

function newAcc(input: ProofInput): Acc {
  return {
    byId: new Map(input.players.map((p) => [p.id, p])),
    purse: Object.fromEntries(input.teams.map((t) => [t.team, t.purse_cr])),
    tally: new Map(
      input.players.map((p) => [
        p.id,
        { id: p.id, name: p.name, age: p.age ?? null, ipl_last_season: p.ipl_last_season ?? null, p_sell: p.p_sell ?? 1, p50: p.p50, sold: 0, prices: [] },
      ]),
    ),
    sold: 0, spend: 0, lapsedSpend: 0, newSpend: 0, vets: 0, worstVets: 0, over: 0, under: 0, bigBuys: new Set(),
    teamRuns: 0, pushNoNeed: 0, fit: 0, aiBuys: 0, withReason: 0, violations: 0, examples: [], ratio: [], topRatio: [],
    firstTeams: 0, firstMax: 0, firstDistinct: [],
  }
}

function finish(input: ProofInput, acc: Acc, runs: number, firstSeed: number, ms: number): ProofResult {
  const r3 = (x: number) => Math.round(x * 1000) / 1000
  return {
    runs,
    first_seed: firstSeed,
    ms: Math.round(ms),
    slots: input.teams.reduce((s, t) => s + t.slots, 0),
    expected_sold: Math.round(input.players.reduce((s, p) => s + (p.p_sell ?? 1), 0) * 10) / 10,
    violations: acc.violations,
    violation_examples: acc.examples,
    sold_per_run: r3(acc.sold / runs),
    spend_per_run: r3(acc.spend / runs),
    lapsed_veterans_per_run: r3(acc.vets / runs),
    lapsed_veterans_worst_run: acc.worstVets,
    lapsed_spend_share: r3(acc.lapsedSpend / (acc.spend || 1)),
    new_spend_share: r3(acc.newSpend / (acc.spend || 1)),
    above_p90_share: r3(acc.over / (acc.sold || 1)),
    below_p10_share: r3(acc.under / (acc.sold || 1)),
    big_buy_share: r3(acc.bigBuys.size / (acc.teamRuns || 1)),
    push_wins_no_need: acc.pushNoNeed,
    need_fit_share: r3(acc.fit / (acc.aiBuys || 1)),
    median_over_p50: r3(median(acc.ratio)),
    top10_median_over_p50: r3(median(acc.topRatio)),
    ai_buys: acc.aiBuys,
    ai_buys_with_reason: acc.withReason,
    first_choice_teams: acc.firstTeams,
    first_choice_max_teams: acc.firstMax,
    first_choice_distinct_min: acc.firstDistinct.length ? Math.min(...acc.firstDistinct) : 0,
    first_choice_distinct_mean: r3(acc.firstDistinct.reduce((s, x) => s + x, 0) / (acc.firstDistinct.length || 1)),
    players: [...acc.tally.values()],
  }
}

/** Run `runs` AI-only auctions with seeds firstSeed, firstSeed + 1, ... (all at once). */
export function runProof(input: ProofInput, runs = 200, firstSeed = 1): ProofResult {
  const t0 = performance.now()
  const acc = newAcc(input)
  for (let i = 0; i < runs; i++) runOne(input, firstSeed + i, acc)
  return finish(input, acc, runs, firstSeed, performance.now() - t0)
}

/** The same, in small steps, so the page stays responsive. */
export async function runProofAsync(
  input: ProofInput,
  runs = 200,
  firstSeed = 1,
  onProgress?: (done: number) => void,
): Promise<ProofResult> {
  const t0 = performance.now()
  const acc = newAcc(input)
  for (let i = 0; i < runs; i++) {
    runOne(input, firstSeed + i, acc)
    if (i % 10 === 9) {
      onProgress?.(i + 1)
      await new Promise((r) => setTimeout(r, 0))
    }
  }
  onProgress?.(runs)
  return finish(input, acc, runs, firstSeed, performance.now() - t0)
}
