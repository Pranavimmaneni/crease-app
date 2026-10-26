// Skewed bar charts (poster style). Each bar carries its number as text, so no axis is needed.
import type { Innings } from '../lib/api'
import { num, teamShort } from '../lib/format'

export function InningsBars({ innings }: { innings: Innings[] }) {
  const ordered = [...innings].reverse() // oldest first, left to right
  const max = Math.max(1, ...ordered.map((i) => i.runs))
  const top = Math.max(...ordered.map((i) => i.runs))
  const label = `Last ${ordered.length} innings: ${ordered.map((i) => `${i.runs}${i.not_out ? ' not out' : ''}`).join(', ')}.`
  return (
    <div role="img" aria-label={label} className="scroll-x">
      <div className="flex h-56 min-w-[560px] items-end gap-2 lg:h-64">
        {ordered.map((i) => (
          <div key={i.innings_id} className="flex flex-1 flex-col items-center justify-end">
            <span className="display mb-1 text-[22px] lg:text-[28px]">
              {i.runs}
              {i.not_out ? '*' : ''}
            </span>
            <div
              className={`w-full -skew-x-12 ${i.runs === top && top > 0 ? 'bg-amber' : 'bg-blue'}`}
              style={{ height: `${Math.max(4, (i.runs / max) * 150)}px` }}
            />
            <span className="label mt-2 text-[10px] text-muted">v {teamShort(i.opponent)}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

export function SeasonBars({ seasons }: { seasons: { season: number; average: number | null; first_inns_count: number }[] }) {
  const shown = seasons.filter((s) => s.average != null)
  const max = Math.max(1, ...shown.map((s) => s.average!))
  const best = Math.max(...shown.map((s) => s.average!))
  const label = `Average first innings by season: ${shown.map((s) => `${s.season} ${num(s.average, 1)}`).join(', ')}.`
  return (
    <div role="img" aria-label={label} className="scroll-x">
      <div className="flex h-56 items-end gap-2" style={{ minWidth: `${shown.length * 64}px` }}>
        {shown.map((s) => (
          <div key={s.season} className="flex min-w-14 flex-1 flex-col items-center justify-end">
            <span className="display mb-1 text-[20px] lg:text-[26px]">{num(s.average, 1)}</span>
            <div
              className={`w-full -skew-x-6 ${s.average === best ? 'bg-amber' : 'bg-green'}`}
              style={{ height: `${Math.max(6, (s.average! / max) * 140)}px` }}
            />
            <span className="label mt-2 text-center text-[10px] text-muted">
              {s.season} · {s.first_inns_count}
            </span>
          </div>
        ))}
      </div>
    </div>
  )
}
