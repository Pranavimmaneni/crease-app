// Every squad row (also "no data" rows). In swap mode, players not in the team get a "Bring in" button.
import type { FantasyPlayer } from './types'
import { DASH } from '../lib/format'
import { RoleBadge, dayDate, pts, short } from './ui'

export function PoolTable({
  players,
  inTeam,
  roleRule,
  swapping,
  busy,
  onOpen,
  onBringIn,
}: {
  players: FantasyPlayer[]
  inTeam: Set<number>
  roleRule: string
  swapping: boolean
  busy: boolean
  onOpen: (id: number) => void
  onBringIn: (id: number) => void
}) {
  const rows = [...players].sort(
    (a, b) => Number(b.projection !== null) - Number(a.projection !== null) || (b.projection ?? 0) - (a.projection ?? 0) || a.name.localeCompare(b.name),
  )
  const th = 'label px-2 py-2.5 text-left text-[11px] text-muted'
  return (
    <div className="scroll-x -mx-4 lg:mx-0">
      <table className="w-full min-w-[720px] border-collapse text-[14px]">
        <thead className="border-b border-line">
          <tr>
            <th className={`${th} pl-4 lg:pl-2`}>Player</th>
            <th className={th}>
              <span title={roleRule}>Role ⓘ</span>
            </th>
            <th className={th}>Last 5 (newest first)</th>
            <th className={`${th} text-right`}>Projected</th>
            <th className={`${th} text-right`}>Floor–ceiling</th>
            <th className={`${th} text-right`}>GL score</th>
            <th className={th}>Last T20</th>
            <th className={th}>
              <span className="sr-only">Action</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((p, i) => {
            const id = p.player_id
            const picked = id !== null && inTeam.has(id)
            return (
              <tr key={id ?? `none-${i}`} className={`border-t border-line ${picked ? 'bg-soft' : ''}`}>
                <td className="py-2.5 pr-2 pl-4 lg:pl-2">
                  {id !== null ? (
                    <button onClick={() => onOpen(id)} className="min-h-11 text-left font-bold underline-offset-2 hover:underline">
                      {p.name}
                    </button>
                  ) : (
                    <span className="font-bold">{p.name}</span>
                  )}
                  <span className="ml-2 text-xs text-muted">{short(p.team)}</span>
                  {picked && <span className="label ml-2 text-[10px] text-volt">In team</span>}
                  {p.in_confirmed_xi === true && <span className="label ml-2 text-[10px] text-green">In XI</span>}
                  {p.in_confirmed_xi === false && <span className="label ml-2 text-[10px] text-muted">Not in XI</span>}
                  {p.label && <p className="text-xs text-orange">{p.label}</p>}
                </td>
                <td className="px-2">
                  <RoleBadge role={p.role} rule={roleRule} />
                </td>
                <td className="px-2 text-[13px] whitespace-nowrap tabular-nums">{p.last5.length ? p.last5.join(' · ') : DASH}</td>
                <td className="px-2 text-right font-bold tabular-nums">{pts(p.projection)}</td>
                <td className="px-2 text-right text-[13px] whitespace-nowrap text-muted tabular-nums">
                  {p.floor === null ? DASH : `${pts(p.floor)}–${pts(p.ceiling)}`}
                </td>
                <td className="px-2 text-right text-[13px] tabular-nums">{pts(p.gl_score)}</td>
                <td className="px-2 text-xs whitespace-nowrap text-muted">
                  {p.last_match_date ? `${dayDate(p.last_match_date)} · ${p.last_competition ?? ''}` : DASH}
                </td>
                <td className="px-2">
                  {swapping && id !== null && !picked && p.in_confirmed_xi !== false && (
                    <button
                      disabled={busy}
                      onClick={() => onBringIn(id)}
                      className="btn btn-primary min-h-11 px-3 text-[13px] whitespace-nowrap"
                    >
                      Bring in
                    </button>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
