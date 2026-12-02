// The big figure, the sample label and the context line of a plan card. All numbers come from the item's
// evidence numbers (never parsed from the text), so they are the same numbers the text check uses.
import type { PlanItem } from './types'

const KINDS = ['right-arm pace', 'left-arm pace', 'off-spin', 'leg-spin', 'left-arm orthodox', 'left-arm wrist-spin', 'spin (other)']
const PHASES: Record<string, string> = { '1': 'powerplay', '2': 'middle overs', '3': 'death' }

const slug = (kind: string) => kind.trim().toLowerCase().replace(/ /g, '-')

export interface ParsedCell {
  /** bat (batter vs kind and phase), bowl (their bowler), own (my bowler), venue, form, xi, other */
  family: 'bat' | 'bowl' | 'own' | 'venue' | 'form' | 'other'
  playerId?: number
  kind?: string
  phase?: number
  ipl?: boolean
}

/** Read an evidence ID: bat:{pid}:{kind}:{phase}[:ipl], bowl:{pid}:{phase}, own:bowl:{pid}:{phase}, venue:*, form:{pid}. */
export function parseCell(id: string): ParsedCell {
  const p = id.split(':')
  if (p[0] === 'bat' && p.length >= 4) {
    const kind = KINDS.find((k) => slug(k) === p[2]) ?? p[2].replace(/-/g, ' ')
    return { family: 'bat', playerId: Number(p[1]), kind, phase: Number(p[3]), ipl: p[4] === 'ipl' }
  }
  if (p[0] === 'bowl' && p.length === 3) return { family: 'bowl', playerId: Number(p[1]), phase: Number(p[2]) }
  if (p[0] === 'own' && p[1] === 'bowl') return { family: 'own', playerId: Number(p[2]), phase: Number(p[3]) }
  if (p[0] === 'venue') return { family: 'venue' }
  if (p[0] === 'form') return { family: 'form', playerId: Number(p[1]) }
  return { family: 'other' }
}

export function phaseName(phase?: number): string {
  return phase ? (PHASES[String(phase)] ?? `phase ${phase}`) : ''
}

const has = (n: Record<string, number> | undefined, key: string) => n !== undefined && typeof n[key] === 'number'

export interface Figure {
  /** the big number (or call) */
  big: string
  /** small text after the big number */
  unit?: string
  /** the comparison line: "vs 143.7 expected" */
  vs?: string
  /** one more line from the same cells */
  extra?: string
}

/** e.g. "SR 116.9 vs 143.7 expected", "6.9 outs / 100 balls vs 4.9", "Econ 7.41 vs 8.97". */
export function figure(it: PlanItem): Figure | null {
  const n = it.evidence[0]?.numbers
  switch (it.type) {
    case 'weakness': {
      if (!has(n, 'sr_shrunk')) return has(n, 'balls') ? { big: String(n.balls), unit: 'balls in the window', vs: 'too few to read a weakness' } : null
      const outs = has(n, 'outs_per_100_shrunk') && has(n, 'expected_outs_per_100')
        ? `${n.outs_per_100_shrunk} outs / 100 balls vs ${n.expected_outs_per_100} expected`
        : undefined
      if (it.rule === 'out' && outs) {
        return { big: String(n.outs_per_100_shrunk), unit: 'outs / 100 balls', vs: `vs ${n.expected_outs_per_100} expected`, extra: `SR ${n.sr_shrunk} vs ${n.expected_sr} expected` }
      }
      return { big: `SR ${n.sr_shrunk}`, vs: `vs ${n.expected_sr} expected`, extra: it.rule === 'both' ? outs : undefined }
    }
    case 'threat':
      if (!has(n, 'economy')) return null
      return {
        big: `Econ ${n.economy}`,
        vs: has(n, 'expected_economy') ? `vs ${n.expected_economy} expected` : undefined,
        extra: has(n, 'wickets') ? `${n.wickets} wicket${n.wickets === 1 ? '' : 's'}` : undefined,
      }
    case 'phase':
      return { big: it.kinds?.length ? `Bowl ${it.kinds.join(' + ')}` : 'No pick' }
    case 'toss': {
      const t = it.evidence.find((e) => e.cell_id === 'venue:toss')?.numbers
      const d = it.evidence.find((e) => e.cell_id === 'venue:dew')?.numbers
      return {
        big: it.call === 'bowl' ? 'Bowl first' : 'Bat first',
        vs: has(t, 'results') && t!.results > 0 ? `Chasing side won ${t!.chase_wins} of ${t!.results}${has(t, 'chase_win_pct') ? ` (${t!.chase_win_pct}%)` : ''}` : 'No results here in the window',
        extra: has(d, 'night_matches') && d!.night_matches > 0 ? `Dew likely in ${d!.dew_likely_matches} of ${d!.night_matches} night matches` : undefined,
      }
    }
    case 'conditions': {
      const f = it.evidence.find((e) => e.cell_id === 'venue:first_inns')?.numbers
      if (!has(f, 'avg_first_innings')) return { big: 'No par', vs: 'no first innings here in the window' }
      return {
        big: String(f!.avg_first_innings),
        unit: 'par first innings',
        vs: [has(f, 'avg_pp') && `Powerplay ${f!.avg_pp}`, has(f, 'avg_death') && `death ${f!.avg_death}`].filter(Boolean).join(' · ') || undefined,
      }
    }
  }
  return null
}

/** "63 balls · IPL only", "504 balls · all T20", "57 results at this ground". */
export function sampleLabel(it: PlanItem): string {
  const first = it.evidence[0]
  if (!first) return ''
  const n = first.numbers
  const cell = parseCell(first.cell_id)
  if (it.type === 'phase') {
    const bat = it.evidence.filter((e) => parseCell(e.cell_id).family === 'bat')
    const balls = bat.reduce((s, e) => s + (e.numbers.balls ?? 0), 0)
    return `${balls} balls from ${bat.length} batter cell${bat.length === 1 ? '' : 's'} · all T20`
  }
  if (cell.family === 'bat') return `${n.balls ?? 0} balls · ${cell.ipl ? 'IPL only' : 'all T20'}`
  if (cell.family === 'bowl' || cell.family === 'own') return `${n.balls ?? 0} balls · all T20`
  if (first.cell_id === 'venue:toss') return has(n, 'results') ? `${n.results} results at this ground` : 'this ground'
  if (first.cell_id === 'venue:first_inns') {
    return has(n, 'innings') ? `${n.innings} first innings${has(n, 'window_seasons') ? ` · last ${n.window_seasons} seasons` : ''}` : 'this ground'
  }
  if (has(n, 'balls')) return `${n.balls} balls`
  return ''
}

/** The bowler kind and phase a batter or bowler card is about: "leg-spin · middle overs". */
export function contextLine(it: PlanItem): string {
  const cell = it.evidence[0] ? parseCell(it.evidence[0].cell_id) : null
  if (!cell) return ''
  if (cell.family === 'bat') return `${cell.kind} · ${phaseName(cell.phase)}`
  if (cell.family === 'bowl') return phaseName(cell.phase)
  return ''
}

/** A short name for one evidence number key. */
export const NUMBER_NAMES: Record<string, string> = {
  balls: 'balls',
  runs: 'runs',
  outs: 'outs',
  sr: 'SR (raw)',
  sr_shrunk: 'SR (shrunk)',
  expected_sr: 'expected SR',
  delta: 'shrunk SR minus expected',
  outs_per_100_shrunk: 'outs / 100 balls (shrunk)',
  expected_outs_per_100: 'expected outs / 100 balls',
  economy: 'economy',
  expected_economy: 'expected economy',
  wickets: 'wickets',
  results: 'results',
  chase_wins: 'chase wins',
  chase_win_pct: 'chase win %',
  night_matches: 'night matches',
  dew_likely_matches: 'dew likely',
  dew_likely_share: 'dew likely share',
  avg_first_innings: 'avg first innings',
  innings: 'innings',
  avg_pp: 'avg powerplay',
  avg_middle: 'avg middle overs',
  avg_death: 'avg death',
  window_seasons: 'seasons',
  avg_dew_gap_inn2_c: 'dew gap (°C)',
  bat_last10_sr: 'last 10 innings SR',
  bat_last10_innings: 'innings',
  bat_last10_balls: 'balls',
}
