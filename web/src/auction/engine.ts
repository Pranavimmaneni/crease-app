// Mock IPL 2027 auction engine (PRD v2 4.5 step 5). Runs in the browser: no model call for a bid.
//
// Market gate: a player opens only if the market wants him. Each lot draws u (seeded); if u > p_sell (sell model,
// api/app/auction/sell.py), no AI team bids. The user may still bid; then the AI teams stay out.
// AI willingness for a player = min(P50 x need x modifiers x noise, P90 cap or target max, budget cap,
// purse - reserve). Budget cap = a share of the spendable purse that depends on the gap (high / medium / none).
// Realism rules: (1) needs update after each buy; (2) a team with spare purse may push a price up, but only to a
// price it would itself pay for the player; (3) two-team bidding wars can stretch a limit once (at most 10%);
// (4) late in the auction, teams with purse to spare spend more and teams short of players save.
// Every random number comes from a seeded generator, so a run with the same seed gives the same result.
// Plain TypeScript with no imports: Node runs the tests on this file directly (web/tests/engine.test.ts).

export type Role = 'batter' | 'keeper' | 'allrounder' | 'bowler'

export interface Player {
  id: number
  player_id: number | null
  name: string
  overseas: boolean
  capped: boolean
  role: Role
  bowl: 'pace' | 'spin' | null
  age: number | null
  base_cr: number
  p10: number
  p50: number
  p90: number
  last_price_cr?: number | null
  last_team?: string | null
  reason?: string
  nationality?: string | null
  form?: Record<string, number | null>
  p_sell?: number // sell model: chance any team buys him (1 when the pool has no sell model)
  sell_drivers?: { label: string; effect: 'up' | 'down'; logit: number }[]
  ipl_last_season?: number | null
  ipl_matches_2y?: number
  last_auction?: { season: number; called: boolean } | null
}

export interface Gap {
  role: string
  priority: 'high' | 'medium'
  count: number
  overseas_ok: boolean
}

export interface Plan {
  targets: { player_id: number; tier: number; max_bid_cr: number; reason?: string }[]
  modifiers: {
    indian_capped_premium: number
    uncapped_smat_premium: number
    age_horizon_yrs: number
    aggression: number
    bid_war_tolerance: number
    home_venue_fit_w?: number
    captaincy_bonus_cr?: number
  }
  gaps: Gap[]
}

export interface TeamInit {
  team: string
  name: string
  purse_cr: number
  squad_size: number
  overseas_held: number
  slots: number
  overseas_slots: number
  counts: Record<string, number>
  plan: Plan | null
}

export interface Rules {
  squad_min: number
  squad_max: number
  overseas_max: number
  increments: { from_cr: number; step_cr: number }[]
}

export interface Buy {
  player_id: number
  name: string
  role: Role
  bowl: 'pace' | 'spin' | null
  overseas: boolean
  price: number
  lot: number
  auto?: boolean
}

export interface TeamState {
  code: string
  name: string
  purse: number
  squad: number
  overseas: number
  counts: Record<string, number>
  needs: Gap[]
  plan: Plan | null
  targets: Map<number, { tier: number; max: number }>
  bought: Buy[]
  isUser: boolean
}

export interface Lot {
  no: number
  set: string
  player: Player
}

export interface LotResult {
  no: number
  set: string
  player_id: number
  name: string
  sold: boolean
  team: string | null
  price: number | null
  bids: number
  live: boolean
  round: 'main' | 'accelerated'
}

export interface Auction {
  seed: number
  rules: Rules
  teams: Record<string, TeamState>
  order: string[]
  lots: Lot[]
  next: number
  results: LotResult[]
  userTeam: string | null
  round: 'main' | 'accelerated' | 'done'
  accelerated: Lot[]
}

export interface LiveLot {
  lot: Lot
  price: number | null // current bid; null = no bid yet (the opening bid is the base price)
  holder: string | null
  bids: number
  history: { team: string; price: number }[]
  limits: Record<string, number>
  enforcer: Record<string, number>
  warUsed: Record<string, boolean>
  market: { p_sell: number; draw: number; open: boolean } // the market gate for this lot
  rng: () => number
}

const MIN_PRICE = 0.3
// Calibration (1 Dec): 200 AI-only runs on the real pool; gates in web/tests/engine.test.ts.
// The 29 Nov values (MARKET 1.3, noise sd 0.4, a 'rich' purse-per-slot factor up to 2.2) gave 8x price spreads
// and bought lapsed veterans in every run; the sell-model gate and the budget cap replace them.
const NOISE_SD = 0.12 // spread of team-to-team valuations (log scale)
const NEED_FLOOR = 0.4 // weight for a player who fills no gap (depth still has a value)
const NEED_HIGH = 1.05 // value premium for a player who fills a high-priority gap
const NEED_MEDIUM = 0.9
const CAP_SHARE = { high: 0.45, medium: 0.3, none: 0.15 } // largest share of spendable purse for one player
const P90_CAP = 1.35 // a limit is at most 1.35 x P90 (target max bid when the team plan has one)
// Purse pressure: in a mini auction a team with a lot of purse for each open slot pays more for a player it
// needs (real 2026: teams spent 91% of their purse). Pressure = purse per open slot / PRESSURE_REF, in
// [PRESSURE_MIN, PRESSURE_MAX]; only for a player who fills a gap. The caps above still apply.
const PRESSURE_REF = 2.5
const PRESSURE_MIN = 0.85
const PRESSURE_MAX = 2.4
const STAR_FROM = 1.5 // pressure starts at P50 1.5 cr ...
const STAR_SPAN = 4 // ... and is full at P50 5.5 cr
const ENFORCE_P = 0.5 // chance a team with spare purse pushes a good player's price up
// The same balanced-squad targets as the API's team plans (api/app/auction/plans.py).
const TARGET: Record<string, number> = { keeper: 2, batter: 6, allrounder: 5, bowler: 8, pace: 6, spin: 4 }
const DEFAULT_MODS: Plan['modifiers'] = {
  indian_capped_premium: 1,
  uncapped_smat_premium: 1,
  age_horizon_yrs: 3,
  aggression: 1,
  bid_war_tolerance: 0.5,
}

// ---------------------------------------------------------------- random numbers

export function rngFrom(seed: number): () => number {
  // mulberry32
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

function mix(...parts: number[]): number {
  let h = 2166136261
  for (const p of parts) {
    h ^= p >>> 0
    h = Math.imul(h, 16777619) >>> 0
  }
  return h >>> 0
}

function normal(rng: () => number): number {
  const u = Math.max(rng(), 1e-9)
  const v = rng()
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v)
}

function shuffle<T>(items: T[], rng: () => number): T[] {
  const out = items.slice()
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(rng() * (i + 1))
    ;[out[i], out[j]] = [out[j], out[i]]
  }
  return out
}

const round2 = (x: number) => Math.round(x * 100) / 100

// ---------------------------------------------------------------- set-up

export function gapsFromCounts(counts: Record<string, number>, overseasSlots: number): Gap[] {
  const gaps: Gap[] = []
  for (const role of ['keeper', 'batter', 'allrounder', 'bowler', 'pace', 'spin']) {
    const short = TARGET[role] - (counts[role] ?? 0)
    if (short > 0)
      gaps.push({
        role,
        priority: short >= 2 || (counts[role] ?? 0) === 0 ? 'high' : 'medium',
        count: short,
        overseas_ok: overseasSlots > 0,
      })
  }
  return gaps
}

function setName(p: Player): string {
  const kind =
    p.role === 'bowler' || p.role === 'allrounder'
      ? p.role === 'bowler'
        ? p.bowl === 'spin'
          ? 'spin bowlers'
          : 'fast bowlers'
        : 'all-rounders'
      : p.role === 'keeper'
        ? 'wicketkeepers'
        : 'batters'
  return `${p.capped ? 'Capped' : 'Uncapped'} ${kind}`
}

/** Lot order as at the IPL: a marquee set first, then sets by capped status and role; shuffled inside a set. */
export function lotOrder(players: Player[], seed: number, marquee = 12, setSize = 10): Lot[] {
  const rng = rngFrom(mix(seed, 7))
  const byValue = players.slice().sort((a, b) => b.p50 - a.p50 || a.name.localeCompare(b.name))
  const sets: { name: string; players: Player[] }[] = [{ name: 'Marquee', players: byValue.slice(0, marquee) }]
  const groups = new Map<string, Player[]>()
  for (const p of byValue.slice(marquee)) {
    const key = setName(p)
    groups.set(key, [...(groups.get(key) ?? []), p])
  }
  const groupOrder = [
    'Capped batters',
    'Capped all-rounders',
    'Capped wicketkeepers',
    'Capped fast bowlers',
    'Capped spin bowlers',
    'Uncapped batters',
    'Uncapped all-rounders',
    'Uncapped wicketkeepers',
    'Uncapped fast bowlers',
    'Uncapped spin bowlers',
  ]
  // Sets rotate through the groups, as the IPL does (batters 1, all-rounders 1, ..., batters 2, ...).
  const chunks = groupOrder.map((g) => {
    const list = groups.get(g) ?? []
    const out: { name: string; players: Player[] }[] = []
    for (let i = 0; i < list.length; i += setSize) out.push({ name: `${g} ${i / setSize + 1}`, players: list.slice(i, i + setSize) })
    return out
  })
  for (let k = 0; chunks.some((c) => c.length > k); k++) for (const c of chunks) if (c[k]) sets.push(c[k])
  const lots: Lot[] = []
  for (const s of sets) for (const p of shuffle(s.players, rng)) lots.push({ no: lots.length + 1, set: s.name, player: p })
  return lots
}

export function createAuction(
  init: { players: Player[]; teams: TeamInit[]; rules: Rules },
  opts: { seed: number; userTeam?: string | null },
): Auction {
  const teams: Record<string, TeamState> = {}
  for (const t of init.teams) {
    const plan = t.plan
    teams[t.team] = {
      code: t.team,
      name: t.name,
      purse: t.purse_cr,
      squad: t.squad_size,
      overseas: t.overseas_held,
      counts: { ...t.counts },
      needs: (plan?.gaps ?? gapsFromCounts(t.counts, t.overseas_slots)).map((g) => ({ ...g })),
      plan,
      targets: new Map((plan?.targets ?? []).map((x) => [x.player_id, { tier: x.tier, max: x.max_bid_cr }])),
      bought: [],
      isUser: t.team === opts.userTeam,
    }
  }
  return {
    seed: opts.seed,
    rules: init.rules,
    teams,
    order: init.teams.map((t) => t.team),
    lots: lotOrder(init.players, opts.seed),
    next: 0,
    results: [],
    userTeam: opts.userTeam ?? null,
    round: 'main',
    accelerated: [],
  }
}

// ---------------------------------------------------------------- rules

export function increment(price: number, rules: Rules): number {
  let step = rules.increments[0]?.step_cr ?? 0.05
  for (const r of rules.increments) if (price >= r.from_cr - 1e-9) step = r.step_cr
  return step
}

export function nextPrice(live: LiveLot, rules: Rules): number {
  return live.price === null ? live.lot.player.base_cr : round2(live.price + increment(live.price, rules))
}

/** Purse that must stay free so the team can still reach the minimum squad at the lowest base price. */
export function reserveNeeded(t: TeamState, rules: Rules, afterBuy = true): number {
  const after = t.squad + (afterBuy ? 1 : 0)
  return Math.max(0, rules.squad_min - after) * MIN_PRICE
}

export function canAfford(t: TeamState, p: Player, price: number, rules: Rules): boolean {
  if (t.squad >= rules.squad_max) return false
  if (p.overseas && t.overseas >= rules.overseas_max) return false
  return t.purse - price >= reserveNeeded(t, rules) - 1e-9
}

export function needWeight(t: TeamState, p: Player): number {
  let w = NEED_FLOOR
  for (const g of t.needs) {
    if (g.count <= 0) continue
    const fits =
      p.role === g.role ||
      ((g.role === 'pace' || g.role === 'spin') && p.bowl === g.role && (p.role === 'bowler' || p.role === 'allrounder'))
    if (fits) w = Math.max(w, g.priority === 'high' ? 1 : 0.6)
  }
  return w
}

/** Purse the team can spend now and still reach the minimum squad. */
export function spendable(t: TeamState, rules: Rules): number {
  return Math.max(0, t.purse - reserveNeeded(t, rules))
}

/** Largest price the team will pay for one player, from its purse and how much it needs him. */
export function budgetCap(t: TeamState, p: Player, rules: Rules): number {
  const need = needWeight(t, p)
  const share = need >= 1 ? CAP_SHARE.high : need >= 0.6 ? CAP_SHARE.medium : CAP_SHARE.none
  return round2(spendable(t, rules) * share)
}

function lotsLeft(a: Auction): number {
  return a.round === 'main' ? a.lots.length - a.next : a.accelerated.length
}

// ---------------------------------------------------------------- willingness

export function willingness(a: Auction, t: TeamState, p: Player, rng: () => number): number {
  const rules = a.rules
  if (!canAfford(t, p, p.base_cr, rules)) return 0
  const m = t.plan?.modifiers ?? DEFAULT_MODS
  const need = needWeight(t, p)
  const open = rules.squad_max - t.squad
  const short = Math.max(0, rules.squad_min - t.squad)
  // A full-enough squad with no gap for this role rarely buys depth.
  if (need <= NEED_FLOOR && t.squad >= rules.squad_min && open <= 2 && !t.targets.has(p.id)) return 0
  let band = p.p50 * m.aggression * (need >= 1 ? NEED_HIGH : need >= 0.6 ? NEED_MEDIUM : NEED_FLOOR)
  if (!p.overseas && p.capped) band *= m.indian_capped_premium
  if (!p.capped) band *= m.uncapped_smat_premium
  if (p.age !== null && p.age > 30 + m.age_horizon_yrs) band *= 0.85
  const target = t.targets.get(p.id)
  if (target) band *= target.tier === 1 ? 1.25 : target.tier === 2 ? 1.1 : 1.0
  const noise = Math.exp(NOISE_SD * normal(rng))
  const left = Math.max(1, lotsLeft(a))
  const perSlot = t.purse / Math.max(1, Math.min(open, left))
  // Late auction: spend or save (rule 4).
  let late = 1
  if (left < 60 && perSlot > p.p50 * 1.5) late = 1 + 0.3 * (1 - left / 60) // purse to spare: spend
  if (short > 0 && t.purse / short < 1.0) late *= 0.6 // short of players and money: save
  // Teams put spare purse into the best players, not into every player: the pressure grows with P50.
  const star = Math.min(1, Math.max(0, (p.p50 - STAR_FROM) / STAR_SPAN))
  const raw = Math.min(PRESSURE_MAX, Math.max(PRESSURE_MIN, spendable(t, rules) / Math.max(1, Math.min(open, left)) / PRESSURE_REF))
  const pressure = need >= 0.6 ? 1 + (raw - 1) * (raw > 1 ? star : 1) : 1
  let w = band * noise * late * pressure
  const cap = target ? target.max : p.p90 * m.aggression * P90_CAP
  w = Math.min(w, cap, budgetCap(t, p, rules), spendable(t, rules))
  // A team short of the minimum squad must buy: it bids at least the base price.
  if (a.round === 'accelerated' && short > 0) w = Math.max(w, p.base_cr)
  return w >= p.base_cr ? round2(w) : 0
}

// ---------------------------------------------------------------- one lot

export function startLot(a: Auction): LiveLot | null {
  const lot = a.round === 'main' ? a.lots[a.next] : a.accelerated[0]
  if (!lot) return null
  const rng = rngFrom(mix(a.seed, lot.no, a.round === 'main' ? 1 : 2))
  const p = lot.player
  // Market gate: a separate seeded stream, so the gate does not shift the other draws.
  const draw = rngFrom(mix(a.seed, lot.no, a.round === 'main' ? 11 : 12))()
  const pSell = p.p_sell ?? 1
  const market = { p_sell: pSell, draw: round2(draw), open: draw <= pSell }
  const limits: Record<string, number> = {}
  const enforcer: Record<string, number> = {}
  for (const code of a.order) {
    const t = a.teams[code]
    if (t.isUser) continue
    limits[code] = willingness(a, t, p, rng)
    if (!market.open) {
      // No market for him, except a team that must still reach the minimum squad in the accelerated round.
      const short = a.round === 'accelerated' && t.squad < a.rules.squad_min
      if (!short) limits[code] = 0
      continue
    }
    // Price-enforcing bids (rule 2): a team with purse to spare pushes a good player's price up. Only a team
    // with a gap for his role does it, and only to a price it would itself pay, so a win is still a fair buy.
    const m = t.plan?.modifiers ?? DEFAULT_MODS
    const push = round2(Math.min(p.p10 * (0.8 + 0.4 * rng()), p.p50 * 0.6))
    const need = needWeight(t, p)
    if (need >= 0.6 && limits[code] < p.p10 && t.purse > 8 && rng() < ENFORCE_P * m.aggression && push <= p.p50 * need &&
        canAfford(t, p, push, a.rules))
      enforcer[code] = push
  }
  return { lot, price: null, holder: null, bids: 0, history: [], limits, enforcer, warUsed: {}, market, rng }
}

function aiLimit(live: LiveLot, code: string): number {
  return Math.max(live.limits[code] ?? 0, live.enforcer[code] ?? 0)
}

/** The next AI bid, or null when no AI team will raise. Updates the lot. */
export function aiStep(a: Auction, live: LiveLot): { team: string; price: number } | null {
  const price = nextPrice(live, a.rules)
  const p = live.lot.player
  const candidates = a.order.filter((c) => {
    const t = a.teams[c]
    return !t.isUser && c !== live.holder && aiLimit(live, c) >= price - 1e-9 && canAfford(t, p, price, a.rules)
  })
  if (!candidates.length) {
    // Bidding war (rule 3): the holder's last rival may stretch its limit once.
    if (live.holder && live.price !== null && live.price > p.p50) {
      const rival = live.history.slice().reverse().find((h) => h.team !== live.holder)?.team
      if (rival && !a.teams[rival].isUser && !live.warUsed[rival]) {
        live.warUsed[rival] = true
        const tol = a.teams[rival].plan?.modifiers.bid_war_tolerance ?? 0.5
        const stretched = round2(live.limits[rival] * (1 + 0.2 * tol))
        if (live.rng() < tol && stretched >= price && canAfford(a.teams[rival], p, price, a.rules)) {
          live.limits[rival] = Math.min(stretched, a.teams[rival].purse - reserveNeeded(a.teams[rival], a.rules))
          if (live.limits[rival] >= price) return place(live, rival, price)
        }
      }
    }
    return null
  }
  // The keenest team usually bids next; sometimes another one does.
  const sorted = candidates.sort((x, y) => aiLimit(live, y) - aiLimit(live, x) || x.localeCompare(y))
  const pick = live.rng() < 0.6 || sorted.length === 1 ? sorted[0] : sorted[1 + Math.floor(live.rng() * (sorted.length - 1))]
  return place(live, pick, price)
}

function place(live: LiveLot, team: string, price: number) {
  live.price = price
  live.holder = team
  live.bids += 1
  live.history.push({ team, price })
  return { team, price }
}

/** A bid by the user's team. Returns a reason when the bid is not allowed. */
export function userBid(a: Auction, live: LiveLot): string | null {
  if (!a.userTeam) return 'You have no team.'
  if (live.holder === a.userTeam) return 'You already hold the bid.'
  const price = nextPrice(live, a.rules)
  const t = a.teams[a.userTeam]
  if (t.squad >= a.rules.squad_max) return `Your squad is full (${a.rules.squad_max}).`
  if (live.lot.player.overseas && t.overseas >= a.rules.overseas_max) return `You have ${a.rules.overseas_max} overseas players.`
  if (!canAfford(t, live.lot.player, price, a.rules))
    return `Keep ${reserveNeeded(t, a.rules).toFixed(2)} cr to reach ${a.rules.squad_min} players.`
  place(live, a.userTeam, price)
  return null
}

function applyBuy(t: TeamState, p: Player, price: number, lotNo: number, auto = false) {
  t.purse = round2(t.purse - price)
  t.squad += 1
  if (p.overseas) t.overseas += 1
  t.counts[p.role] = (t.counts[p.role] ?? 0) + 1
  if (p.bowl && (p.role === 'bowler' || p.role === 'allrounder')) t.counts[p.bowl] = (t.counts[p.bowl] ?? 0) + 1
  // Rule 1: needs update after each buy.
  for (const g of t.needs) {
    const fits =
      p.role === g.role ||
      ((g.role === 'pace' || g.role === 'spin') && p.bowl === g.role && (p.role === 'bowler' || p.role === 'allrounder'))
    if (fits && g.count > 0) {
      g.count -= 1
      if (g.count === 1 && g.priority === 'high') g.priority = 'medium'
    }
  }
  t.bought.push({ player_id: p.id, name: p.name, role: p.role, bowl: p.bowl, overseas: p.overseas, price, lot: lotNo, auto })
}

/** Close the lot: sold to the holder, or unsold (it may come back in the accelerated round). */
export function closeLot(a: Auction, live: LiveLot, isLive = false): LotResult {
  const p = live.lot.player
  const sold = live.holder !== null && live.price !== null
  if (sold) applyBuy(a.teams[live.holder!], p, live.price!, live.lot.no)
  const result: LotResult = {
    no: live.lot.no,
    set: live.lot.set,
    player_id: p.id,
    name: p.name,
    sold,
    team: sold ? live.holder : null,
    price: sold ? live.price : null,
    bids: live.bids,
    live: isLive,
    round: a.round === 'accelerated' ? 'accelerated' : 'main',
  }
  // A repeat lot in the accelerated round replaces the first 'unsold' result.
  if (a.round === 'accelerated') {
    const i = a.results.findIndex((r) => r.player_id === p.id && !r.sold)
    if (i >= 0 && sold) a.results[i] = result
    a.accelerated.shift()
  } else {
    a.results.push(result)
    a.next += 1
  }
  advanceRound(a)
  return result
}

function advanceRound(a: Auction) {
  if (a.round === 'main' && a.next >= a.lots.length) {
    a.round = 'accelerated'
    const short = a.order.some((c) => a.teams[c].squad < a.rules.squad_min)
    const unsold = a.results.filter((r) => !r.sold).map((r) => a.lots[r.no - 1])
    // Accelerated round: the unsold players come back, at most 30, best first.
    a.accelerated = short || unsold.length ? unsold.sort((x, y) => y.player.p50 - x.player.p50).slice(0, 30) : []
  }
  if (a.round === 'accelerated' && !a.accelerated.length) {
    fillToMinimum(a)
    a.round = 'done'
  }
}

/** A team still short of the minimum squad (only the user's, in practice) gets unsold players at base price. */
function fillToMinimum(a: Auction) {
  const taken = new Set(a.results.filter((r) => r.sold).map((r) => r.player_id))
  const free = a.lots
    .map((l) => l.player)
    .filter((p) => !taken.has(p.id))
    .sort((x, y) => x.base_cr - y.base_cr || y.p50 - x.p50)
  for (const code of a.order) {
    const t = a.teams[code]
    for (const p of free) {
      if (t.squad >= a.rules.squad_min) break
      if (taken.has(p.id) || !canAfford(t, p, p.base_cr, a.rules)) continue
      taken.add(p.id)
      applyBuy(t, p, p.base_cr, 0, true)
    }
  }
}

/** Run one lot with AI teams only (the user's team does not bid). */
export function simulateLot(a: Auction): LotResult | null {
  const live = startLot(a)
  if (!live) return null
  for (let guard = 0; guard < 400; guard++) if (!aiStep(a, live)) break
  return closeLot(a, live)
}

export function simulateAll(a: Auction): Auction {
  while (a.round !== 'done') simulateLot(a)
  return a
}

// ---------------------------------------------------------------- checks and summary

export function violations(a: Auction): string[] {
  const out: string[] = []
  for (const code of a.order) {
    const t = a.teams[code]
    if (t.purse < -1e-9) out.push(`${code}: purse below zero (${t.purse})`)
    if (t.squad > a.rules.squad_max) out.push(`${code}: squad ${t.squad} > ${a.rules.squad_max}`)
    if (a.round === 'done' && t.squad < a.rules.squad_min) out.push(`${code}: squad ${t.squad} < ${a.rules.squad_min}`)
    if (t.overseas > a.rules.overseas_max) out.push(`${code}: ${t.overseas} overseas > ${a.rules.overseas_max}`)
  }
  const sold = a.results.filter((r) => r.sold).map((r) => r.player_id)
  if (new Set(sold).size !== sold.length) out.push('a player was sold twice')
  return out
}

export interface Summary {
  seed: number
  user_team: string | null
  sold: number
  unsold: number
  spend_cr: number
  teams: { team: string; spend_cr: number; purse_left_cr: number; squad: number; overseas: number; buys: Buy[] }[]
  top: { name: string; team: string; price: number }[]
}

export function summary(a: Auction): Summary {
  const sold = a.results.filter((r) => r.sold)
  const teams = a.order.map((code) => {
    const t = a.teams[code]
    return {
      team: code,
      spend_cr: round2(t.bought.reduce((s, b) => s + b.price, 0)),
      purse_left_cr: t.purse,
      squad: t.squad,
      overseas: t.overseas,
      buys: t.bought,
    }
  })
  return {
    seed: a.seed,
    user_team: a.userTeam,
    sold: sold.length,
    unsold: a.results.length - sold.length,
    spend_cr: round2(teams.reduce((s, t) => s + t.spend_cr, 0)),
    teams,
    top: sold
      .slice()
      .sort((x, y) => (y.price ?? 0) - (x.price ?? 0))
      .slice(0, 10)
      .map((r) => ({ name: r.name, team: r.team!, price: r.price! })),
  }
}
