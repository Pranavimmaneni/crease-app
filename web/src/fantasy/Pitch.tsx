// Pitch view: the 11 in rows by role. Tap a name for the "Last 10 matches" panel; "Swap" starts a swap.
import type { FantasyPlayer, FantasyTeam } from './types'
import { CaptainBadge, ROLE_ORDER, chipName, pts, short } from './ui'

export function Pitch({
  team,
  byId,
  scoreLabel,
  score,
  swapOut,
  onOpen,
  onSwap,
}: {
  team: FantasyTeam
  byId: Map<number, FantasyPlayer>
  scoreLabel: string
  score: (p: FantasyPlayer) => number | null
  swapOut: number | null
  onOpen: (id: number) => void
  onSwap: (id: number) => void
}) {
  const players = team.player_ids.map((id) => byId.get(id)).filter((p): p is FantasyPlayer => !!p)
  return (
    <section aria-label="Your team on the pitch" className="relative overflow-hidden bg-green px-2 py-4 sm:px-6">
      <div aria-hidden="true" className="pointer-events-none absolute inset-3 rounded-[50%] border-2 border-white/25" />
      <div aria-hidden="true" className="pointer-events-none absolute top-1/2 left-1/2 h-24 w-6 -translate-x-1/2 -translate-y-1/2 bg-[#c9b27c]/60" />
      <div className="relative flex flex-col gap-4">
        {ROLE_ORDER.map((role) => {
          const row = players.filter((p) => p.role === role).sort((a, b) => (score(b) ?? -1) - (score(a) ?? -1))
          if (!row.length) return null
          return (
            <div key={role}>
              <p className="label mb-1 text-center text-[10px] text-white/80">
                {role} · {row.length}
              </p>
              <ul className="flex flex-wrap justify-center gap-2">
                {row.map((p) => {
                  const id = p.player_id as number
                  const kind = id === team.captain ? 'C' : id === team.vice_captain ? 'VC' : null
                  const picked = swapOut === id
                  return (
                    <li key={id} className={`w-[84px] sm:w-[110px] ${picked ? 'outline-3 outline-volt' : ''}`}>
                      <button
                        onClick={() => onOpen(id)}
                        className="flex w-full flex-col items-center bg-ink/85 px-1 pt-1.5 pb-1 text-center hover:bg-ink"
                        aria-label={`${p.name}, ${p.team}, ${role}. ${scoreLabel} ${pts(score(p))}. Open last 10 matches`}
                      >
                        <span className="flex h-5 items-center gap-1">
                          {kind && <CaptainBadge kind={kind} />}
                          <span className="label text-[9px] text-muted">{short(p.team)}</span>
                        </span>
                        <span className="mt-0.5 w-full truncate text-[12px] font-semibold sm:text-[13px]">{chipName(p.name)}</span>
                        <span className="display text-[18px] text-volt">{pts(score(p))}</span>
                      </button>
                      <button
                        onClick={() => onSwap(id)}
                        aria-pressed={picked}
                        className={`label h-8 w-full text-[10px] ${picked ? 'bg-volt text-ink' : 'bg-surface text-paper hover:text-volt'}`}
                      >
                        {picked ? 'Pick who comes in' : 'Swap'}
                      </button>
                    </li>
                  )
                })}
              </ul>
            </div>
          )
        })}
      </div>
    </section>
  )
}
