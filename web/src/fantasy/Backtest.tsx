// Backtest (W-35): our default team v the hindsight best v the career-average XI on past BBL matches.
// Plan v4: a bar chart (app/viz, from the SQL rows) replaces the 3 number cards; the matches are behind Details.
import { useApi } from '../lib/api'
import { ErrorBox, Loading } from '../components/ui'
import Chart from '../charts/Chart'
import { Details, InfoTip } from '../ui'
import type { Backtest } from './types'
import { dayDate, pts, short } from './ui'

export function BacktestSection() {
  const { data, error, loading } = useApi<Backtest>('/api/fantasy/backtest')
  if (loading) return <Loading label="Loading the backtest" />
  if (error) return <ErrorBox message={error} />
  if (!data) return null
  if (data.status !== 'ok' || !data.summary) return <p className="text-sm text-warn">{data.note}</p>
  const s = data.summary
  const spec = data.charts?.backtest
  return (
    <div>
      <div className="text-sm">
        Our team scored {pts(s.ours_pct_of_best.mean)}% of the hindsight best (mean). It beat the career-average XI
        in {s.ours_beat_career} of {data.n_used} matches.
        <InfoTip label="How the backtest works">
          <p>{data.note}</p>
          <p className="mt-2">{data.method}</p>
          <p className="mt-2">Median: ours {pts(s.ours.median)}, best {pts(s.hindsight.median)}, career XI {pts(s.career_xi.median)}. Ours % of best: median {pts(s.ours_pct_of_best.median)}%.</p>
        </InfoTip>
      </div>
      {spec ? (
        <Chart spec={spec} className="mt-2" />
      ) : (
        <ul className="mt-2 flex flex-col gap-1 text-sm tabular-nums">
          <li>Our default team: {pts(s.ours.mean)}</li>
          <li>Hindsight best: {pts(s.hindsight.mean)}</li>
          <li>Career-average XI: {pts(s.career_xi.mean)}</li>
        </ul>
      )}
      <Details summary="Match by match" count={data.n_used}>
        <div className="scroll-x -mx-4 mt-3 lg:mx-0">
          <table className="w-full min-w-[560px] border-collapse text-[14px] tabular-nums">
            <thead className="border-b border-line">
              <tr>
                {['Date', 'Match', 'Ours', 'Best', 'Career XI', 'Ours % of best'].map((h, i) => (
                  <th key={h} className={`label px-2 py-2.5 text-[11px] text-muted ${i > 1 ? 'text-right' : 'text-left'} ${i === 0 ? 'pl-4 lg:pl-2' : ''}`}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.matches.filter((m) => m.usable).map((m) => (
                <tr key={m.match_id} className="border-t border-line">
                  <td className="py-2.5 pr-2 pl-4 text-[13px] whitespace-nowrap lg:pl-2">{dayDate(m.match_date)}</td>
                  <td className="px-2 text-[13px]">{short(m.team1)} v {short(m.team2)}</td>
                  <td className="px-2 text-right font-bold">{pts(m.ours_points)}</td>
                  <td className="px-2 text-right">{pts(m.hindsight_points)}</td>
                  <td className="px-2 text-right">{pts(m.career_xi_points)}</td>
                  <td className="px-2 text-right">{pts(m.ours_pct_of_best)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Details>
    </div>
  )
}
