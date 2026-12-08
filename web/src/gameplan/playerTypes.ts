import type { ChartSpec } from '../charts/chartData'
// Player plan stream types (POST /api/gameplan/player; api/app/gameplan/player_plan.py, reports.py,
// player_writer.py). The stream sends `pack` first (sections 1-5, 7, 8, 9 from SQL and the text index, about 1 s),
// then `plan` (section 6: one model call, checked by code; null when the model is off or fails).
import type { PastReports } from './types'

/** A count line. sr is null under 30 balls: the page then shows counts only. */
export interface CountLine {
  evidence_id?: string
  balls: number
  runs: number
  outs: number
  sr: number | null
  low_sample: boolean
  /** W-28: H 120+ balls, M 60-119, L 30-59, 'counts only' under 30 */
  sample?: 'H' | 'M' | 'L' | 'counts only'
}

export interface Snapshot {
  name: string | null
  batting_hand: 'L' | 'R' | null
  role: string | null
  usual_position: number | null
  innings_with_position: number
  window: { from: string; to_before: string }
  total: CountLine & { average: number | null; matches: number }
  by_competition: (CountLine & {
    competition: string
    matches: number
    last_match: string
  })[]
  last_12_months: CountLine & { from: string }
  by_phase: (CountLine & { phase: number; phase_name: string })[]
  first_10_balls: {
    balls: number
    runs: number
    sr: number | null
    outs: number
    innings: number
    note: string
  }
  boundary_dot: {
    balls: number
    fours: number
    sixes: number
    dots: number
    boundary_pct: number | null
    dot_pct: number | null
  }
  t20i_opponents: {
    team_id: number
    team: string
    member_status: string | null
    associate: boolean
    balls: number
    matches: number
  }[]
}

export interface MatchupPhase {
  phase: number
  phase_name: string
  all: CountLine & {
    expected_sr?: number | null
    sr_shrunk?: number | null
    delta?: number | null
  }
  t20i: CountLine
  ipl: CountLine
  /** W-28; absent on an older API */
  last_12m?: CountLine
}

export interface Matchups {
  rows: {
    kind: string
    in_split: boolean
    phases: MatchupPhase[]
    total: CountLine
    total_12m?: CountLine
  }[]
  columns?: { all: string; t20i: string; ipl: string; last_12m: string }
  kind_known_pct: number | null
  unknown_kind_balls: number
  note: string
}

export interface Dismissal {
  evidence_id: string
  date: string
  competition: string
  opponent: string | null
  how: string
  bowler: string | null
  bowler_kind: string | null
  phase: number
  phase_name: string
  over: number
  ball_no_in_innings: number | null
  length: string | null
  line: string | null
}

export interface Dismissals {
  outs: number
  items: Dismissal[]
  by_how: Record<string, number>
  by_kind: Record<string, number>
  in_first_10_balls: number
  patterns: {
    kind: string
    phase: number
    phase_name: string
    outs: number
    of: number
    text: string
  }[]
  note: string
}

export interface ZoneSide {
  balls: number
  runs: number
  zones: {
    zone: number
    name: string
    balls: number
    runs: number
    sixes: number
    run_share_pct: number | null
  }[]
  top_zone: string | null
  label: string
}

export interface LengthRow {
  balls: number
  runs: number
  dots: number
  sr: number | null
  low_sample: boolean
  length?: string
  line?: string
}

export interface Zones {
  balls_faced: number
  balls_with_wagon: number
  pace: ZoneSide
  spin: ZoneSide
  six_zones: { zone: string; sixes: number }[]
  by_length: { balls: number; rows: LengthRow[]; label: string }
  by_line: { balls: number; rows: LengthRow[]; label: string }
}

export interface OptionBowler {
  player_id: number
  name: string | null
  kind: string | null
  balls: number
  wickets: number
  economy: number | null
  v_hand: {
    hand: string | null
    balls: number
    wickets: number
    economy: number | null
  } | null
  powerplay: {
    balls: number
    wickets: number
    economy: number | null
    expected_economy: number | null
  } | null
  v_target: { balls: number; runs: number; outs: number; window: string }
}

export interface Options5 {
  status: string
  team?: string | null
  squad_size: number
  mapped?: number
  bowlers: OptionBowler[]
  no_bowling?: {
    player_id: number
    name: string | null
    v_target: OptionBowler['v_target']
  }[]
  /** squad names with no player in our data */
  no_data: string[]
  note: string | null
}

export interface Par {
  label: string
  innings: number
  average: number | null
  competitions: Record<string, number>
  window_from?: string | null
  /** W-28: earlier innings left out before a gap of more than 3 years */
  gap_note?: string
}

export interface Venue7 {
  name: string | null
  city: string | null
  country: string | null
  par_t20i: Par
  par_recent: Par
  chase: { results: number; chase_wins: number; window_from: string }
  pace_spin: {
    window_from: string
    pace: { balls: number; wickets: number; economy: number | null }
    spin: { balls: number; wickets: number; economy: number | null }
  }
  boundary: {
    straight_m: number | null
    square_m: number | null
    basis: string | null
  }
  past_reports: PastReports & { note?: string }
  dew: {
    label: string
    night_matches: number
    dew_likely: number
    window_from: string
  }
}

export interface ReportItem {
  headline: string
  kind: 'report' | 'preview' | string
  date: string
  competition: string | null
  url: string
  source: string
  why: string[]
}

export interface Reports9 {
  status: 'found' | 'none' | 'no_index'
  label: string
  source: string
  items: ReportItem[]
  background: ReportItem[]
  background_label?: string | null
  /** at most 1 quote of 14 words or fewer, checked by code against the story text */
  quote: {
    text: string
    words: number
    url: string
    source: string
    headline: string
  } | null
}

export interface PlayerPack {
  target_id: number
  opponent: string | null
  as_of: string
  data_to: string | null
  his_last_ball: string | null
  window: { from: string; to_before: string; seasons_back: number }
  sections: {
    '1_snapshot': Snapshot
    '2_matchups': Matchups
    '3_dismissals': Dismissals
    '4_zones': Zones
    '5_options': Options5
    '7_venue': Venue7
    '8_unknown': {
      items: string[]
      data_to: string | null
      gap_days: number | null
      location_balls: number
    }
    /** W-61; absent on an older API */
    '9_reports'?: Reports9
  }
  rules: { low_sample_balls: number }
}

export interface FieldTemplate {
  evidence_id: string
  label: string
  plan_name: string
  bowler_group: string
  batter_hand: string
  phase: number
  line: string
  length: string
  positions: string
}

export interface PackEvent {
  stage: 'pack'
  query_id: number | null
  quota_left: number | null
  player: string
  opponent: string
  venue: string
  date: string
  /** true when the model will try to write section 6 */
  model: boolean
  competition: string
  pack: PlayerPack
  field_templates: FieldTemplate[]
  /** A-2 (plan v4): chart specs made by code from the pack (api/app/gameplan/plan_charts.py) */
  charts?: { charts: PackChart[]; more: PackChart[] }
}

export interface PackChart {
  id: string
  title: string
  spec: ChartSpec
}

export type Section6Type = 'plan_a' | 'plan_b' | 'first_over' | 'field' | 'death'

export interface Section6Item {
  type: Section6Type
  text: string
  text_source: 'model'
  evidence: { cell_id: string; numbers: Record<string, number> }[]
  bowler_id?: number
}

export interface Section6 {
  writer: 'model'
  summary: { text: string; evidence: Section6Item['evidence'] } | null
  items: Section6Item[]
  missing: Section6Type[]
  note?: string
}

export interface PlayerPlanEvent {
  stage: 'plan'
  section6: Section6 | null
  model_used: boolean
  counted: boolean
  cached?: boolean
  reason: string | null
  message: string | null
  ms: number
}

export interface PlayerErrorEvent {
  stage: 'error'
  message: string
  reason?: string
}

export type PlayerStreamEvent = PackEvent | PlayerPlanEvent | PlayerErrorEvent | { stage: 'writing' | 'wait' }

export interface PlayerPlanRequest {
  player_id: string
  player_name: string
  opponent: string
  venue: string
  date: string
}
