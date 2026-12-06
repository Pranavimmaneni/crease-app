// Backtest (W-35): our default team v the hindsight best v the career-average XI on past BBL matches.
import { useState } from 'react'
import { useApi } from '../lib/api'
import { ErrorBox, Loading } from '../components/ui'
import type { Backtest } from './types'
import { dayDate, pts, short } from './ui'

export function BacktestSection() {
  const { data, error, loading } = useApi<Backtest>('/api/fantasy/backtest')
  const [open, setOpen] = useState(false)
  if (loading) return <Loading label="Loading the backtest" />
  if (error) return <ErrorBox message={error} />
  if (!data) return null
  if (data.status !== 'ok' || !data.summary) return <p className="text-sm text-orange">{data.note}</p>
  const s = data.summary
  const rows = [
    { label: 'Our default team', stats: s.ours, accent: true },
    { label: 'Hindsight best', stats: s.hindsight, accent: false },
    { label: 'Career-average XI', stats: s.career_xi, accent: false },
  ]
  return (
    <div>
      <p className="text-sm text-orange">{data.note}</p>
      <div className="mt-3 grid gap-2 sm:grid-cols-3">
        {rows.map((r) => (
          <div key={r.label} className={`p-4 ${r.accent ? 'bg-blue text-white' : 'bg-surface'}`}>
            <p className="label text-[11px] opacity-80">{r.label}</p>
            <p className="display mt-1 text-[44px]">{pts(r.stats.mean)}</p>
            <p className="text-xs opacity-80">mean points a match · median {pts(r.stats.median)}</p>
          </div>
        ))}
      </div>
      <p className="mt-3 text-sm">
        Our team scored {pts(s.ours_pct_of_best.mean)}% of the hindsight best on average (median {pts(s.ours_pct_of_best.median)}%). It beat
        the career-average XI in {s.ours_beat_career} of {data.n_used} matches.
      </p>
      <p className="mt-1 text-xs text-muted">{data.method}</p>
      <button onClick={() => setOpen(!open)} aria-expanded={open} className="label mt-3 h-11 border border-line-strong px-4 text-[11px] hover:text-volt">
        {open ? 'Hide the matches' : `Show the ${data.n_used} matches`}
      </button>
      {open && (
        <div className="scroll-x -mx-4 mt-3 lg:mx-0">
          <table className="w-full min-w-[560px] border-collapse text-sm">
            <thead className="border-b border-line">
              <tr>
                {['Date', 'Match', 'Ours', 'Best', 'Career XI', 'Ours % of best'].map((h, i) => (
                  <th key={h} className={`label px-2 py-2 text-[10px] font-normal text-muted ${i > 1 ? 'text-right' : 'text-left'} ${i === 0 ? 'pl-4 lg:pl-2' : ''}`}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.matches.filter((m) => m.usable).map((m) => (
                <tr key={m.match_id} className="border-b border-line">
                  <td className="py-2 pr-2 pl-4 text-xs whitespace-nowrap lg:pl-2">{dayDate(m.match_date)}</td>
                  <td className="px-2 text-xs">{short(m.team1)} v {short(m.team2)}</td>
                  <td className="px-2 text-right font-semibold">{pts(m.ours_points)}</td>
                  <td className="px-2 text-right">{pts(m.hindsight_points)}</td>
                  <td className="px-2 text-right">{pts(m.career_xi_points)}</td>
                  <td className="px-2 text-right">{pts(m.ours_pct_of_best)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
