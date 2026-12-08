// Plain-English text for the AI reasons that the engine builds (engine.ts AuctionReason, LotEvent).
// Code only: every number here comes from the engine state. No model call.
import type { AuctionReason, LiveLot, LotEvent, LotResult, Player } from './engine'

export const cr = (x: number | null | undefined) => (x === null || x === undefined ? '–' : `₹${x.toFixed(2)} cr`)
const n2 = (x: number) => x.toFixed(2)

// X-1: the official set codes (BA1 = capped batters, set 1 of them; UFA2 = uncapped fast bowlers, set 2; ...)
const SET_KINDS: Record<string, string> = {
  BA: 'batters', AL: 'all-rounders', WK: 'wicketkeepers', FA: 'fast bowlers', SP: 'spinners',
}
/** 'Set 2 · AL1 · Capped all-rounders' for an official set; the P50 set name for a pool with no official sets. */
export function setLabel(lot: { set: string; setNo?: number }): string {
  const m = /^(U?)(BA|AL|WK|FA|SP)\d+$/.exec(lot.set)
  if (lot.setNo == null || !m) return lot.set
  return `Set ${lot.setNo} · ${lot.set} · ${m[1] ? 'Uncapped' : 'Capped'} ${SET_KINDS[m[2]]}`
}
/** W-62: ' · salary ₹18.00 cr (capped)' when an overseas price is above the salary cap; else ''. */
export const salaryText = (price: number | null | undefined, salary: number | null | undefined) =>
  price != null && salary != null && salary < price - 1e-9 ? ` · salary ${cr(salary)} (capped)` : ''

const GAP: Record<string, string> = {
  keeper: 'wicketkeeper',
  batter: 'batter',
  allrounder: 'all-rounder',
  bowler: 'bowler',
  pace: 'pace bowler',
  spin: 'spinner',
}
export const gapName = (g: string | null) => (g ? (GAP[g] ?? g) : 'depth')
const article = (w: string) => (/^[aeiou]/i.test(w) ? 'an' : 'a')

const PASS: Record<NonNullable<AuctionReason['pass']>, string> = {
  market: 'no market for him',
  squad_full: 'squad is full',
  overseas_full: 'all overseas slots are full',
  reserve: 'must keep purse for the minimum squad',
  no_need: 'no gap for this role and the squad is set',
  below_base: 'values him below the base price',
  accelerated_no_need: 'accelerated round: no open gap for this role',
}
export const passText = (r: AuctionReason) => (r.pass ? PASS[r.pass] : 'no interest')

const CAP: Record<NonNullable<AuctionReason['cap']['by']>, string> = {
  p90: 'top of his price band',
  target: 'plan max bid',
  budget: 'budget cap for one player',
  purse: 'purse left',
  no_rival: 'no rival needs this role',
}

/** The need in a few words: "needs a bowler (high), wrist spin". */
export function needText(r: AuctionReason): string {
  const parts = [
    r.fit.gap ? `needs ${article(gapName(r.fit.gap))} ${gapName(r.fit.gap)} (${r.fit.priority})` : 'depth buy',
    r.fit.sub ? r.fit.sub : null,
    r.fit.first ? 'first choice' : r.fit.tier ? `shortlist tier ${r.fit.tier}` : null,
  ]
  return parts.filter(Boolean).join(' · ')
}

/** Slots and purse: "7 slots, 3 overseas, ₹5.21 cr per slot". */
export function slotText(r: AuctionReason): string {
  return `${r.slots.open} slots, ${r.slots.overseas_open} overseas, ${cr(r.slots.purse_per_slot_cr)} per slot`
}

export function rivalText(r: AuctionReason): string {
  if (!r.fit.gap) return ''
  if (!r.rivals.length) return 'no rival needs this role'
  const names = r.rivals.slice(0, 3).map((x) => x.team).join(', ')
  return `${r.rivals.length} rival${r.rivals.length > 1 ? 's' : ''} need${r.rivals.length > 1 ? '' : 's'} it (${names}${r.rivals.length > 3 ? ', …' : ''})`
}

/** One feed line for an event. The limit is shown only after a team drops out. */
export function eventText(e: LotEvent, live: LiveLot): { head: string; why: string } {
  const r = live.reasons[e.team]
  if (e.kind === 'stop') {
    const cap = r?.cap.by ? ` (${CAP[r.cap.by]})` : ''
    return { head: `${e.team} drops out`, why: r ? `its limit was ${cr(r.limit_cr)}${cap}` : '' }
  }
  if (e.kind === 'push') return { head: `${e.team} ${n2(e.price)}`, why: 'pushes the price: it would pay this much, not much more' }
  if (e.kind === 'stretch') return { head: `${e.team} ${n2(e.price)}`, why: 'stretches its limit once in a bidding war' }
  if (!r) return { head: `${e.team} ${n2(e.price)}`, why: 'your bid' }
  return { head: `${e.team} ${n2(e.price)}`, why: [needText(r), slotText(r), rivalText(r)].filter(Boolean).join(' · ') }
}

/** Why the buyer bought him (AI teams), with the factors that moved the limit most. */
export function buyText(res: LotResult, p: Player): string[] {
  const out: string[] = []
  if (res.why) {
    const r = res.why
    out.push(`${res.team}: ${needText(r)}; ${slotText(r)}.`)
    if (rivalText(r)) out.push(`${rivalText(r).replace(/^./, (c) => c.toUpperCase())}.`)
    const big = r.factors
      .filter((f) => f.label !== "team's own view")
      .sort((x, y) => Math.abs(Math.log(y.factor)) - Math.abs(Math.log(x.factor)))
      .slice(0, 3)
      .map((f) => `${f.label} (×${f.factor})`)
    if (big.length) out.push(`What moved its limit: ${big.join(', ')}.`)
    out.push(`Its limit was ${cr(r.limit_cr)}${r.cap.by ? ` (${CAP[r.cap.by]})` : ''}.`)
  }
  if (res.price !== null) out.push(priceVsBand(res.price, p))
  if (res.underbidder)
    out.push(`${res.team} paid one step over ${res.underbidder.team}, the last team out, at ${cr(res.underbidder.price)}.`)
  else if (res.sold) out.push('No other team bid: he went at the opening price.')
  return out
}

export function priceVsBand(price: number, p: Player): string {
  const where = price < p.p10 ? 'below his band (a steal)' : price > p.p90 ? 'above his band (an overpay)' : 'inside his band'
  const last = p.last_price_cr ? `; last IPL price ${cr(p.last_price_cr)}` : ''
  return `${cr(price)} is ${where}: P10 ${n2(p.p10)}, P50 ${n2(p.p50)}, P90 ${n2(p.p90)}${last}.`
}

/** Why nobody bid. */
export function unsoldText(live: LiveLot): string {
  const p = live.lot.player
  if (!live.market.open) {
    const drivers = (p.sell_drivers ?? []).filter((d) => d.effect === 'down').map((d) => d.label)
    return `No AI team bid: market interest ${Math.round(live.market.p_sell * 100)}%${drivers.length ? ` (${drivers.join(', ')})` : ''}.`
  }
  const counts: Record<string, number> = {}
  for (const r of Object.values(live.reasons)) if (r.kind === 'pass') counts[passText(r)] = (counts[passText(r)] ?? 0) + 1
  const top = Object.entries(counts).sort((x, y) => y[1] - x[1])
  return top.length ? `No team bid the base price. ${top.map(([k, v]) => `${v} team${v > 1 ? 's' : ''}: ${k}`).join('; ')}.` : 'No team bid the base price.'
}

/** Market interest label for the player card. */
export function marketText(p: Player): { pct: number; tone: 'hot' | 'warm' | 'cold' } {
  const pct = Math.round((p.p_sell ?? 1) * 100)
  return { pct, tone: pct >= 60 ? 'hot' : pct >= 30 ? 'warm' : 'cold' }
}
