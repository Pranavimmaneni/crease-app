// "Last 10 matches" panel: the matches behind the projection (SQL, all before the match date).
// Plan v4: a line chart of the points (app/viz, from the SQL rows) first; the match table is behind Details.
import { useEffect, useRef } from 'react'
import { Link } from 'react-router-dom'
import { useApi } from '../lib/api'
import { DASH } from '../lib/format'
import { ErrorBox, Loading } from '../components/ui'
import Chart from '../charts/Chart'
import { Badge, Details } from '../ui'
import { askLink } from './api'
import type { Last10, Last10Match } from './types'
import { RoleBadge, dayDate, pts } from './ui'

function bat(m: Last10Match): string {
  if (m.bat_balls === 0 && m.bat_runs === 0 && m.outs === 0) return DASH
  return `${m.bat_runs}${m.outs ? '' : '*'} (${m.bat_balls})`
}

function bowl(m: Last10Match): string {
  if (m.bowl_balls === 0) return DASH
  return `${m.wkts}/${m.bowl_runs} (${Math.floor(m.bowl_balls / 6)}.${m.bowl_balls % 6})`
}

function field(m: Last10Match): string {
  const parts: string[] = []
  if (m.catches) parts.push(`${m.catches} ct`)
  if (m.stumpings) parts.push(`${m.stumpings} st`)
  const ro = m.ro_direct + m.ro_other
  if (ro) parts.push(`${ro} ro`)
  return parts.join(', ') || DASH
}

export function Last10Panel({
  fixtureId,
  playerId,
  signedIn,
  roleRule,
  onClose,
}: {
  fixtureId: number
  playerId: number
  signedIn: boolean
  roleRule: string
  onClose: () => void
}) {
  const { data, error, loading } = useApi<Last10>(`/api/fantasy/player/${playerId}?fixture_id=${fixtureId}`)
  const closeRef = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    closeRef.current?.focus()
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  const th = 'label px-2 py-2.5 text-left text-[11px] text-muted'
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 lg:items-center lg:p-6" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="last10-title"
        onClick={(e) => e.stopPropagation()}
        className="max-h-[88vh] w-full overflow-y-auto rounded-t-[16px] border border-line bg-card p-[18px] text-fg shadow-[var(--shadow-card)] lg:max-w-[860px] lg:rounded-hero lg:p-6"
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <p className="label text-[11px] text-accent-text">Last 10 matches</p>
            <h2 id="last10-title" className="display mt-1 text-[34px] uppercase lg:text-[44px]">
              {data?.player.name ?? 'Player'}
            </h2>
            {data && (
              <p className="text-sm text-muted">
                {data.player.team} · <RoleBadge role={data.player.role} rule={roleRule} /> · projected {pts(data.player.projection)} v{' '}
                {data.opponent}
              </p>
            )}
          </div>
          <button ref={closeRef} onClick={onClose} className="btn btn-secondary min-h-11 shrink-0 px-4 text-sm">
            Close
          </button>
        </div>
        {loading && <Loading />}
        {error && <ErrorBox message={error} />}
        {data && (
          <>
            {data.note && <p className="mt-3 text-sm text-warn">{data.note}</p>}
            {data.matches.length === 0 ? (
              <p className="mt-4 text-sm text-muted">No match for this player in our data before {dayDate(data.as_of)}.</p>
            ) : (
              <>
              {data.matches.length < 6 && <p className="mt-3"><Badge tone="low">Low sample: {data.matches.length} matches</Badge></p>}
              {data.charts?.last10 && <Chart spec={data.charts.last10} className="mt-3" />}
              <Details summary="Match by match" count={data.matches.length} open={!data.charts?.last10}>
              <div className="scroll-x -mx-4 lg:mx-0">
                <table className="w-full min-w-[640px] border-collapse text-[14px]">
                  <thead className="border-b border-line">
                    <tr>
                      <th className={`${th} pl-4 lg:pl-2`}>Date</th>
                      <th className={th}>Match</th>
                      <th className={th}>Role</th>
                      <th className={th}>Bat</th>
                      <th className={th}>Bowl</th>
                      <th className={th}>Field</th>
                      <th className={`${th} text-right`}>Points</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.matches.map((m) => (
                      <tr key={m.match_id} className="border-t border-line">
                        <td className="py-2.5 pr-2 pl-4 text-[13px] whitespace-nowrap tabular-nums lg:pl-2">{m.match_date}</td>
                        <td className="px-2 text-xs">
                          <span className="label text-[10px] text-accent-text">{m.competition ?? ''}</span> v {m.opponent ?? DASH}
                        </td>
                        <td className="px-2">
                          <RoleBadge role={m.role} />
                        </td>
                        <td className="px-2 text-[13px] whitespace-nowrap tabular-nums">{bat(m)}</td>
                        <td className="px-2 text-[13px] whitespace-nowrap tabular-nums">{bowl(m)}</td>
                        <td className="px-2 text-xs">{field(m)}</td>
                        <td className="px-2 text-right font-bold tabular-nums">{m.total}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              </Details>
              </>
            )}
            <p className="mt-3 text-xs text-muted">
              All T20 matches in our data before {dayDate(data.as_of)}. Bat = runs (balls), * = not out. Bowl = wickets/runs (overs).
              The projection is the average of these totals.
            </p>
            {signedIn && data.player.player_id !== null && (
              <Link
                to={askLink(data.player.name, data.opponent)}
                className="btn mt-4 bg-blue text-white hover:bg-[#1d46d6]"
              >
                Ask about this
              </Link>
            )}
          </>
        )}
      </div>
    </div>
  )
}
