// Grid charts (design spec v2, 4.3). Cells have radius 6; the fill mixes the accent colour with --soft by strike rate.
// Under 30 balls: no fill and a dashed border. "Bowl here": card fill and a ring in the --mark colour.
// Wide grids scroll inside their own box with the first column fixed.
import type { CSSProperties } from 'react'
import type { GridCell, PitchCell } from '../lib/api'
import { position } from '../lib/color'
import { sr } from '../lib/format'

const PHASE_HEAD = { 1: 'Powerplay 1–6', 2: 'Middle 7–15', 3: 'Death 16–20' } as Record<number, string>

// Blue for a player, violet for a matchup. From the `white` mix % up, the cell text is white; below it the text is
// --fg. Both pass 4.5:1 in the light theme (in the dark theme --fg is white on a dark mix).
const ACCENT = {
  blue: { color: '#2457FF', white: 90 },
  violet: { color: '#6A3BF5', white: 85 },
} as const

/** Fill for a cell at position t (0 to 1) between the lowest and highest strike rate. */
function cellStyle(t: number, accent: keyof typeof ACCENT): CSSProperties {
  const a = ACCENT[accent]
  const mix = Math.round(8 + 92 * t)
  return { background: `color-mix(in srgb, ${a.color} ${mix}%, var(--soft))`, color: mix >= a.white ? '#FFFFFF' : 'var(--fg)' }
}

const BOWL_HERE: CSSProperties = { background: 'var(--card)', color: 'var(--fg)', boxShadow: 'inset 0 0 0 2.5px var(--mark)' }
const LOW = 'rounded-cell border-[1.5px] border-dashed border-line-strong text-center'
const HEAD = 'label pb-1 text-center text-[9px] leading-tight tracking-normal text-muted lg:text-[10px] lg:tracking-[0.1em]'

/** Batter vs bowling group by phase. Violet mix by strike rate, dashed under 30 balls,
 *  a ring on the weakest known cell with 30+ balls. */
export function HeatGrid({ grid, weakest }: { grid: GridCell[]; weakest: GridCell | null }) {
  const groups = [...new Set(grid.map((c) => c.bowling_group))].filter((g) => g !== 'Unknown')
  const phases = [1, 2, 3]
  const ranked = grid.filter((c) => !c.low_sample && c.strike_rate != null && c.bowling_group !== 'Unknown')
  const lo = Math.min(...ranked.map((c) => c.strike_rate!))
  const hi = Math.max(...ranked.map((c) => c.strike_rate!))
  const isWeakest = (c: GridCell) => weakest && c.bowling_group === weakest.bowling_group && c.phase === weakest.phase
  return (
    <div className="scroll-x">
      <table className="w-full min-w-[320px] table-fixed border-separate border-spacing-1">
        <caption className="sr-only">Strike rate by bowling type and phase, with balls faced</caption>
        <thead>
          <tr>
            <th className="sticky left-0 z-10 bg-card" />
            {phases.map((p) => (
              <th key={p} scope="col" className={HEAD}>
                {PHASE_HEAD[p]}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {groups.map((g) => (
            <tr key={g}>
              <th scope="row" className="sticky left-0 z-10 w-[84px] bg-card pr-2 text-left text-[12px] leading-tight font-semibold lg:w-[150px] lg:text-[14px]">
                {g}
              </th>
              {phases.map((p) => {
                const c = grid.find((x) => x.bowling_group === g && x.phase === p)!
                const weak = isWeakest(c)
                if (c.low_sample || c.strike_rate == null) {
                  return (
                    <td key={p} className={`h-[52px] ${LOW}`}>
                      <span className="display block text-[19px] text-muted lg:text-[22px]">{sr(c.strike_rate).replace(/\.\d$/, '')}</span>
                      <span className="block text-[10px] text-muted">{c.balls} b</span>
                    </td>
                  )
                }
                return (
                  <td
                    key={p}
                    className="h-[52px] rounded-cell text-center"
                    style={weak ? BOWL_HERE : cellStyle(position(c.strike_rate, lo, hi), 'violet')}
                  >
                    <span className="display block text-[19px] lg:text-[22px]">{Math.round(c.strike_rate)}</span>
                    <span className={`block text-[9px] leading-tight font-semibold lg:text-[10px] ${weak ? '' : 'whitespace-nowrap'}`}>{weak ? 'BOWL HERE' : `${c.balls} b`}</span>
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** Batter strike rate by length and line. Stronger blue = scores faster. Dashed under 30 balls. */
export function PitchGrid({ cells, weakest }: { cells: PitchCell[]; weakest: PitchCell | null }) {
  const lines = [...new Map(cells.map((c) => [c.line, c.line_label])).entries()]
  const lengths = [...new Map(cells.map((c) => [c.length, c.length_label])).entries()]
  const ranked = cells.filter((c) => !c.low_sample && c.strike_rate != null)
  const lo = Math.min(...ranked.map((c) => c.strike_rate!))
  const hi = Math.max(...ranked.map((c) => c.strike_rate!))
  return (
    <div className="scroll-x">
      <table className="w-full min-w-[320px] table-fixed border-separate border-spacing-1">
        <caption className="sr-only">Strike rate by length and line, with balls faced</caption>
        <thead>
          <tr>
            <th className="sticky left-0 z-10 bg-card" />
            {lines.map(([line, text]) => (
              <th key={line} scope="col" className={HEAD}>{text}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {lengths.map(([length, text]) => (
            <tr key={length}>
              <th scope="row" className="sticky left-0 z-10 w-[64px] bg-card pr-1 text-left text-[12px] leading-tight font-semibold lg:w-[96px] lg:text-[13px]">{text}</th>
              {lines.map(([line]) => {
                const c = cells.find((x) => x.length === length && x.line === line)!
                const weak = weakest && weakest.length === length && weakest.line === line
                if (c.low_sample || c.strike_rate == null) {
                  return (
                    <td key={line} className={`h-12 text-[10px] text-muted ${LOW}`}>
                      {c.balls ? `${c.balls} b` : ''}
                    </td>
                  )
                }
                return (
                  <td
                    key={line}
                    className="h-12 rounded-cell text-center"
                    style={weak ? BOWL_HERE : cellStyle(position(c.strike_rate, lo, hi), 'blue')}
                  >
                    <span className="display block text-[19px] lg:text-[20px]">{Math.round(c.strike_rate)}</span>
                    <span className={`block text-[9px] leading-tight font-semibold lg:text-[10px] ${weak ? '' : 'whitespace-nowrap'}`}>{weak ? 'BOWL HERE' : `${c.balls} b`}</span>
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
