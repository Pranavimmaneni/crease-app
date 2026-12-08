// Auction charts (plan v4 X-6). The numbers come from the engine state in the browser, not from SQL, so these
// are HTML marks (not Vega specs). Colours come from charts/theme.ts only; text uses the text tokens.
// Each chart has a legend, a hover title on every row and a table view in a closed Details.
import type { ReactNode } from 'react'
import { TOKENS } from '../charts/theme'
import { Details } from '../ui'
import type { Auction, Buy, Player } from './engine'
import { cr } from './reasons'

const T = TOKENS.dark
export const PURSE = T.categorical[0]
const SQUAD = T.categorical[2]
const IN_BAND = T.categorical[0]
const OVER = T.categorical[1]
const UNDER = T.categorical[2]

function Swatch({ color, round = false, children }: { color: string; round?: boolean; children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span aria-hidden="true" className={`inline-block h-2.5 w-2.5 ${round ? 'rounded-full' : ''}`} style={{ background: color }} />
      {children}
    </span>
  )
}

/** A thin horizontal bar, anchored left, with a rounded data end. */
function Bar({ share, color, tick }: { share: number; color: string; tick?: number }) {
  const w = Math.max(0, Math.min(1, share)) * 100
  return (
    <div className="relative h-1.5" style={{ background: T.grid }}>
      <div className="absolute inset-y-0 left-0 rounded-r" style={{ width: `${w}%`, background: color }} />
      {tick !== undefined && (
        <div aria-hidden="true" className="absolute -top-0.5 h-2.5 w-0.5" style={{ left: `${tick * 100}%`, background: T.muted }} />
      )}
    </div>
  )
}

/** Set-up card: one square per open slot; the overseas slots (orange) first. Words only in the legend. */
export function SlotPips({ slots, overseas }: { slots: number; overseas: number }) {
  return (
    <span aria-hidden="true" className="mt-2 flex flex-wrap gap-0.5" data-testid="slot-pips">
      {Array.from({ length: slots }, (_, i) => (
        <span key={i} className="h-2 w-2" style={{ background: i < overseas ? OVER : SQUAD }} />
      ))}
    </span>
  )
}

export function SlotLegend() {
  return (
    <span className="flex gap-3">
      <Swatch color={SQUAD}>Slot</Swatch>
      <Swatch color={OVER}>Overseas slot</Swatch>
    </span>
  )
}

export interface PurseRow {
  code: string
  isUser: boolean
  purse: number
  start: number
  squad: number
  overseas: number
}

export function purseRows(a: Auction): PurseRow[] {
  return a.order.map((code) => {
    const t = a.teams[code]
    const spent = t.bought.reduce((s, b) => s + b.price, 0)
    return { code, isUser: t.isUser, purse: t.purse, start: t.purse + spent, squad: t.squad, overseas: t.overseas }
  })
}

/** Live: purse left (blue) and squad size (green) for each team. One scale for all teams. */
export function PurseBars({ a, table }: { a: Auction; table?: ReactNode }) {
  const rows = purseRows(a)
  const top = Math.max(...rows.map((r) => r.start), 1)
  const { squad_min: min, squad_max: max, overseas_max: osMax } = a.rules
  return (
    <figure data-testid="purse-bars">
      <figcaption className="flex flex-wrap items-center justify-between gap-2">
        <span className="label text-[11px]">All teams</span>
        <span className="flex gap-3 text-[11px] text-muted">
          <Swatch color={PURSE}>Purse left</Swatch>
          <Swatch color={SQUAD}>Squad</Swatch>
        </span>
      </figcaption>
      <ul className="mt-2 space-y-2">
        {rows.map((r) => (
          <li
            key={r.code}
            title={`${r.code}: ₹${r.purse.toFixed(2)} cr left of ₹${r.start.toFixed(2)} cr · squad ${r.squad} of ${min}-${max} · overseas ${r.overseas} of ${osMax}`}
            className="grid grid-cols-[3rem_1fr_5.5rem] items-center gap-2 text-[12px]"
          >
            <span className={`font-bold ${r.isUser ? 'text-volt' : ''}`}>{r.code}</span>
            <span className="flex flex-col gap-0.5">
              <Bar share={r.purse / top} color={PURSE} />
              <Bar share={r.squad / max} color={SQUAD} tick={min / max} />
            </span>
            <span className="text-right tabular-nums">
              ₹{r.purse.toFixed(1)} · {r.squad}
            </span>
          </li>
        ))}
      </ul>
      {table && <Details summary="Table">{table}</Details>}
    </figure>
  )
}

export interface BandRow {
  name: string
  team: string
  price: number
  p10: number
  p50: number
  p90: number
}

export function bandRows(a: Auction, team: string | null, limit = 10): BandRow[] {
  const byId = new Map<number, Player>(a.lots.map((l) => [l.player.id, l.player]))
  const buys: { b: Buy; team: string }[] = []
  for (const code of team ? [team] : a.order) for (const b of a.teams[code].bought) buys.push({ b, team: code })
  return buys
    .filter(({ b }) => byId.has(b.player_id))
    .sort((x, y) => y.b.price - x.b.price)
    .slice(0, limit)
    .map(({ b, team: code }) => {
      const p = byId.get(b.player_id)!
      return { name: b.name, team: code, price: b.price, p10: p.p10, p50: p.p50, p90: p.p90 }
    })
}

const where = (r: BandRow) => (r.price > r.p90 + 1e-9 ? 'over' : r.price < r.p10 - 1e-9 ? 'under' : 'in')
const DOT = { over: OVER, under: UNDER, in: IN_BAND } as const
const WORD = { over: 'Above P90', under: 'Below P10', in: 'In band' } as const

/** Report card: each buy's price (dot) against its P10-P90 band (line) and P50 (tick). One ₹ scale. */
export function PriceBands({ rows, title }: { rows: BandRow[]; title: string }) {
  if (!rows.length) return null
  const top = Math.max(...rows.map((r) => Math.max(r.price, r.p90))) * 1.05
  const x = (v: number) => `${(100 * v) / top}%`
  const showTeam = new Set(rows.map((r) => r.team)).size > 1
  return (
    <figure className="mt-3 bg-surface p-4" data-testid="price-bands">
      <figcaption className="flex flex-wrap items-center justify-between gap-2">
        <span className="label text-[11px]">{title}</span>
        <span className="flex flex-wrap gap-3 text-[11px] text-muted">
          <Swatch color={IN_BAND} round>
            {WORD.in}
          </Swatch>
          <Swatch color={OVER} round>
            {WORD.over}
          </Swatch>
          <Swatch color={UNDER} round>
            {WORD.under}
          </Swatch>
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden="true" className="inline-block h-0.5 w-4" style={{ background: T.muted }} />
            P10-P90
          </span>
        </span>
      </figcaption>
      <ul className="mt-3 space-y-1">
        {rows.map((r) => {
          const w = where(r)
          return (
            <li
              key={`${r.team}-${r.name}`}
              title={`${r.name} (${r.team}): ${cr(r.price)} · band ${cr(r.p10)} to ${cr(r.p90)} · P50 ${cr(r.p50)} · ${WORD[w]}`}
              className="grid min-h-8 grid-cols-[7.5rem_1fr_4.5rem] items-center gap-2 text-[12px] sm:grid-cols-[11rem_1fr_5rem]"
            >
              <span className="truncate">
                {r.name}
                {showTeam && <span className="text-muted"> · {r.team}</span>}
              </span>
              <span className="relative h-4">
                <span className="absolute top-1/2 h-0.5 -translate-y-1/2" style={{ left: x(r.p10), width: x(r.p90 - r.p10), background: T.muted }} />
                <span className="absolute top-1/2 h-3 w-0.5 -translate-y-1/2" style={{ left: x(r.p50), background: T.text }} />
                <span
                  className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full"
                  style={{ left: x(r.price), background: DOT[w], boxShadow: `0 0 0 2px ${T.surface}` }}
                />
              </span>
              <span className="text-right tabular-nums">{cr(r.price)}</span>
            </li>
          )
        })}
      </ul>
      <p className="mt-2 text-[11px] text-muted">Scale ₹0 to ₹{top.toFixed(1)} cr. White tick: P50.</p>
      <Details summary="Table">
        <div className="scroll-x">
          <table className="w-full min-w-[480px] text-left text-[12px]">
            <thead className="label text-[10px] text-muted">
              <tr>
                <th className="py-1 pr-3">Player</th>
                {showTeam && <th className="py-1 pr-3">Team</th>}
                <th className="py-1 pr-3">Price</th>
                <th className="py-1 pr-3">P10</th>
                <th className="py-1 pr-3">P50</th>
                <th className="py-1 pr-3">P90</th>
                <th className="py-1 pr-3">Band</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={`${r.team}-${r.name}`} className="border-t border-line">
                  <td className="py-1 pr-3">{r.name}</td>
                  {showTeam && <td className="py-1 pr-3">{r.team}</td>}
                  <td className="py-1 pr-3">{cr(r.price)}</td>
                  <td className="py-1 pr-3">{cr(r.p10)}</td>
                  <td className="py-1 pr-3">{cr(r.p50)}</td>
                  <td className="py-1 pr-3">{cr(r.p90)}</td>
                  <td className="py-1 pr-3">{WORD[where(r)]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Details>
    </figure>
  )
}
