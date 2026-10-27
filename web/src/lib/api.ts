// Small fetch helper and the shapes the API returns (see README "API (M2)").
import { useEffect, useState } from 'react'

export type Comp = 'T20I' | 'IPL' | 'SMAT' | 'BBL' | 'CPL' | 'VB'

export interface Filters {
  comp?: Comp
  from?: number
  to?: number
}

export function query(filters: Filters, extra: Record<string, string | number | undefined> = {}): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries({ ...filters, ...extra })) {
    if (value !== undefined && String(value) !== '') params.set(key, String(value))
  }
  const text = params.toString()
  return text ? `?${text}` : ''
}

// Stats only change when the data is reloaded, so each path is fetched once per visit.
const cache = new Map<string, Promise<unknown>>()

export function getJson<T>(path: string): Promise<T> {
  let request = cache.get(path)
  if (!request) {
    request = fetch(path, { headers: { Accept: 'application/json' } }).then((response) => {
      if (!response.ok) throw new Error(response.status === 404 ? 'Not found' : `Request failed (${response.status})`)
      return response.json()
    })
    request.catch(() => cache.delete(path))
    cache.set(path, request)
  }
  return request as Promise<T>
}

/** POST with the CSRF header the API requires. Never cached. */
export async function postJson<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'crease' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) throw new Error(`Request failed (${response.status})`)
  return response.json() as Promise<T>
}

export interface AskResult {
  question: string
  route: 'saved' | 'template' | 'model' | 'none'
  status: 'ok' | 'no_rows' | 'failed' | 'time_limit' | 'refused' | 'sign_in' | 'quota'
  query_id: number | null
  title: string
  sentence: string
  big_value: string | null
  big_label: string
  big_column: string | null
  compare_column: string | null
  compare_value: string | null
  compare_label: string
  columns: string[]
  rows: (string | number | null)[][]
  row_count: number
  sql: string | null
  ms: number
  message: string
  breakdown: {
    balls: number
    innings: number
    counts: { dot: number; ones_to_threes: number; four: number; six: number; out: number }
    sequence: string | null
  } | null
  quota_left: number | null
  model: string | null
}

export interface Loaded<T> {
  data?: T
  error?: string
  loading: boolean
}

/** Fetch a path and fetch again when it changes. A null path waits. */
export function useApi<T>(path: string | null): Loaded<T> {
  const [state, setState] = useState<Loaded<T>>({ loading: true })
  useEffect(() => {
    if (!path) return
    let live = true
    setState((s) => ({ ...s, loading: true, error: undefined }))
    getJson<T>(path)
      .then((data) => live && setState({ data, loading: false }))
      .catch((e: Error) => live && setState({ error: e.message, loading: false }))
    return () => {
      live = false
    }
  }, [path])
  return state
}

// ---------- shapes

export interface CompMeta {
  comp: Comp
  name: string
  first_season: number
  last_season: number
  matches: number
}

export interface Card {
  kind: 'form' | 'weak_spot' | 'bowler_edge' | 'venue'
  player_id: number
  player: string
  label: string | null
  value: number | null
  balls: number
  compare_label: string
  compare_value: number | null
  compare_balls: number
  bowler?: string
  venue?: string
  venue_id?: number
  outs?: number
}

export interface Featured {
  player_id: number
  full_name: string
  role: 'batter' | 'bowler'
  stat: 'SR' | 'ECON'
  value: number | null
  balls: number
}

export interface SearchPlayer {
  player_id: number
  full_name: string
  alias: string | null
  has_namesake: boolean
  main_team: string | null
  first_season: number | null
  last_season: number | null
  matches: number
}

export interface SearchResult {
  players: SearchPlayer[]
  teams: { team_id: number; name: string }[]
  venues: { venue_id: number; name: string; city: string | null; matches: number }[]
}

export interface Profile {
  player_id: number
  full_name: string
  batting_hand: 'R' | 'L' | null
  bowling_style: string | null
  bowling_group: string
  country: string | null
  matches: number
  first_season: number | null
  last_season: number | null
  balls_faced: number
  balls_bowled: number
}

export interface BatLine {
  balls: number
  runs: number
  outs: number
  fours: number
  sixes: number
  dots: number
  strike_rate: number | null
  average: number | null
  low_sample: boolean
}

export interface Innings {
  innings_id: number
  match_date: string
  opponent: string
  runs: number
  balls: number
  not_out: boolean
}

export interface Batting {
  summary: BatLine & { innings: number; not_outs: number; dot_percent: number | null }
  by_phase: (BatLine & { phase: number; name: string })[]
  by_group: (BatLine & { bowling_group: string })[]
  weakest_group: (BatLine & { bowling_group: string }) | null
  last_10_innings: BatLine & { innings: Innings[] }
}

export interface Point {
  x: number
  y: number
  zone: number | null
}

export interface Wagon {
  balls_with_location: number
  runs_with_location: number
  fours: Point[]
  sixes: Point[]
  zones: { zone: number | null; balls: number; runs: number }[]
}

export interface PitchCell {
  length: string
  length_label: string
  line: string
  line_label: string
  balls: number
  runs: number
  wickets: number
  strike_rate?: number | null
  economy?: number | null
  low_sample: boolean
}

export interface BatPitchMap {
  balls_with_location: number
  cells: PitchCell[]
  weakest_cell: PitchCell | null
}

export interface BowlPitchMap {
  balls_with_location: number
  cells: PitchCell[]
  wickets_by_length: { length: string; length_label: string; wickets: number; kinds: Record<string, number> }[]
}

export interface BowlLine {
  balls: number
  runs: number
  wickets: number
  dots: number
  economy: number | null
  average: number | null
  strike_rate: number | null
  dot_percent: number | null
  low_sample: boolean
}

export interface Bowling {
  summary: BowlLine
  by_phase: (BowlLine & { phase: number; name: string; share_of_balls: number | null })[]
  vs_hand: (BowlLine & { hand: 'R' | 'L' | 'U'; name: string })[]
}

export interface H2H {
  player_id: number
  full_name: string
  balls: number
  runs: number
  outs: number
  strike_rate: number | null
  balls_per_out: number | null
  low_sample: boolean
}

export interface GridCell {
  bowling_group: string
  phase: number
  phase_name: string
  balls: number
  runs: number
  outs: number
  strike_rate: number | null
  low_sample: boolean
}

export interface Matchups {
  overall: { balls: number; runs: number; outs: number; strike_rate: number | null }
  grid: GridCell[]
  weakest_cell: GridCell | null
  weakest_group: (BatLine & { bowling_group: string }) | null
  unknown_style_balls: number
  head_to_head: H2H[]
}

export interface VenueListItem {
  venue_id: number
  name: string
  city: string | null
  country: string | null
  matches: number
  first_season: number
  last_season: number
}

export interface Headline {
  matches: number
  results: number
  chase_wins: number
  chase_win_percent: number | null
  first_inns_average: number | null
  first_inns_count: number
  pace_wickets: number
  spin_wickets: number
  unknown_style_wickets: number
  pace_wicket_percent: number | null
}

export interface FasterSlower {
  player_id: number
  full_name: string
  balls: number
  strike_rate: number
  strike_rate_elsewhere: number
  balls_elsewhere: number
  gap: number
}

export interface Venue {
  venue_id: number
  name: string
  city: string | null
  country: string | null
  competitions: { comp: Comp; matches: number }[]
  headline: Headline
  league: Headline
  first_innings_by_season: { season: number; matches: number; first_inns_count: number; average: number | null }[]
  run_rate_by_phase: {
    phase: number
    name: string
    bat_first: { runs: number; balls: number; run_rate: number | null }
    chasing: { runs: number; balls: number; run_rate: number | null }
  }[]
  min_balls: number
  score_faster: FasterSlower[]
  slow_down: FasterSlower[]
}
