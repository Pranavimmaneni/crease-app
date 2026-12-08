// Shapes of /api/fantasy/* (api/app/fantasy/pool.py). Every number comes from SQL on the server.
import type { ChartSpec } from '../charts/chartData'

export type Role = 'WK' | 'BAT' | 'AR' | 'BOWL'
export type Side = 'team1' | 'team2'

export interface FantasyPlayer {
  player_id: number | null
  name: string
  side: Side
  team: string
  is_captain: boolean
  role: Role | null
  n_matches: number
  last_match_date: string | null
  last_competition: string | null
  last5: number[]
  projection: number | null
  floor: number | null
  ceiling: number | null
  gl_score: number | null
  label: string | null
  /** null = no confirmed XI yet for this fixture */
  in_confirmed_xi?: boolean | null
}

export interface FantasyTeam {
  player_ids: number[]
  captain: number | null
  vice_captain: number | null
  projected_points: number | null
  gl_points: number | null
  role_counts: Record<Role, number>
  side_counts: Record<Side, number>
  no_data_players: number[]
  same_as_h2h?: boolean
  differs_by?: number
  note?: string | null
}

export interface FantasyRules {
  version: string
  label: string
  role_limits: Record<Role, [number, number]>
  max_per_side: number
  max_per_side_allowed: number
  multipliers: { captain: number; vice_captain: number }
  projection: string
  role_rule: string
}

export interface FantasyFixture {
  fixture_id: number
  league: string
  competition_id: number
  season_key: string
  match_date: string
  local_start_time: string | null
  match_no: string | null
  team1_name: string
  team2_name: string
  venue_name: string | null
  venue_id: number | null
  source_url: string | null
}

/** Chart specs made by the API (app/viz) from SQL rows. null = the chart check failed: show no chart. */
export type Charts<K extends string> = Partial<Record<K, ChartSpec | null>>

export interface FantasyDefault {
  fixture: FantasyFixture
  start: { ground_time: string | null; ground_tz: string | null; utc: string | null }
  venue: {
    venue_id: number
    name: string
    city: string | null
    matches_before: { competition: string; matches: number }[]
    note: string | null
  } | null
  as_of: string
  data_to: string | null
  data_version: string
  rules: FantasyRules
  players: FantasyPlayer[]
  h2h: FantasyTeam | null
  gl: FantasyTeam | null
  notes: string[]
  texts: { credits: string; disclaimer: string; squads: string }
  confirmed: { set_at: string; team1: number[]; team2: number[]; badge: string; note: string } | null
  charts?: Charts<'h2h' | 'gl'>
}

export interface SwapResult {
  fixture_id: number
  swapped: { out: number; in: number }
  team: FantasyTeam
  notes: string[]
  charts?: Charts<'xi'>
}

export interface Last10Match {
  match_id: number
  match_date: string
  competition: string | null
  team: string | null
  opponent: string | null
  venue: string | null
  role: Role
  bat_runs: number
  bat_balls: number
  bat_fours: number
  bat_sixes: number
  outs: number
  bowl_balls: number
  bowl_runs: number
  wkts: number
  maidens: number
  catches: number
  stumpings: number
  ro_direct: number
  ro_other: number
  total: number
}

export interface Last10 {
  fixture_id: number
  as_of: string
  player: FantasyPlayer
  opponent: string
  matches: Last10Match[]
  n_shown: number
  note: string | null
  charts?: Charts<'last10'>
}

export interface IndiaPool {
  as_of: string
  window: string
  note: string
  players: (FantasyPlayer & { t20i_last_12_months: number; last_t20i: string })[]
}

export interface BacktestStats {
  mean: number
  median: number
}

export interface Backtest {
  season: string
  status: 'ok' | 'too_few'
  n_used: number
  floor: number
  method: string
  note: string
  data_version: string
  charts?: Charts<'backtest'>
  summary: {
    ours: BacktestStats
    hindsight: BacktestStats
    career_xi: BacktestStats
    ours_pct_of_best: BacktestStats
    career_pct_of_best: BacktestStats
    ours_beat_career: number
    career_beat_ours: number
    ties: number
  } | null
  matches: {
    match_id: number
    match_date: string
    team1: string
    team2: string
    usable: boolean
    ours_points: number | null
    hindsight_points: number | null
    career_xi_points: number | null
    ours_pct_of_best: number | null
  }[]
}
