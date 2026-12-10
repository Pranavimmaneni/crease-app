// Number formatting. A missing value shows as a dash (docs/CRICKET_RULES.md: average with 0 outs).
export const DASH = '–'

export function num(value: number | null | undefined, places = 0): string {
  if (value === null || value === undefined || Number.isNaN(value)) return DASH
  return value.toLocaleString('en-US', { minimumFractionDigits: places, maximumFractionDigits: places })
}

export const sr = (v: number | null | undefined) => num(v, 1)
export const econ = (v: number | null | undefined) => num(v, 2)
export const pct = (v: number | null | undefined) => (v === null || v === undefined ? DASH : `${num(v, 0)}%`)

export function seasons(first?: number | null, last?: number | null): string {
  if (!first) return ''
  return first === last ? String(first) : `${first}–${last}`
}

export function shortDate(iso: string): string {
  return new Date(`${iso}T00:00:00`).toLocaleDateString('en-GB', { month: 'short', year: 'numeric' })
}

/** Team initials for small labels: Kolkata Knight Riders gives KKR. One-word names keep 3 letters. */
const SHORT: Record<string, string> = {
  'Punjab Kings': 'PBKS',
  'Kings XI Punjab': 'KXIP',
  'Sunrisers Hyderabad': 'SRH',
  'Chennai Super Kings': 'CSK',
  'Mumbai Indians': 'MI',
  'Gujarat Titans': 'GT',
}

export function teamShort(name: string): string {
  if (SHORT[name]) return SHORT[name]
  const words = name.split(/\s+/).filter((w) => /^[A-Z]/.test(w))
  if (words.length < 2) return name.slice(0, 3).toUpperCase()
  return words.map((w) => w[0]).join('').toUpperCase()
}

export function plural(n: number, word: string): string {
  return `${num(n)} ${word}${n === 1 ? '' : 's'}`
}

export const HAND = { R: 'Right-hand bat', L: 'Left-hand bat' } as const

/** Date and time in New York, where the daily quota resets: "Oct 26, 3:05 PM". */
export function nyTime(iso: string): string {
  return new Date(iso).toLocaleString('en-US', {
    timeZone: 'America/New_York',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  })
}
