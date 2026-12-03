// Report card for a finished auction: each team's gaps at the start against what it bought, what it paid against
// the price model's middle (P50), and its steals and overpays. Every number comes from the engine state. No grade
// and no model call: the user can check each figure against the buys.
import type { Auction } from './engine'
import { cr, gapName } from './reasons'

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

const share = (r: TeamReport) => (r.roles ? r.filled / r.roles : 1)

function UserLines({ me, ai }: { me: TeamReport; ai: TeamReport[] }) {
  const avg = (f: (r: TeamReport) => number) => ai.reduce((s, r) => s + f(r), 0) / (ai.length || 1)
  const open = me.gaps.filter((g) => !g.filled)
  const diff = me.value - me.spend
  const aiDiff = avg((r) => r.value - r.spend)
  return (
    <ul className="mt-2 space-y-1 text-[14px]">
      <li>
        You filled <b>{me.filled} of {me.roles}</b> gap role{me.roles === 1 ? '' : 's'}. The AI teams filled {Math.round(100 * avg(share))}% of
        theirs on average.
      </li>
      <li>
        You paid <b>{cr(me.spend)}</b> for players whose P50 prices add up to {cr(me.value)}:{' '}
        {diff >= 0 ? `${cr(diff)} under` : `${cr(-diff)} over`} the model's middle prices. AI average:{' '}
        {aiDiff >= 0 ? `${cr(aiDiff)} under` : `${cr(-aiDiff)} over`}.
      </li>
      <li>
        Steals (below P10): {me.steals}. Overpays (above P90): {me.overpays}.
      </li>
      <li>
        {open.length
          ? `Still open: ${open.map((g) => `${gapName(g.role)} (${g.got} of ${g.want} bought)`).join(', ')}.`
          : 'Every gap is filled.'}
      </li>
    </ul>
  )
}

export function ReportCard({ a }: { a: Auction }) {
  const reports = teamReports(a).sort((x, y) => share(y) - share(x) || y.value - y.spend - (x.value - x.spend))
  const me = reports.find((r) => r.isUser)
  return (
    <section className="mt-6">
      <h2 className="display text-[28px] uppercase">Report card</h2>
      <p className="text-[13px] text-muted">
        Gaps: the roles each team had to fill when the auction opened. A role is filled when the team bought enough
        players for it, or as many as its open slots allowed. P50: the middle of each player's price band.
      </p>
      {me && (
        <div className="mt-3 bg-surface p-4">
          <p className="label text-[11px] text-volt">You · {me.name}</p>
          <UserLines me={me} ai={reports.filter((r) => !r.isUser)} />
        </div>
      )}
      <div className="scroll-x mt-3">
        <table className="w-full min-w-[640px] text-left text-[13px]">
          <thead className="label text-[10px] text-muted">
            <tr>
              <th className="py-2 pr-3">Team</th>
              <th className="py-2 pr-3">Gaps filled</th>
              <th className="py-2 pr-3">Spent</th>
              <th className="py-2 pr-3">P50 of buys</th>
              <th className="py-2 pr-3">Steals</th>
              <th className="py-2 pr-3">Overpays</th>
              <th className="py-2 pr-3">Squad</th>
            </tr>
          </thead>
          <tbody>
            {reports.map((r) => (
              <tr key={r.code} className={`border-t border-line align-top ${r.isUser ? 'text-volt' : ''}`}>
                <td className="py-2 pr-3 font-bold">
                  {r.code}
                  {r.isUser ? ' (you)' : ''}
                </td>
                <td className="py-2 pr-3">
                  <b>
                    {r.filled} of {r.roles} role{r.roles === 1 ? '' : 's'}
                  </b>
                  <span className="block text-[11px] text-muted">
                    {r.gaps.map((g) => `${gapName(g.role)} ${g.got}/${g.want}`).join(' · ')}
                    {r.slots < r.gaps.reduce((s, g) => s + g.want, 0) ? ` · ${r.slots} slots` : ''}
                  </span>
                </td>
                <td className="py-2 pr-3">{cr(r.spend)}</td>
                <td className="py-2 pr-3">{cr(r.value)}</td>
                <td className="py-2 pr-3">{r.steals}</td>
                <td className="py-2 pr-3">{r.overpays}</td>
                <td className="py-2 pr-3">
                  {r.squad} ({r.overseas} overseas)
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
