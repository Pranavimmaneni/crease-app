// Mock IPL 2027 auction engine (PRD v2 4.5 step 5). Runs in the browser: no model call for a bid.
//
// Market gate: a player opens only if the market wants him. Each lot draws u (seeded); if u > p_sell (sell model,
// api/app/auction/sell.py), no AI team bids. The user may still bid; then the AI teams stay out.
// AI willingness for a player = min(P50 x need x modifiers x noise, P90 cap or target max, budget cap,
// purse - reserve). Budget cap = a share of the spendable purse that depends on the gap (high / medium / none).
// Realism rules: (1) needs update after each buy; (2) a team with spare purse may push a price up, but only to a
// price it would itself pay for the player; (3) two-team bidding wars can stretch a limit once (at most 10%);
// (4) late in the auction, teams with purse to spare spend more and teams short of players save.
// Strategy (Day 2): each AI team has a shortlist for its gaps (tier 1 = the best fits, as many as the gap count),
// sub-needs (no wrist spinner, few left-hand batters), and reads its rivals at each lot: the other teams (the user's
// too) that need this role and can pay P50. Few good players left for a gap (scarcity) raises the limit.
// X-4 (team demand): each team scores players with its own view (gap priority, sub-needs, what it can pay for each
// open slot, its age horizon, and a seeded "own view"). Teams build their shortlists one by one, the team with the
// most purse to spend first; a player that earlier teams already have in tier 1 is worth less to the next team
// (it expects to be outbid), and no player is the first choice of more than MAX_FIRST teams.
// Every AI decision has a reason (AuctionReason): the gap, slots, purse per slot, rivals and the factors used.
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
  bowl_kind?: string | null
  bat_hand?: string | null
  set_no?: number | null // official IPL set (W-19 upload); lotOrder uses it before the P50 sets
  set_code?: string | null
  list_sr_no?: number | null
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
  sub?: { wrist_spin: number; left_bat: number } // retained wrist spinners and left-hand batters
}

export interface Rules {
  squad_min: number
  squad_max: number
  overseas_max: number
  increments: { from_cr: number; step_cr: number }[]
  overseas_salary_cap_cr?: number | null // W-62: an overseas player's salary is at most this; the purse pays the full bid
}

export interface Buy {
  player_id: number
  name: string
  role: Role
  bowl: 'pace' | 'spin' | null
  overseas: boolean
  price: number // the hammer price: the purse pays all of it
  salary: number // what the player gets: the price, or the overseas salary cap when the price is above it (W-62)
  lot: number
  auto?: boolean
}

export interface ShortlistEntry {
  tier: number
  gap: string
  score: number // the team's own score for this player (cr), after the rival discount
  rivals: number // teams that chose before this one and have him in tier 1
  first?: boolean // the team's first choice
}

export interface TeamState {
  code: string
  name: string
  purse: number
  squad: number
  overseas: number
  counts: Record<string, number>
  needs: Gap[]
  start: Gap[] // the gaps when the auction opened (for the report card)
  plan: Plan | null
  targets: Map<number, { tier: number; max: number }>
  shortlist: Map<number, ShortlistEntry> // built from the gaps when there is no reviewed plan
  first: number | null // X-4: the player id of the team's first choice (from the shortlist)
  sub: { wrist_spin: number; left_bat: number }
  bought: Buy[]
  isUser: boolean
}

/** Why an AI team acts as it does on a lot. Built by code from engine state; the UI renders it. */
export interface AuctionReason {
  team: string
  kind: 'interest' | 'pass'
  limit_cr: number
  fit: { gap: string | null; priority: 'high' | 'medium' | 'depth'; sub: string | null; tier: number | null; first?: boolean }
  slots: { open: number; must: number; overseas_open: number; purse_cr: number; purse_per_slot_cr: number }
  rivals: { team: string; purse_per_slot_cr: number }[]
  alternatives: number | null // good players still to come for this gap (p_sell >= 0.5)
  factors: { label: string; factor: number }[] // the multipliers on P50, in order
  cap: { by: 'p90' | 'target' | 'budget' | 'purse' | 'no_rival' | null; value_cr: number }
  pass?: 'market' | 'squad_full' | 'overseas_full' | 'reserve' | 'no_need' | 'below_base' | 'accelerated_no_need'
}

export interface LotEvent {
  team: string
  kind: 'bid' | 'push' | 'stretch' | 'stop'
  price: number
}

export interface Lot {
  no: number
  set: string // the official set code (BA1, AL1, ...), or a P50 set name for a pool with no official sets
  setNo?: number // X-1: the official set number (1, 2, ...)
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
  salary: number | null // W-62: the price, or the overseas salary cap
  bids: number
  live: boolean
  round: 'main' | 'accelerated'
  why?: AuctionReason // the buyer's reason (AI teams only)
  underbidder?: { team: string; price: number } | null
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
  good: Record<string, number>[] // good players left from lot i on (main round), by gap role; p_sell >= 0.5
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
  reasons: Record<string, AuctionReason> // AI teams, set when the lot starts
  events: LotEvent[]
  stopped: Record<string, boolean>
  rng: () => number
}

const MIN_PRICE = 0.3
// Calibration (1 Dec): 200 AI-only runs on the real pool; gates in web/tests/engine.test.ts.
// The 29 Nov values (MARKET 1.3, noise sd 0.4, a 'rich' purse-per-slot factor up to 2.2) gave 8x price spreads
// and bought lapsed veterans in every run; the sell-model gate and the budget cap replace them.
// All the numbers that W-48 calibrates, in one object, so web/tests/engine.test.ts and the calibration script can
// read them.
// W-48 (6 Dec): tuned on the 2027 official list, 200 AI-only runs, no team plans (as live). The data has the 2025 and
// 2026 sales but not their full lists, unsold players or purses, so those auctions cannot be replayed. Ranges (plan
// v3) and result, old -> new: top-10 sales / P50 2.3-3.0: 1.75 -> 2.27 (near); new-to-IPL spend 20-35%: 5.8% -> 11%;
// purse spent 85-95%: 50% -> 63%; above P90 8-13%: 2.8% -> 8.5%; median / P50 0.9-1.25: 1.18 -> 1.25. All gates
// pass (one buy of half the purse: 3.8% of team-auctions). Purse spent and new-to-IPL spend cannot both reach their
// ranges with the other three: the open lots hold about 112 cr of P50 a run (new-to-IPL players 14 cr of it) for a
// purse of 298 cr. Changed: NOISE_SD, NEED_MEDIUM, CAP_SHARE.high, P90_CAP, PRESSURE_REF, PRESSURE_MAX, STAR_FROM,
// STAR_SPAN, NEW_TALENT, NEW_P90_CAP, DEPTH_AT_BASE.
export const TUNE = {
  NOISE_SD: 0.2, // spread of team-to-team valuations (log scale)
  NEED_FLOOR: 0.4, // weight for a player who fills no gap (depth still has a value)
  NEED_HIGH: 0.92, // value premium for a player who fills a high-priority gap
  NEED_MEDIUM: 0.72,
  CAP_SHARE: { high: 0.49, medium: 0.3, none: 0.15 }, // largest share of spendable purse for one player
  P90_CAP: 1.7, // a limit is at most P90_CAP x P90 (target max bid when the team plan has one)
  // Purse pressure: in a mini auction a team with a lot of purse for each open slot pays more for a player it
  // needs. Pressure = purse per open slot / PRESSURE_REF, in
  // [PRESSURE_MIN, PRESSURE_MAX]; only for a player who fills a gap. The caps above still apply.
  PRESSURE_REF: 0.6,
  PRESSURE_MIN: 0.85,
  PRESSURE_MAX: 5,
  STAR_FROM: 2.5, // pressure starts at P50 STAR_FROM cr ...
  STAR_SPAN: 2, // ... and is full at P50 STAR_FROM + STAR_SPAN cr
  ENFORCE_P: 0.5, // chance a team with spare purse pushes a good player's price up
  RIVAL_STEP: 0.06, // +6% for each rival that needs the role, up to 3
  NO_RIVAL: 0.9, // nobody else needs him: no need to pay up
  SCARCE: 1.15, // fewer good players left for this gap than twice its count
  // W-48 additions: new-to-IPL talent with match data that fills a gap (x3); its P90 cap (x1.6); depth at base price
  NEW_TALENT: 3,
  NEW_P90_CAP: 1.6,
  DEPTH_AT_BASE: 0.35, // chance a team with spare slots buys an open-market depth player at the base price
  // X-4 team demand: own-view spread (log), how many times its purse per open slot a team will plan for one player,
  // the value discount for each richer team that already has the player in tier 1, the most teams with one first choice,
  // and the discount for each team that already has him as its first choice
  OWN_VIEW_SD: 0.4,
  AFFORD_SLOTS: 2,
  RIVAL_SHARE: 1,
  MAX_FIRST: 2,
  FIRST_SHARE: 1, // value discount for each AI team that already has the player as its first choice
}
const TIER_PREMIUM: Record<number, number> = { 1: 1.15, 2: 1.05 } // shortlist tier
const SUB_PREMIUM = 1.1 // fills a sub-need (wrist spin, left-hand batter)
const GOOD_P_SELL = 0.5
const LEFT_BAT_FEW = 3 // 3 or fewer left-hand batters: a left-hander is a sub-need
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

/** 'official' when the pool has the official IPL sets (set_no), else 'p50' (sets made from P50, role and capped). */
export function setOrderSource(players: Player[]): 'official' | 'p50' {
  return players.some((p) => p.set_no != null) ? 'official' : 'p50'
}

/** Lot order as at the IPL. With the official list (W-33): the official sets in set_no order, shuffled inside a set
 * (seeded); a player with no set_no comes after them, in the P50 sets. Without set_no (derived pool): a marquee set
 * first (top P50), then sets by capped status and role, shuffled inside a set. The order depends only on the pool
 * and the seed, so the freeze hash (pool + seeds + engine commit) fixes it. */
export function lotOrder(players: Player[], seed: number, marquee = 12, setSize = 10): Lot[] {
  const rng = rngFrom(mix(seed, 7))
  if (setOrderSource(players) === 'official') {
    const official = new Map<number, Player[]>()
    for (const p of players) if (p.set_no != null) official.set(p.set_no, [...(official.get(p.set_no) ?? []), p])
    const lots: Lot[] = []
    for (const no of [...official.keys()].sort((a, b) => a - b)) {
      const inSet = official.get(no)!.sort((a, b) => (a.list_sr_no ?? 0) - (b.list_sr_no ?? 0) || a.id - b.id)
      const name = inSet[0].set_code ?? `Set ${no}`
      for (const p of shuffle(inSet, rng)) lots.push({ no: lots.length + 1, set: name, setNo: no, player: p })
    }
    const rest = players.filter((p) => p.set_no == null)
    for (const l of rest.length ? p50Lots(rest, rng, 0, setSize) : []) lots.push({ ...l, no: lots.length + 1 })
    return lots
  }
  return p50Lots(players, rng, marquee, setSize)
}

function p50Lots(players: Player[], rng: () => number, marquee: number, setSize: number): Lot[] {
  const byValue = players.slice().sort((a, b) => b.p50 - a.p50 || a.name.localeCompare(b.name))
  const sets: { name: string; players: Player[] }[] = marquee ? [{ name: 'Marquee', players: byValue.slice(0, marquee) }] : []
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

function fitsGap(p: Player, role: string): boolean {
  return p.role === role || ((role === 'pace' || role === 'spin') && p.bowl === role && (p.role === 'bowler' || p.role === 'allrounder'))
}

const WRIST = new Set(['leg-spin', 'left-arm wrist-spin'])

/** The sub-need this player fills for the team, if any. */
export function subNeed(t: TeamState, p: Player): string | null {
  if (t.sub.wrist_spin === 0 && WRIST.has(p.bowl_kind ?? '') && (p.role === 'bowler' || p.role === 'allrounder'))
    return 'wrist spin'
  if (t.sub.left_bat <= LEFT_BAT_FEW && p.bat_hand === 'L' && p.role !== 'bowler') return 'left-hand bat'
  return null
}

/** The gap this player fills for the team (the highest priority), or null. */
export function gapFor(t: TeamState, p: Player): Gap | null {
  let best: Gap | null = null
  for (const g of t.needs)
    if (g.count > 0 && fitsGap(p, g.role) && (!best || (g.priority === 'high' && best.priority !== 'high'))) best = g
  return best
}

/** X-4: the team's own score for a player who fits gap g (cr): P50 x sell chance x gap priority x sub-need x
 *  what the team can pay x age horizon x its own view (a seeded draw for this team and player). */
export function teamScore(t: TeamState, p: Player, g: Gap, rules: Rules, own: number): number {
  const m = t.plan?.modifiers ?? DEFAULT_MODS
  const perSlot = spendable(t, rules) / Math.max(1, rules.squad_max - t.squad)
  const afford = Math.min(1, Math.sqrt((perSlot * TUNE.AFFORD_SLOTS) / Math.max(p.p50, MIN_PRICE)))
  const age = p.age !== null && p.age > 30 + m.age_horizon_yrs ? 0.85 : 1
  return p.p50 * (p.p_sell ?? 1) * (g.priority === 'high' ? 1 : 0.8) * (subNeed(t, p) ? SUB_PREMIUM : 1) * afford * age * own
}

/** Shortlist per gap for one team: tier 1 = as many as the gap count, tier 2 = the next 2 x. claims: for each
 *  player, the teams that chose before this one and have him in tier 1 (each one lowers his score). */
export function buildShortlist(
  t: TeamState,
  players: Player[],
  overseasSlots: number,
  rules: Rules = { squad_min: 18, squad_max: 25, overseas_max: 8, increments: [] },
  own: (p: Player) => number = () => 1,
  claims: Map<number, number> = new Map(),
): Map<number, ShortlistEntry> {
  const out = new Map<number, ShortlistEntry>()
  for (const g of t.needs) {
    if (g.count <= 0) continue
    const fits = players
      .filter((p) => fitsGap(p, g.role) && (!p.overseas || overseasSlots > 0) && !out.has(p.id))
      .map((p) => {
        const n = claims.get(p.id) ?? 0
        return { p, n, score: teamScore(t, p, g, rules, own(p)) / (1 + TUNE.RIVAL_SHARE * n) }
      })
      .sort((x, y) => y.score - x.score || x.p.name.localeCompare(y.p.name))
      .slice(0, 3 * g.count)
    fits.forEach((f, i) => out.set(f.p.id, { tier: i < g.count ? 1 : 2, gap: g.role, score: round2(f.score), rivals: f.n }))
  }
  return out
}

/** X-4: shortlists for every team with no plan targets, one team at a time (most spendable purse first; the user's
 *  team last, and it does not count as a rival). Sets each team's first choice: its best tier-1 player that fewer
 *  than MAX_FIRST AI teams already have as first choice (tier 2 when every tier-1 player is taken). */
export function buildShortlists(
  teams: Record<string, TeamState>,
  order: string[],
  players: Player[],
  overseasSlots: Record<string, number>,
  rules: Rules,
  seed: number,
): void {
  const claims = new Map<number, number>()
  const firsts = new Map<number, number>()
  const codes = order
    .filter((c) => !teams[c].targets.size)
    .sort((x, y) => Number(teams[x].isUser) - Number(teams[y].isUser) ||
      spendable(teams[y], rules) - spendable(teams[x], rules) || x.localeCompare(y))
  for (const code of codes) {
    const t = teams[code]
    const k = order.indexOf(code)
    // the user's shortlist is advice: no random own view
    const own = (p: Player) => (t.isUser ? 1 : Math.exp(TUNE.OWN_VIEW_SD * normal(rngFrom(mix(seed, p.id, 31 + k)))))
    const list = buildShortlist(t, players, overseasSlots[code], rules, own, t.isUser ? new Map() : claims)
    // The first choice: tier 1 before tier 2; a player who is already another team's first choice counts for less
    // (FIRST_SHARE for each such team), and one held by MAX_FIRST teams is not open.
    const eff = (id: number, e: ShortlistEntry) => (t.isUser ? e.score : e.score / (1 + TUNE.FIRST_SHARE * (firsts.get(id) ?? 0)))
    const ranked = [...list.entries()]
      .filter(([id]) => t.isUser || (firsts.get(id) ?? 0) < TUNE.MAX_FIRST)
      .sort((x, y) => x[1].tier - y[1].tier || eff(y[0], y[1]) - eff(x[0], x[1]))
    const pick = ranked[0]
    if (pick) {
      pick[1].first = true
      t.first = pick[0]
      if (!t.isUser) firsts.set(pick[0], (firsts.get(pick[0]) ?? 0) + 1)
    }
    if (!t.isUser) for (const [id, e] of list) if (e.tier === 1) claims.set(id, (claims.get(id) ?? 0) + 1)
    t.shortlist = list
  }
}

const GAP_ROLES = ['keeper', 'batter', 'allrounder', 'bowler', 'pace', 'spin']

function goodSuffix(lots: Lot[]): Record<string, number>[] {
  const out: Record<string, number>[] = new Array(lots.length + 1)
  out[lots.length] = Object.fromEntries(GAP_ROLES.map((r) => [r, 0]))
  for (let i = lots.length - 1; i >= 0; i--) {
    const p = lots[i].player
    out[i] = { ...out[i + 1] }
    if ((p.p_sell ?? 1) >= GOOD_P_SELL) for (const r of GAP_ROLES) if (fitsGap(p, r)) out[i][r] += 1
  }
  return out
}

/** Good players (p_sell >= 0.5) still to come after this lot that fit the role. */
function alternativesLeft(a: Auction, role: string): number {
  if (a.round === 'main') return a.good[a.next + 1]?.[role] ?? 0
  return a.accelerated.slice(1).filter((l) => fitsGap(l.player, role) && (l.player.p_sell ?? 1) >= GOOD_P_SELL).length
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
      start: (plan?.gaps ?? gapsFromCounts(t.counts, t.overseas_slots)).map((g) => ({ ...g })),
      plan,
      targets: new Map((plan?.targets ?? []).map((x) => [x.player_id, { tier: x.tier, max: x.max_bid_cr }])),
      shortlist: new Map(),
      first: null,
      sub: { ...(t.sub ?? { wrist_spin: 1, left_bat: LEFT_BAT_FEW + 1 }) },
      bought: [],
      isUser: t.team === opts.userTeam,
    }
  }
  buildShortlists(teams, init.teams.map((t) => t.team), init.players,
    Object.fromEntries(init.teams.map((t) => [t.team, t.overseas_slots])), init.rules, opts.seed)
  const lots = lotOrder(init.players, opts.seed)
  return {
    seed: opts.seed,
    rules: init.rules,
    teams,
    order: init.teams.map((t) => t.team),
    lots,
    next: 0,
    results: [],
    userTeam: opts.userTeam ?? null,
    round: 'main',
    accelerated: [],
    good: goodSuffix(lots),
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
  let w = TUNE.NEED_FLOOR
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
  const share = need >= 1 ? TUNE.CAP_SHARE.high : need >= 0.6 ? TUNE.CAP_SHARE.medium : TUNE.CAP_SHARE.none
  return round2(spendable(t, rules) * share)
}

function lotsLeft(a: Auction): number {
  return a.round === 'main' ? a.lots.length - a.next : a.accelerated.length
}

// ---------------------------------------------------------------- willingness

/** Teams other than t that need this player's role and could pay his P50 (the user's team counts too). */
export function rivalsFor(a: Auction, t: TeamState, p: Player): { team: string; purse_per_slot_cr: number }[] {
  const out: { team: string; purse_per_slot_cr: number }[] = []
  for (const code of a.order) {
    const u = a.teams[code]
    if (u === t || needWeight(u, p) < 0.6 || !canAfford(u, p, p.p50, a.rules)) continue
    out.push({ team: code, purse_per_slot_cr: round2(spendable(u, a.rules) / Math.max(1, a.rules.squad_max - u.squad)) })
  }
  return out.sort((x, y) => y.purse_per_slot_cr - x.purse_per_slot_cr)
}

/** A team's limit for a player and the reason for it. */
export function decide(a: Auction, t: TeamState, p: Player, rng: () => number): AuctionReason {
  const rules = a.rules
  const m = t.plan?.modifiers ?? DEFAULT_MODS
  const need = needWeight(t, p)
  const open = rules.squad_max - t.squad
  const short = Math.max(0, rules.squad_min - t.squad)
  const gap = gapFor(t, p)
  const sub = subNeed(t, p)
  const target = t.targets.get(p.id)
  const listed = t.shortlist.get(p.id)
  const tier = target?.tier ?? listed?.tier ?? null
  const first = !target && !!listed?.first
  const left = Math.max(1, lotsLeft(a))
  const perSlot = spendable(t, rules) / Math.max(1, Math.min(open, left))
  const r: AuctionReason = {
    team: t.code,
    kind: 'pass',
    limit_cr: 0,
    fit: { gap: gap?.role ?? null, priority: need >= 1 ? 'high' : need >= 0.6 ? 'medium' : 'depth', sub, tier, first },
    slots: {
      open,
      must: short,
      overseas_open: Math.max(0, Math.min(rules.overseas_max - t.overseas, open)),
      purse_cr: t.purse,
      purse_per_slot_cr: round2(perSlot),
    },
    rivals: [],
    alternatives: gap ? alternativesLeft(a, gap.role) : null,
    factors: [],
    cap: { by: null, value_cr: 0 },
  }
  // The noise draw happens first and always, so the random stream does not depend on the branches below.
  const noise = Math.exp(TUNE.NOISE_SD * normal(rng))
  if (t.squad >= rules.squad_max) return { ...r, pass: 'squad_full' }
  if (p.overseas && t.overseas >= rules.overseas_max) return { ...r, pass: 'overseas_full' }
  if (!canAfford(t, p, p.base_cr, rules)) return { ...r, pass: 'reserve' }
  // A full-enough squad with no gap for this role rarely buys depth.
  if (need <= TUNE.NEED_FLOOR && t.squad >= rules.squad_min && open <= 2 && !target && !sub) return { ...r, pass: 'no_need' }
  r.rivals = rivalsFor(a, t, p)
  const f = (label: string, factor: number) => {
    if (Math.abs(factor - 1) > 1e-9) r.factors.push({ label, factor: round2(factor) })
    return factor
  }
  let w = p.p50
  w *= f(need >= 1 ? 'fills a high-priority gap' : need >= 0.6 ? 'fills a gap' : 'depth only', need >= 1 ? TUNE.NEED_HIGH : need >= 0.6 ? TUNE.NEED_MEDIUM : TUNE.NEED_FLOOR)
  w *= f('team aggression', m.aggression)
  if (!p.overseas && p.capped) w *= f('Indian capped premium', m.indian_capped_premium)
  if (!p.capped) w *= f('uncapped premium', m.uncapped_smat_premium)
  if (p.age !== null && p.age > 30 + m.age_horizon_yrs) w *= f(`age ${Math.floor(p.age)}`, 0.85)
  if (sub) w *= f(`sub-need: ${sub}`, SUB_PREMIUM)
  // W-48: a player new to the IPL, with match data in Crease, who fills a gap (real mini auctions pay for new talent)
  const newTalent = !p.ipl_last_season && p.player_id != null && need >= 0.6
  if (newTalent) w *= f('new to the IPL, with match data', TUNE.NEW_TALENT)
  if (tier) w *= f(`shortlist tier ${tier}`, target ? (tier === 1 ? 1.25 : tier === 2 ? 1.1 : 1) : (TIER_PREMIUM[tier] ?? 1))
  if (need >= 0.6) {
    w *= f(r.rivals.length ? `${r.rivals.length} rival${r.rivals.length > 1 ? 's' : ''} need${r.rivals.length > 1 ? '' : 's'} this role` : 'no rival needs this role',
      r.rivals.length ? 1 + TUNE.RIVAL_STEP * Math.min(3, r.rivals.length) : TUNE.NO_RIVAL)
    if (need >= 1 && gap && r.alternatives !== null && r.alternatives < 2 * gap.count)
      w *= f(`scarce: ${r.alternatives} good ${gap.role} option${r.alternatives === 1 ? '' : 's'} left`, TUNE.SCARCE)
    // Teams put spare purse into the best players, not into every player: the pressure grows with P50.
    const star = Math.min(1, Math.max(0, (p.p50 - TUNE.STAR_FROM) / TUNE.STAR_SPAN))
    const raw = Math.min(TUNE.PRESSURE_MAX, Math.max(TUNE.PRESSURE_MIN, perSlot / TUNE.PRESSURE_REF))
    // Full pressure only for a high-priority gap; half for a medium gap.
    w *= f(`purse ${round2(perSlot)} cr per open slot`, 1 + (raw - 1) * (raw > 1 ? star * (need >= 1 ? 1 : 0.5) : 1))
  }
  // Late auction: spend or save (rule 4).
  if (left < 60 && perSlot > p.p50 * 1.5) w *= f('late: purse to spare', 1 + 0.3 * (1 - left / 60))
  if (short > 0 && t.purse / short < 1.0) w *= f('short of players and money', 0.6)
  w *= f("team's own view", noise)
  const caps: [AuctionReason['cap']['by'], number][] = [
    [target ? 'target' : 'p90', target ? target.max : p.p90 * m.aggression * TUNE.P90_CAP * (newTalent ? TUNE.NEW_P90_CAP : 1)],
    ['budget', budgetCap(t, p, rules)],
    ['purse', spendable(t, rules)],
  ]
  if (need >= 0.6 && !r.rivals.length && !(tier === 1)) caps.push(['no_rival', p.p50 * TUNE.NEED_HIGH])
  for (const [by, value] of caps)
    if (w > value) {
      w = value
      r.cap = { by, value_cr: round2(value) }
    }
  // A team short of the minimum squad must buy: it bids at least the base price.
  if (a.round === 'accelerated' && short > 0) w = Math.max(w, p.base_cr)
  // W-48: a team with more open slots than open gaps sometimes buys depth at the base price (its own seeded draw,
  // so the other draws do not move). The market gate in startLot still applies.
  if (w < p.base_cr && TUNE.DEPTH_AT_BASE > 0 && open > t.needs.reduce((s, g) => s + g.count, 0) &&
      rngFrom(mix(a.seed, p.id, 17 + a.order.indexOf(t.code)))() < TUNE.DEPTH_AT_BASE) {
    w = p.base_cr
    r.factors.push({ label: 'depth at the base price', factor: 1 })
  }
  if (w < p.base_cr) return { ...r, pass: 'below_base', limit_cr: 0 }
  return { ...r, kind: 'interest', limit_cr: round2(w) }
}

/** A team's limit for a player (see decide). */
export function willingness(a: Auction, t: TeamState, p: Player, rng: () => number): number {
  return decide(a, t, p, rng).limit_cr
}

// ---------------------------------------------------------------- one lot

export function startLot(a: Auction): LiveLot | null {
  const lot = a.round === 'main' ? a.lots[a.next] : a.accelerated[0]
  if (!lot) return null
  const rng = rngFrom(mix(a.seed, lot.no, a.round === 'main' ? 1 : 2))
  const p = lot.player
  // Market gate: a separate seeded stream, so the gate does not shift the other draws (main round).
  // X-2 accelerated round: no draw. An unsold player comes back once; a team bids only when it still needs his role
  // and has purse room (it can pay the base price and keep the reserve for the minimum squad). A team that must still
  // reach the minimum squad bids too. All other teams pass.
  const draw = rngFrom(mix(a.seed, lot.no, 11))()
  const pSell = p.p_sell ?? 1
  const accel = a.round === 'accelerated'
  const market = { p_sell: pSell, draw: round2(draw), open: accel || draw <= pSell }
  const limits: Record<string, number> = {}
  const enforcer: Record<string, number> = {}
  const reasons: Record<string, AuctionReason> = {}
  for (const code of a.order) {
    const t = a.teams[code]
    if (t.isUser) continue
    reasons[code] = decide(a, t, p, rng)
    limits[code] = reasons[code].limit_cr
    if (accel) {
      const short = t.squad < a.rules.squad_min
      const gap = gapFor(t, p)
      if (!short && !gap) {
        limits[code] = 0
        reasons[code] = { ...reasons[code], kind: 'pass', limit_cr: 0, pass: 'accelerated_no_need' }
      } else if (gap && limits[code] < p.base_cr && canAfford(t, p, p.base_cr, a.rules)) {
        limits[code] = p.base_cr // still needs the role: at least the base price
        reasons[code] = { ...reasons[code], kind: 'interest', limit_cr: p.base_cr, pass: undefined,
          factors: [...reasons[code].factors, { label: `accelerated round: open ${gap.role} gap`, factor: 1 }] }
      }
      continue
    }
    if (!market.open) {
      // No market for him, except a team that must still reach the minimum squad in the accelerated round.
      const short = a.round === 'accelerated' && t.squad < a.rules.squad_min
      if (!short) {
        limits[code] = 0
        reasons[code] = { ...reasons[code], kind: 'pass', limit_cr: 0, pass: 'market' }
      }
      continue
    }
    // Price-enforcing bids (rule 2): a team with purse to spare pushes a good player's price up. Only a team
    // with a gap for his role does it, and only to a price it would itself pay, so a win is still a fair buy.
    const m = t.plan?.modifiers ?? DEFAULT_MODS
    const push = round2(Math.min(p.p10 * (0.8 + 0.4 * rng()), p.p50 * 0.6))
    const need = needWeight(t, p)
    if (need >= 0.6 && limits[code] < p.p10 && t.purse > 8 && rng() < TUNE.ENFORCE_P * m.aggression && push <= p.p50 * need &&
        canAfford(t, p, push, a.rules))
      enforcer[code] = push
  }
  return { lot, price: null, holder: null, bids: 0, history: [], limits, enforcer, warUsed: {}, market, reasons,
    events: [], stopped: {}, rng }
}

function aiLimit(live: LiveLot, code: string): number {
  return Math.max(live.limits[code] ?? 0, live.enforcer[code] ?? 0)
}

/** The next AI bid, or null when no AI team will raise. Updates the lot. */
export function aiStep(a: Auction, live: LiveLot): { team: string; price: number } | null {
  const price = nextPrice(live, a.rules)
  const p = live.lot.player
  // A team that was in the bidding and cannot go on drops out (one 'stop' event each).
  for (const c of new Set(live.history.map((h) => h.team)))
    if (c !== live.holder && !a.teams[c].isUser && !live.stopped[c] && aiLimit(live, c) < price - 1e-9) {
      live.stopped[c] = true
      live.events.push({ team: c, kind: 'stop', price: live.history.filter((h) => h.team === c).slice(-1)[0].price })
    }
  const candidates = a.order.filter((c) => {
    const t = a.teams[c]
    return !t.isUser && c !== live.holder && aiLimit(live, c) >= price - 1e-9 && canAfford(t, p, price, a.rules)
  })
  if (!candidates.length) {
    // Bidding war (rule 3): the holder's last rival may stretch its limit once, if he is a tier-1 pick or scarce.
    if (live.holder && live.price !== null && live.price > p.p50) {
      const rival = live.history.slice().reverse().find((h) => h.team !== live.holder)?.team
      const why = rival ? live.reasons[rival] : undefined
      const keen = !!why && (why.fit.tier === 1 || why.factors.some((x) => x.label.startsWith('scarce')))
      if (rival && keen && !a.teams[rival].isUser && !live.warUsed[rival]) {
        live.warUsed[rival] = true
        const tol = a.teams[rival].plan?.modifiers.bid_war_tolerance ?? 0.5
        const stretched = round2(live.limits[rival] * (1 + 0.2 * tol))
        if (live.rng() < tol && stretched >= price && canAfford(a.teams[rival], p, price, a.rules)) {
          live.limits[rival] = Math.min(stretched, a.teams[rival].purse - reserveNeeded(a.teams[rival], a.rules))
          if (live.limits[rival] >= price) {
            live.events.push({ team: rival, kind: 'stretch', price })
            live.stopped[rival] = false
            return place(live, rival, price)
          }
        }
      }
    }
    return null
  }
  // The keenest team usually bids next; sometimes another one does.
  const sorted = candidates.sort((x, y) => aiLimit(live, y) - aiLimit(live, x) || x.localeCompare(y))
  const pick = live.rng() < 0.6 || sorted.length === 1 ? sorted[0] : sorted[1 + Math.floor(live.rng() * (sorted.length - 1))]
  live.events.push({ team: pick, kind: (live.limits[pick] ?? 0) >= price - 1e-9 ? 'bid' : 'push', price })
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
  live.events.push({ team: a.userTeam, kind: 'bid', price })
  return null
}

/** W-62: the salary of a buy. Overseas players above the cap get the cap; the team still pays the full price. */
export function salaryOf(price: number, overseas: boolean, rules: Rules): { salary: number; capped: boolean } {
  const cap = rules.overseas_salary_cap_cr
  return overseas && cap != null && price > cap + 1e-9 ? { salary: cap, capped: true } : { salary: price, capped: false }
}

function applyBuy(t: TeamState, p: Player, price: number, lotNo: number, rules: Rules, auto = false) {
  t.purse = round2(t.purse - price) // the full bid, also above the overseas salary cap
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
  if (WRIST.has(p.bowl_kind ?? '') && (p.role === 'bowler' || p.role === 'allrounder')) t.sub.wrist_spin += 1
  if (p.bat_hand === 'L' && p.role !== 'bowler') t.sub.left_bat += 1
  const salary = salaryOf(price, p.overseas, rules).salary
  t.bought.push({ player_id: p.id, name: p.name, role: p.role, bowl: p.bowl, overseas: p.overseas, price, salary, lot: lotNo, auto })
}

/** Close the lot: sold to the holder, or unsold (it may come back in the accelerated round). */
export function closeLot(a: Auction, live: LiveLot, isLive = false): LotResult {
  const p = live.lot.player
  const sold = live.holder !== null && live.price !== null
  const under = sold ? live.history.slice().reverse().find((h) => h.team !== live.holder) ?? null : null
  if (sold) applyBuy(a.teams[live.holder!], p, live.price!, live.lot.no, a.rules)
  const result: LotResult = {
    no: live.lot.no,
    set: live.lot.set,
    player_id: p.id,
    name: p.name,
    sold,
    team: sold ? live.holder : null,
    price: sold ? live.price : null,
    salary: sold ? salaryOf(live.price!, p.overseas, a.rules).salary : null,
    bids: live.bids,
    live: isLive,
    round: a.round === 'accelerated' ? 'accelerated' : 'main',
    why: sold ? live.reasons[live.holder!] : undefined,
    underbidder: under ? { team: under.team, price: under.price } : null,
  }
  // A repeat lot in the accelerated round replaces the first 'unsold' result.
  if (a.round === 'accelerated') {
    const i = a.results.findIndex((r) => r.player_id === p.id && !r.sold)
    if (i >= 0 && sold) {
      a.results.splice(i, 1) // the sale is the newest result, so 'Last lots' shows it
      a.results.push(result)
    }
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
      applyBuy(t, p, p.base_cr, 0, a.rules, true)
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
