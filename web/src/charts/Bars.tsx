// Bar charts (design spec v2, 4.4). Bars have radius 4 and carry their number as text, so no axis is needed.
// The latest value is volt; a score of 0 is a 2 px line.
import type { Innings } from '../lib/api'
import { num, teamShort } from '../lib/format'

export function InningsBars({ innings }: { innings: Innings[] }) {
  const ordered = [...innings].reverse() // the API gives newest first: oldest first, left to right
  const max = Math.max(1, ...ordered.map((i) => i.runs))
  const label = `Last ${ordered.length} innings: ${ordered.map((i) => `${i.runs}${i.not_out ? ' not out' : ''}`).join(', ')}.`
  return (
    <div role="img" aria-label={label} className="scroll-x">
      <div className="flex h-48 min-w-[300px] items-end gap-1.5 lg:h-56 lg:gap-2">
        {ordered.map((i, k) => (
          <div key={i.innings_id} className="flex min-w-0 flex-1 flex-col items-center justify-end">
            <span className="display mb-1 text-[16px] lg:text-[20px]">
              {i.runs}
              {i.not_out ? '*' : ''}
            </span>
            <div
              className={`w-full max-w-[120px] rounded-[4px] ${k === ordered.length - 1 ? 'bg-volt' : 'bg-blue'}`}
              style={{ height: i.runs === 0 ? '2px' : `${Math.max(4, (i.runs / max) * 130)}px` }}
            />
            <span className="mt-2 h-7 text-center text-[11px] leading-tight text-muted">v {teamShort(i.opponent)}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

export function SeasonBars({ seasons }: { seasons: { season: number; average: number | null; first_inns_count: number }[] }) {
  const shown = seasons.filter((s) => s.average != null)
  const max = Math.max(1, ...shown.map((s) => s.average!))
  const label = `Average first innings by season: ${shown.map((s) => `${s.season} ${num(s.average, 1)}`).join(', ')}.`
  return (
    <div role="img" aria-label={label} className="scroll-x">
      <div className="flex h-52 items-end gap-2" style={{ minWidth: `${shown.length * 56}px` }}>
        {shown.map((s, k) => (
          <div key={s.season} className="flex min-w-12 flex-1 flex-col items-center justify-end">
            <span className="display mb-1 text-[16px] lg:text-[18px]">{num(s.average, 1)}</span>
            <div
              className={`w-full rounded-[4px] ${k === shown.length - 1 ? 'bg-volt' : 'bg-green'}`}
              style={{ height: `${Math.max(6, (s.average! / max) * 130)}px` }}
            />
            <span className="mt-2 text-center text-[11px] text-muted">
              {s.season} · {s.first_inns_count}
            </span>
          </div>
        ))}
      </div>
    </div>
  )
}
