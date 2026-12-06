// W-63: the report card numbers (moved from report.tsx so that node can test them) and the "Copy my result" text.
// Every number comes from the engine state. Code only, no model call.
import type { Auction } from './engine.ts'
import { cr, gapName } from './reasons.ts'

export interface TeamReport {
  code: string
  name: string
  isUser: boolean
  // A role is filled when the team bought `want` players for it, or as many as its open slots allowed. Roles
  // overlap by design (a pace bowler fills 'bowler' and 'pace bowler'), so roles are counted, not places.
  gaps: { role: string; priority: string; want: number; got: number; filled: boolean }[]
  roles: number
  filled: number
  slots: number // open slots at the start
  spend: number
  value: number // sum of P50 of the players bought
  steals: number // bought below P10
  overpays: number // bought above P90
  squad: number
  overseas: number
  purseLeft: number
}

export function teamReports(a: Auction): TeamReport[] {
  const byId = new Map(a.lots.map((l) => [l.player.id, l.player]))
  return a.order.map((code) => {
    const t = a.teams[code]
    const slots = a.rules.squad_max - (t.squad - t.bought.length)
    const gaps = t.start
      .filter((g) => g.count > 0)
      .map((g) => {
        const end = t.needs.find((n) => n.role === g.role)?.count ?? 0
        const got = Math.max(0, g.count - end)
        return { role: g.role, priority: g.priority, want: g.count, got, filled: got >= Math.min(g.count, slots) }
      })
    let value = 0, steals = 0, overpays = 0
    for (const b of t.bought) {
      const p = byId.get(b.player_id)
      if (!p) continue
      value += p.p50
      if (b.price < p.p10 - 1e-9) steals++
      if (b.price > p.p90 + 1e-9) overpays++
    }
    return {
      code,
      name: t.name,
      isUser: t.isUser,
      gaps,
      roles: gaps.length,
      filled: gaps.filter((g) => g.filled).length,
      slots,
      spend: t.bought.reduce((s, b) => s + b.price, 0),
      value,
      steals,
      overpays,
      squad: t.squad,
      overseas: t.overseas,
      purseLeft: t.purse,
    }
  })
}

export const filledShare = (r: TeamReport) => (r.roles ? r.filled / r.roles : 1)

/** Plain text of the user's result, to copy and paste (no link, no HTML). Null when the user has no team. */
export function resultText(a: Auction, season = 2027): string | null {
  const reports = teamReports(a)
  const me = reports.find((r) => r.isUser)
  if (!me) return null
  const ai = reports.filter((r) => !r.isUser)
  const avgFilled = Math.round((100 * ai.reduce((s, r) => s + filledShare(r), 0)) / (ai.length || 1))
  const diff = me.value - me.spend
  const byId = new Map(a.lots.map((l) => [l.player.id, l.player]))
  const buys = a.teams[me.code].bought
    .slice()
    .sort((x, y) => y.price - x.price)
    .map((b) => `${byId.get(b.player_id)?.name ?? `Player ${b.player_id}`} ${cr(b.price)}`)
  const open = me.gaps.filter((g) => !g.filled)
  return [
    `Crease mock auction ${season}: I played ${me.name} (${me.code}).`,
    `Gap roles filled: ${me.filled} of ${me.roles} (AI teams: ${avgFilled}% on average).`,
    `Spent ${cr(me.spend)} for players whose P50 prices add up to ${cr(me.value)}: ` +
      `${diff >= 0 ? `${cr(diff)} under` : `${cr(-diff)} over`} the model's middle prices.`,
    `Steals (below P10): ${me.steals}. Overpays (above P90): ${me.overpays}.`,
    `Squad ${me.squad} (${me.overseas} overseas). Purse left ${cr(me.purseLeft)}.`,
    buys.length ? `Bought (${buys.length}): ${buys.join(', ')}.` : 'Bought: nobody.',
    open.length
      ? `Still open: ${open.map((g) => `${gapName(g.role)} (${g.got} of ${g.want})`).join(', ')}.`
      : 'Every gap is filled.',
    `Seed ${a.seed}. A mock auction, not a real result.`,
  ].join('\n')
}
