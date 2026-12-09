// Pitch view: the 11 in rows by role. Tap a player for the "Last 10 matches" panel. In swap mode (the page's
// "Swap a player" button), a tap picks the player to take out.
import type { FantasyPlayer, FantasyTeam } from './types'
import { CaptainBadge, ROLE_ORDER, chipName, pts, short } from './ui'

export function Pitch({
  team,
  byId,
  scoreLabel,
  score,
  swapOut,
  swapping,
  onOpen,
  onSwap,
}: {
  team: FantasyTeam
  byId: Map<number, FantasyPlayer>
  scoreLabel: string
  score: (p: FantasyPlayer) => number | null
  swapOut: number | null
  swapping: boolean
  onOpen: (id: number) => void
  onSwap: (id: number) => void
}) {
  const players = team.player_ids.map((id) => byId.get(id)).filter((p): p is FantasyPlayer => !!p)
  return (
    // The field of mockup 10: green, radius 10, one oval line. "dark" keeps the chip text light in both themes.
    <section aria-label="Your team on the pitch" className="dark relative overflow-hidden rounded-card bg-green px-2.5 py-4 lg:p-6">
      <div aria-hidden="true" className="pointer-events-none absolute inset-x-[6%] inset-y-[8%] rounded-[50%] border-[1.5px] border-white/35" />
      <div className="relative flex flex-col gap-3 lg:gap-4">
        {ROLE_ORDER.map((role) => {
          const row = players.filter((p) => p.role === role).sort((a, b) => (score(b) ?? -1) - (score(a) ?? -1))
          if (!row.length) return null
          return (
            <div key={role}>
              <p className="label mb-1.5 text-center text-[10px] text-white">{role}</p>
              <ul className="flex flex-wrap justify-center gap-1.5 lg:gap-2">
                {row.map((p) => {
                  const id = p.player_id as number
                  const kind = id === team.captain ? 'C' : id === team.vice_captain ? 'VC' : null
                  const picked = swapOut === id
                  return (
                    <li key={id} className="w-[84px] sm:w-[104px]">
                      <button
                        onClick={() => (swapping ? onSwap(id) : onOpen(id))}
                        aria-pressed={swapping ? picked : undefined}
                        className={`flex min-h-11 w-full flex-col items-center rounded-tile px-1 pt-1.5 pb-2 text-center transition-transform active:scale-[.98] ${picked ? 'bg-volt text-ink' : 'bg-ink text-white hover:bg-[#1e222d]'} ${swapping && !picked ? 'outline-2 outline-offset-1 outline-dashed outline-volt' : ''}`}
                        aria-label={`${p.name}, ${p.team}, ${role}. ${scoreLabel} ${pts(score(p))}. ${swapping ? 'Take out' : 'Open last 10 matches'}`}
                      >
                        <span className="flex h-5 items-center gap-1">
                          {kind && <CaptainBadge kind={kind} />}
                          <span className={`text-[10px] font-semibold ${picked ? 'text-ink' : 'text-white/75'}`}>{short(p.team)}</span>
                        </span>
                        <span className="mt-0.5 w-full truncate text-[12px] font-bold sm:text-[13px]">{chipName(p.name)}</span>
                        <span className={`display mt-0.5 text-[19px] ${picked ? 'text-ink' : 'text-volt'}`}>{pts(score(p))}</span>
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
