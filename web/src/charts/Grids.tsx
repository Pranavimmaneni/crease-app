// Grid charts. Wide grids scroll inside their own box with the first column fixed (docs/design.md).
import type { GridCell, PitchCell } from '../lib/api'
import { blueRamp, position, purpleRamp, textOn } from '../lib/color'
import { sr } from '../lib/format'

const PHASE_HEAD = { 1: 'Powerplay 1–6', 2: 'Middle 7–15', 3: 'Death 16–20' } as Record<number, string>

/** Batter vs bowling group by phase. Purple ramp by strike rate, dashed under 30 balls,
 *  volt outline on the weakest known cell with 30+ balls. */
export function HeatGrid({ grid, weakest }: { grid: GridCell[]; weakest: GridCell | null }) {
  const groups = [...new Set(grid.map((c) => c.bowling_group))].filter((g) => g !== 'Unknown')
  const phases = [1, 2, 3]
  const ranked = grid.filter((c) => !c.low_sample && c.strike_rate != null && c.bowling_group !== 'Unknown')
  const lo = Math.min(...ranked.map((c) => c.strike_rate!))
  const hi = Math.max(...ranked.map((c) => c.strike_rate!))
  const isWeakest = (c: GridCell) => weakest && c.bowling_group === weakest.bowling_group && c.phase === weakest.phase
  return (
    <div className="scroll-x">
      <table className="w-full min-w-[340px] border-separate border-spacing-1">
        <caption className="sr-only">Strike rate by bowling type and phase, with balls faced</caption>
        <thead>
          <tr>
            <th className="sticky left-0 z-10 bg-ink" />
            {phases.map((p) => (
              <th key={p} scope="col" className="label bg-ink py-2 text-[10px] text-muted lg:display lg:bg-black lg:text-[18px] lg:text-white">
                {PHASE_HEAD[p]}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {groups.map((g) => (
            <tr key={g}>
              <th scope="row" className="sticky left-0 z-10 w-[92px] bg-ink pr-2 text-left text-[12px] leading-tight font-semibold lg:w-[200px] lg:text-[15px]">
                {g}
              </th>
              {phases.map((p) => {
                const c = grid.find((x) => x.bowling_group === g && x.phase === p)!
                const weak = isWeakest(c)
                if (c.low_sample || c.strike_rate == null) {
                  return (
                    <td key={p} className="h-[60px] border-2 border-dashed border-line-strong text-center lg:h-[66px]">
                      <span className="display text-[22px] text-muted lg:text-[30px]">{sr(c.strike_rate).replace(/\.\d$/, '')}</span>
                      <span className="ml-1 text-[10px] text-muted">{c.balls} b</span>
                    </td>
                  )
                }
                const bg = purpleRamp(position(c.strike_rate, lo, hi))
                return (
                  <td
                    key={p}
                    className={`h-[60px] text-center lg:h-[66px] ${weak ? 'outline-[3px] -outline-offset-[3px] outline-volt' : ''}`}
                    style={{ background: bg, color: textOn(bg), outlineStyle: weak ? 'solid' : undefined }}
                  >
                    <span className="display text-[24px] lg:text-[32px]">{Math.round(c.strike_rate)}</span>
                    <span className="ml-1 text-[10px] font-bold">{weak ? 'BOWL HERE' : `${c.balls} b`}</span>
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

/** Batter strike rate by length and line. Darker blue = scores faster. Dashed under 30 balls. */
export function PitchGrid({ cells, weakest }: { cells: PitchCell[]; weakest: PitchCell | null }) {
  const lines = [...new Map(cells.map((c) => [c.line, c.line_label])).entries()]
  const lengths = [...new Map(cells.map((c) => [c.length, c.length_label])).entries()]
  const ranked = cells.filter((c) => !c.low_sample && c.strike_rate != null)
  const lo = Math.min(...ranked.map((c) => c.strike_rate!))
  const hi = Math.max(...ranked.map((c) => c.strike_rate!))
  return (
    <div className="scroll-x">
      <table className="w-full min-w-[420px] border-separate border-spacing-1">
        <caption className="sr-only">Strike rate by length and line, with balls faced</caption>
        <thead>
          <tr>
            <th className="sticky left-0 z-10 bg-inherit" />
            {lines.map(([line, text]) => (
              <th key={line} scope="col" className="label pb-1 text-[10px]">{text}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {lengths.map(([length, text]) => (
            <tr key={length}>
              <th scope="row" className="sticky left-0 z-10 bg-inherit pr-2 text-left text-[13px] font-semibold">{text}</th>
              {lines.map(([line]) => {
                const c = cells.find((x) => x.length === length && x.line === line)!
                const weak = weakest && weakest.length === length && weakest.line === line
                if (c.low_sample || c.strike_rate == null) {
                  return (
                    <td key={line} className="h-12 border border-dashed border-current/40 text-center text-[10px] opacity-70">
                      {c.balls ? `${c.balls} b` : ''}
                    </td>
                  )
                }
                const bg = weak ? '#FFFFFF' : blueRamp(position(c.strike_rate, lo, hi))
                return (
                  <td
                    key={line}
                    className={`h-12 text-center ${weak ? 'border-[3px] border-ink' : ''}`}
                    style={{ background: bg, color: textOn(bg) }}
                  >
                    <span className="display block text-[20px]">{Math.round(c.strike_rate)}</span>
                    <span className="block text-[10px] font-bold">{weak ? 'BOWL HERE' : `${c.balls} b`}</span>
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
