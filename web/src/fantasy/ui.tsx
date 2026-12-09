// Small fantasy pieces: role badge, C/VC badge, number cells.
import type { Role } from './types'
import { DASH, num, teamShort } from '../lib/format'

const ROLE_BG: Record<Role, string> = {
  WK: 'bg-purple text-white',
  BAT: 'bg-blue text-white',
  AR: 'bg-green text-white',
  BOWL: 'bg-[#c2500f] text-white', // spec v2 mockup 10: burnt orange, white text passes 4.5:1
}

export const ROLE_ORDER: Role[] = ['WK', 'BAT', 'AR', 'BOWL']

export function RoleBadge({ role, rule }: { role: Role | null; rule?: string }) {
  if (!role) return <span className="text-xs text-muted">{DASH}</span>
  return (
    <span title={rule} className={`inline-block rounded-cell px-[7px] py-0.5 text-[10px] font-extrabold ${ROLE_BG[role]}`}>
      {role}
    </span>
  )
}

export function CaptainBadge({ kind }: { kind: 'C' | 'VC' }) {
  return (
    <span
      aria-label={kind === 'C' ? 'Captain' : 'Vice-captain'}
      className={`inline-flex h-5 min-w-5 items-center justify-center rounded-[4px] px-1 text-[10px] font-extrabold ${kind === 'C' ? 'bg-volt text-ink' : 'bg-paper text-ink'}`}
    >
      {kind}
    </span>
  )
}

/** "2026-12-04" gives "4 Dec 2026". */
export function dayDate(iso: string): string {
  return new Date(`${iso.slice(0, 10)}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
}

export const pts = (v: number | null | undefined) => num(v, 1)

export function short(team: string): string {
  return teamShort(team)
}

/** "2026-12-04" gives "4 Dec" (badges; the year is in the title). */
export function dayMonth(iso: string): string {
  return new Date(`${iso.slice(0, 10)}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
}

/** "Mitchell Marsh" gives "M Marsh" for the small pitch chips. One-word names stay. */
export function chipName(name: string): string {
  const parts = name.trim().split(/\s+/)
  if (parts.length < 2) return name
  return `${parts[0][0]} ${parts.slice(1).join(' ')}`
}
