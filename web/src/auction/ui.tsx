// Auction screens: war room, player card with price band, bid feed with reasons, rivals, sold banner.
// All text and numbers come from the engine state (engine.ts) and reasons.ts. No model call.
// Look: design spec v2 (mockups 07 and 08). IPL team colours are used here only (auction/teamColors.ts).
import { useMemo } from 'react'
import {
  gapFor,
  reserveNeeded,
  spendable,
  type Auction,
  type LiveLot,
  type LotResult,
  type Player,
  type TeamState,
} from './engine'
import { buyText, cr, eventText, gapName, marketText, needText, salaryText, unsoldText } from './reasons'
import { markBackground, teamColor, teamTileStyle } from './teamColors'

const ROLE: Record<string, string> = { batter: 'Batter', keeper: 'Wicketkeeper', allrounder: 'All-rounder', bowler: 'Bowler' }

export function roleText(p: { role: string; bowl: string | null; bowl_kind?: string | null }) {
  const kind = p.bowl && (p.role === 'bowler' || p.role === 'allrounder') ? ` (${p.bowl_kind && p.bowl_kind !== 'unknown' ? p.bowl_kind : p.bowl})` : ''
  return `${ROLE[p.role] ?? p.role}${kind}`
}

/** The 2-colour team mark (main colour and second colour). Decoration only: the team code is always next to it. */
export function TeamMark({ code, size = 14 }: { code: string; size?: number }) {
  const c = teamColor(code)
  if (!c) return null
  return (
    <span
      aria-hidden="true"
      className="inline-block shrink-0 align-[-2px]"
      style={{ width: size, height: size, borderRadius: size >= 24 ? 8 : 4, background: markBackground(c) }}
    />
  )
}

/** "Your team" tile: the team's main colour, a base line in its second colour. Text colour passes 4.5:1. */
export function TeamTile({ code, className = '', children }: { code: string | null; className?: string; children: React.ReactNode }) {
  const style = teamTileStyle(code)
  return (
    <div className={`rounded-card border ${style ? '' : 'border-transparent bg-volt text-ink'} ${className}`} style={style}>
      {children}
    </div>
  )
}

function Chip({ children, tone = 'line' }: { children: React.ReactNode; tone?: 'line' | 'volt' | 'orange' | 'green' | 'purple' }) {
  const cls = {
    line: 'bg-soft text-muted',
    volt: 'bg-volt text-ink',
    orange: 'bg-soft text-warn',
    green: 'bg-green text-white',
    purple: 'bg-violet text-white',
  }[tone]
  return <span className={`inline-flex min-h-7 items-center rounded-pill px-2.5 text-[12px] font-semibold ${cls}`}>{children}</span>
}

// ---------------------------------------------------------------- price band

/** P10-P90 band with P50, the last IPL price and the current bid (spec 4.7: track, P50 tick, dot at the bid).
 *  Log scale, so cheap and dear players both read. */
export function BandBar({ p, price }: { p: Player; price: number | null }) {
  const lo = Math.max(0.2, Math.min(p.p10, p.base_cr, price ?? p.p10, p.last_price_cr ?? p.p10) * 0.8)
  const hi = Math.max(p.p90, price ?? 0, p.last_price_cr ?? 0) * 1.15
  const x = (v: number) => (100 * (Math.log(v) - Math.log(lo))) / (Math.log(hi) - Math.log(lo))
  const label = `Price band P10 ${p.p10}, P50 ${p.p50}, P90 ${p.p90} crore${price ? `; current bid ${price}` : ''}`
  return (
    <div className="mt-5">
      <div role="img" aria-label={label} className="relative mx-2 h-6 text-fg">
        <span className="absolute inset-x-0 top-1/2 h-2 -translate-y-1/2 rounded-full bg-current opacity-15" />
        <span
          className="absolute top-1/2 h-2 -translate-y-1/2 rounded-full bg-current opacity-50"
          style={{ left: `${x(p.p10)}%`, width: `${Math.max(1, x(p.p90) - x(p.p10))}%` }}
        />
        <span className="absolute top-0 h-6 w-0.5 -translate-x-1/2 bg-current" style={{ left: `${x(p.p50)}%` }} />
        {p.last_price_cr ? (
          <span className="absolute top-0.5 h-5 w-1 -translate-x-1/2 rounded-full bg-warn" style={{ left: `${x(p.last_price_cr)}%` }} />
        ) : null}
        {price ? (
          <span
            className="absolute top-1/2 h-4 w-4 -translate-x-1/2 -translate-y-1/2 rounded-full bg-current ring-2 ring-[var(--card)]"
            style={{ left: `${x(price)}%` }}
          />
        ) : null}
      </div>
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-muted">
        <span>
          <span className="inline-block h-2 w-3 rounded-full bg-fg/50 align-middle" /> P10-P90 {p.p10}-{p.p90}
        </span>
        <span>
          <span className="inline-block h-2.5 w-0.5 bg-fg align-middle" /> P50 {p.p50}
        </span>
        {p.last_price_cr ? (
          <span>
            <span className="inline-block h-2.5 w-1 rounded-full bg-warn align-middle" /> Last IPL {p.last_price_cr}
            {p.last_team ? ` (${p.last_team})` : ''}
          </span>
        ) : null}
        {price ? (
          <span>
            <span className="inline-block h-2.5 w-2.5 rounded-full bg-fg align-middle" /> Bid {price.toFixed(2)}
          </span>
        ) : null}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- player card

export function PlayerCard({ p, price }: { p: Player; price: number | null }) {
  const f = p.form ?? {}
  const m = marketText(p)
  const lapsed = !p.ipl_last_season || p.ipl_last_season < 2025
  return (
    <div>
      <div className="flex flex-wrap gap-1.5">
        <Chip tone={p.overseas ? 'purple' : 'line'}>{p.overseas ? 'Overseas' : 'Indian'}</Chip>
        <Chip>{p.capped ? 'Capped' : 'Uncapped'}</Chip>
        {p.age !== null && <Chip>Age {Math.floor(p.age)}</Chip>}
        <Chip tone={lapsed ? 'orange' : 'green'}>{p.ipl_last_season ? `Last IPL ${p.ipl_last_season}` : 'Never played IPL'}</Chip>
        {p.last_auction?.called && <Chip tone="orange">Unsold {p.last_auction.season}</Chip>}
        <Chip tone={m.tone === 'hot' ? 'volt' : m.tone === 'warm' ? 'line' : 'orange'}>Market interest {m.pct}%</Chip>
      </div>
      <h2 className="display mt-4 text-[40px] break-words uppercase lg:text-[52px]">{p.name}</h2>
      <p className="mt-1 text-[15px] font-semibold">
        {roleText(p)}
        {p.nationality ? ` · ${p.nationality}` : ''}
        {p.bat_hand === 'L' ? ' · left-hand bat' : ''}
      </p>
      <dl className="mt-4 grid gap-2.5 text-sm sm:grid-cols-2">
        <div className="rounded-tile border-l-4 border-mark bg-soft px-4 py-3">
          <dt className="label text-[11px] text-accent-text">IPL, last 2 years</dt>
          <dd className="mt-1 text-[15px]">{p.ipl_matches_2y ?? 0} matches</dd>
        </div>
        <div className="rounded-tile border-l-4 border-mark bg-soft px-4 py-3">
          <dt className="label text-[11px] text-accent-text">All T20, last 24 months</dt>
          <dd className="mt-1 text-[15px]">
            {f.matches_24m ?? 0} m
            {f.sr_24m ? ` · SR ${f.sr_24m}` : ''}
            {f.wkts_24m ? ` · ${f.wkts_24m} wkts` : ''}
            {f.econ_24m ? ` · econ ${f.econ_24m}` : ''}
          </dd>
        </div>
      </dl>
      <BandBar p={p} price={price} />
      {(p.sell_drivers?.length ?? 0) > 0 && (
        <p className="mt-2 text-[12px] text-muted">
          Market interest: {p.sell_drivers!.map((d) => `${d.label} ${d.effect === 'up' ? '▲' : '▼'}`).join(' · ')}
        </p>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- feed and rivals

export function Feed({ live }: { live: LiveLot }) {
  // The full reason shows on a team's first bid of the lot; later bids by the same team show the price only.
  const first = new Map<string, number>()
  live.events.forEach((e, i) => {
    if (!first.has(e.team)) first.set(e.team, i)
  })
  const items = live.events.map((e, i) => ({ e, i })).reverse().slice(0, 14)
  if (!items.length)
    return <p className="text-[14px] text-muted">{live.market.open ? 'Waiting for the first bid.' : unsoldText(live)}</p>
  return (
    <ol className="space-y-2.5" aria-label="Bids and reasons">
      {items.map(({ e, i }) => {
        const t = eventText(e, live)
        const showWhy = e.kind !== 'bid' || first.get(e.team) === i
        return (
          <li key={i} className={`border-l-2 pl-3 ${e.kind === 'stop' ? 'border-warn' : e.kind === 'bid' ? 'border-mark' : 'border-violet'}`}>
            <p className="flex items-center gap-2 text-[13px] font-bold">
              <TeamMark code={e.team} size={12} />
              {t.head}
            </p>
            {t.why && showWhy && <p className="text-[12px] text-muted">{t.why}</p>}
          </li>
        )
      })}
    </ol>
  )
}

const RANK: Record<string, number> = { High: 0, Some: 1, Low: 2 }

/** Who wants this player: AI teams with interest (no limits shown until they drop out), and your own fit. */
export function Rivals({ live, me }: { live: LiveLot; me: TeamState | null }) {
  const rows = Object.values(live.reasons)
    .filter((r) => r.kind === 'interest')
    .map((r) => ({ r, level: r.fit.priority === 'high' || r.fit.tier === 1 ? 'High' : r.fit.priority === 'medium' ? 'Some' : 'Low' }))
    .sort((x, y) => RANK[x.level] - RANK[y.level] || y.r.slots.purse_per_slot_cr - x.r.slots.purse_per_slot_cr)
  const mine = me ? gapFor(me, live.lot.player) : null
  return (
    <div>
      {me && (
        <p className="text-[14px]">
          <span className="font-bold">You: </span>
          {mine ? `this fills your ${gapName(mine.role)} gap (${mine.priority}, ${mine.count} to fill).` : 'no gap of yours for this role.'}
        </p>
      )}
      {rows.length ? (
        <ul className="mt-2 divide-y divide-line text-[13px]">
          {rows.map(({ r, level }) => (
            <li key={r.team} className="flex items-baseline justify-between gap-2 py-2">
              <span>
                <TeamMark code={r.team} size={12} /> <b>{r.team}</b> <span className="text-muted">{needText(r)}</span>
              </span>
              <span className={`label shrink-0 text-[10px] tabular-nums ${level === 'High' ? 'text-volt' : 'text-muted'}`}>
                {level} · {cr(r.slots.purse_per_slot_cr)}/slot
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-2 text-[14px] text-muted">No AI team is interested. {live.market.open ? '' : unsoldText(live)}</p>
      )}
      <p className="mt-2 text-[12px] text-muted">
        Interest comes from each team's gaps, shortlist, purse per open slot and rivals. A team's limit is shown when it drops out.
      </p>
    </div>
  )
}

export function SoldBanner({ res, p }: { res: LotResult; p: Player }) {
  return (
    <div className="py-4">
      <p className="label text-[12px] text-muted">{res.name}</p>
      <p className="display mt-3 flex flex-wrap items-center gap-3 text-[48px] uppercase lg:text-[64px]">
        {res.sold && res.team ? <TeamMark code={res.team} size={36} /> : null}
        {res.sold ? `Sold to ${res.team}` : 'Unsold'}
      </p>
      {res.sold && <p className="display mt-2 text-[40px] text-volt">{cr(res.price)}</p>}
      {res.sold && salaryText(res.price, res.salary) && (
        <p className="mt-1 text-[13px] text-muted">
          Salary {cr(res.salary)} (capped). The team pays the full {cr(res.price)} from its purse.
        </p>
      )}
      <ul className="mt-4 space-y-1 text-[14px]">
        {res.sold ? buyText(res, p).map((line) => <li key={line}>{line}</li>) : <li className="text-muted">No team bid for him in this round.</li>}
      </ul>
    </div>
  )
}

// ---------------------------------------------------------------- war room

interface Retained {
  name: string
  overseas: boolean
  role: string
  bowl?: string | null
}

export function WarRoom({ a, team, retained, onStart, onBack }: {
  a: Auction
  team: string
  retained: Retained[]
  onStart: () => void
  onBack: () => void
}) {
  const me = a.teams[team]
  const open = a.rules.squad_max - me.squad
  const must = Math.max(0, a.rules.squad_min - me.squad)
  const os = Math.max(0, Math.min(a.rules.overseas_max - me.overseas, open))
  const perSlot = spendable(me, a.rules) / Math.max(1, open)
  const byId = useMemo(() => new Map(a.lots.map((l) => [l.player.id, l.player])), [a])
  const shortlist = [...me.shortlist.entries()]
    .map(([id, s]) => ({ p: byId.get(id)!, ...s }))
    .filter((x) => x.p)
    .sort((x, y) => Number(!!y.first) - Number(!!x.first) || x.tier - y.tier || y.score - x.score)
  const groups = ['keeper', 'batter', 'allrounder', 'bowler'].map((role) => ({ role, list: retained.filter((r) => r.role === role) }))
  const rivals = me.needs
    .filter((g) => g.count > 0)
    .map((g) => ({
      g,
      teams: a.order
        .filter((c) => c !== team && a.teams[c].needs.some((h) => h.role === g.role && h.count > 0))
        .map((c) => ({ c, perSlot: spendable(a.teams[c], a.rules) / Math.max(1, a.rules.squad_max - a.teams[c].squad) }))
        .sort((x, y) => y.perSlot - x.perSlot),
    }))
  return (
    <div className="py-6">
      <p className="label text-[12px] text-accent-text">War room · before lot 1</p>
      <TeamTile code={team} className="mt-3 p-[18px] lg:p-[22px]">
        <p className="display text-[44px] uppercase lg:text-[72px]">{me.name}</p>
        <dl className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
          {[
            [cr(me.purse), 'Purse'],
            [`${open}`, `Open slots (${must} must)`],
            [`${os}`, 'Overseas slots'],
            [cr(perSlot), 'Per open slot'],
          ].map(([v, l]) => (
            <div key={l} className="flex flex-col-reverse">
              <dt className="label mt-1 text-[10px]">{l}</dt>
              <dd className="display text-[30px] lg:text-[40px]">{v}</dd>
            </div>
          ))}
        </dl>
        {reserveNeeded(me, a.rules, false) > 0 && (
          <p className="mt-3 text-[13px] font-semibold">Keep {cr(reserveNeeded(me, a.rules, false))} to reach {a.rules.squad_min} players.</p>
        )}
      </TeamTile>

      <div className="mt-4 grid gap-3.5 lg:mt-[18px] lg:grid-cols-3 lg:gap-[18px]">
        <section className="card card-pad">
          <h2 className="label text-[12px]">Your gaps</h2>
          {me.needs.filter((g) => g.count > 0).length ? (
            <ul className="mt-3 space-y-3">
              {me.needs
                .filter((g) => g.count > 0)
                .map((g) => (
                  <li key={g.role}>
                    <div className="flex justify-between text-[14px]">
                      <span className="font-bold">{gapName(g.role)}</span>
                      <span className={g.priority === 'high' ? 'text-volt' : 'text-muted'}>
                        {g.count} short · {g.priority}
                      </span>
                    </div>
                    <div className="mt-1.5 flex gap-1">
                      {Array.from({ length: g.count }, (_, i) => (
                        <span key={i} className={`h-2 flex-1 rounded-full ${g.priority === 'high' ? 'bg-mark' : 'bg-line-strong'}`} />
                      ))}
                    </div>
                  </li>
                ))}
            </ul>
          ) : (
            <p className="mt-3 text-[14px] text-muted">No role gap against the balanced squad (2 keepers, 6 batters, 5 all-rounders, 8 bowlers).</p>
          )}
          <ul className="mt-3 space-y-1 text-[13px] text-muted">
            {me.sub.wrist_spin === 0 && <li>No wrist spinner in the squad: a leg-spinner is a plus.</li>}
            {me.sub.left_bat <= 3 && <li>Only {me.sub.left_bat} left-hand batters: a left-hander is a plus.</li>}
          </ul>
        </section>

        <section className="card card-pad">
          <h2 className="label text-[12px]">Shortlist</h2>
          <p className="mt-1 text-[12px] text-muted">
            Best fits for your gaps: P50 × market interest, less when the price is high for your purse per slot. Tier 1 =
            as many as each gap needs.
          </p>
          <ul className="mt-2 divide-y divide-line text-[13px]">
            {shortlist.slice(0, 12).map(({ p, tier, gap, first }) => (
              <li key={p.id} className="flex items-baseline justify-between gap-2 py-2">
                <span>
                  <span className={`label mr-1 text-[10px] ${tier === 1 ? 'text-volt' : 'text-muted'}`}>{first ? '1st' : `T${tier}`}</span>
                  <b>{p.name}</b>
                  {p.overseas ? ' *' : ''} <span className="text-muted">{gapName(gap)}</span>
                </span>
                <span className="shrink-0 text-muted tabular-nums">
                  P50 {p.p50} · {Math.round((p.p_sell ?? 1) * 100)}%
                </span>
              </li>
            ))}
          </ul>
          <p className="mt-1 text-[12px] text-muted">* overseas</p>
        </section>

        <section className="card card-pad">
          <h2 className="label text-[12px]">Rivals for your gaps</h2>
          <ul className="mt-3 space-y-3 text-[13px]">
            {rivals.map(({ g, teams }) => (
              <li key={g.role}>
                <p className="font-bold">{gapName(g.role)}</p>
                <p className="text-muted">
                  {teams.length ? teams.map((t) => `${t.c} ${cr(t.perSlot)}/slot`).join(' · ') : 'No other team needs this role.'}
                </p>
              </li>
            ))}
          </ul>
        </section>
      </div>

      <section className="mt-6">
        <h2 className="label text-[12px]">Retained squad ({retained.length})</h2>
        <div className="mt-3 grid gap-3.5 sm:grid-cols-2 lg:grid-cols-4 lg:gap-[18px]">
          {groups.map(({ role, list }) => (
            <div key={role} className="card p-4">
              <p className="label text-[10px] text-muted">
                {ROLE[role]}s · {list.length}
              </p>
              <ul className="mt-2 space-y-0.5 text-[13px]">
                {list.map((r) => (
                  <li key={r.name}>
                    {r.name}
                    {r.overseas ? ' *' : ''}
                    {r.bowl && (role === 'bowler' || role === 'allrounder') ? <span className="text-muted"> · {r.bowl}</span> : null}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      </section>

      <div className="sticky bottom-[76px] z-30 mt-6 flex gap-2 bg-bg py-3 lg:bottom-0">
        <button onClick={onBack} className="btn btn-secondary h-14">
          Back
        </button>
        <button onClick={onStart} className="btn btn-primary h-14 flex-1 text-[17px]">
          Start the auction
        </button>
      </div>
    </div>
  )
}
