// Game plan stream types (api/app/routers/gameplan.py) and the NDJSON reader.
// The stream sends `inputs` first (about 1 s), then `plan`. An `error` event comes only when the data cannot be read.

// A batter cell: shrunk strike rate against the expected rate for the same competition, season, bowler kind and
// phase. The data view sends only cells below expected in `weakest`.
export interface Cell {
  evidence_id: string
  scope: 'all' | 'ipl'
  kind: string
  phase: number
  phase_name: string
  balls: number
  sr: number
  sr_shrunk: number
  expected_sr: number
  delta: number
  below_expected: boolean
  outs_per_100: number
  expected_outs_per_100: number
  low_sample: boolean
}

export interface PhaseLine {
  evidence_id: string
  phase: number
  phase_name: string
  kind: string
  balls: number
  wickets: number
  economy: number
  expected_economy: number | null
  low_sample: boolean
}

export interface DataBatter {
  player_id: number
  name: string | null
  usual_position: number | null
  balls: number
  runs?: number
  outs?: number
  sr?: number
  weakest: Cell[]
}

export interface DataBowler {
  player_id: number
  name: string | null
  bowl_kind: string | null
  balls: number
  wickets: number
  economy: number
  by_phase: PhaseLine[]
}

export interface PastReports {
  label: string
  icc_ratings: { date: string; format: string; pitch: string | null; outfield: string | null }[]
  pitch_tags: { date: string; type: string; tag: string | null }[]
}

export interface DataView {
  batters: DataBatter[]
  bowlers: DataBowler[]
  own_bowlers?: { player_id: number; name: string | null; bowl_kind: string | null; balls: number; economy: number }[]
  venue: {
    name: string
    city: string | null
    window: { from: string; seasons: number; innings: number; widened: boolean }
    first_innings: { innings: number; avg_first_innings: number | null; avg_pp: number | null; avg_middle: number | null; avg_death: number | null }
    toss_chase: { results: number; chase_wins: number; chose_field: number; toss_winner_won: number }
    dew_night: { night_matches: number; dew_likely_matches: number; dew_chase_wins: number; note: string; basis: string | null } | null
    past_reports?: PastReports
  }
  bench: string[]
  xi_label: string | null
  squad_source?: string | null
}

export interface InputsEvent {
  stage: 'inputs'
  opponent: string
  venue: string
  date: string
  own_team: string | null
  /** true when the model will try to write the plan (it then takes 30-90 s) */
  model?: boolean
  /** true when the model first asks its own questions through Ask (1.5-4 minutes) */
  analyst?: boolean
  quota_left: number | null
  likely_xi: string[]
  window: { from: string; to_before: string }
  ms: number
  data: DataView
}

export type ItemType = 'weakness' | 'threat' | 'phase' | 'toss' | 'conditions'

// One plan item (api/app/gameplan/agent.py or rules_plan.py). Every number in `text` is one of the item's evidence
// numbers. text_source 'model': the model wrote the item; 'rules': code wrote it.
export interface PlanItem {
  id: string
  type: ItemType
  player_id?: number
  text: string
  text_source: 'rules' | 'model'
  /** a cell, or an answer the AI got from Ask (cell_id A1, A2 ...; then question and answer are set) */
  evidence: { cell_id: string; numbers: Record<string, number>; question?: string; answer?: string | null }[]
  low_sample: boolean
  // extra fields the rules add
  rule?: 'slow' | 'out' | 'both'
  no_clear_weakness?: boolean
  call?: 'bat' | 'bowl'
  phase?: number
  kinds?: string[]
}

export interface Plan {
  items: PlanItem[]
  source: 'rules' | 'model' | 'mixed'
  /** the model's plan in brief (model plans only) */
  summary?: { text: string; evidence: PlanItem['evidence'] } | null
  /** 'model' when the model wrote the plan; absent on the rules plan */
  writer?: 'model'
  questions?: Question[]
  xi_label: string | null
  top_order?: number[]
}

export interface PlanEvent {
  stage: 'plan'
  plan: Plan
  model_used: boolean
  counted: boolean
  reason: string | null
  message: string | null
  ms: number
  questions?: Question[]
}

/** A question the AI asked through Ask (analyst mode) and its answer. */
export interface Question {
  id?: string
  question: string
  status?: 'answered' | 'no_rows' | 'refused' | 'failed'
  text?: string | null
  coverage_note?: string | null
  source?: string
}

export interface AskEvent {
  stage: 'ask'
  question: string
}

export interface AnswerEvent {
  stage: 'answer'
  id: string
  question: string
  status: Question['status']
  text: string
  source?: string
}

/** 'checking': code checks a submitted plan; 'wait': a heartbeat while the model thinks. */
export interface ProgressEvent {
  stage: 'checking' | 'wait'
}

export interface ErrorEvent {
  stage: 'error'
  message: string
  reason?: string
  counted?: boolean
}

export type StreamEvent = InputsEvent | PlanEvent | ErrorEvent | AskEvent | AnswerEvent | ProgressEvent

export interface Fixture {
  fixture_id: number
  league: string
  date: string
  start: string | null
  team1_id: number
  team2_id: number
  team1: string
  team2: string
  venue_id: number
  venue: string
  city: string | null
}

export interface Options {
  teams: { team_id: number; name: string; group?: 'IPL' | 'T20I' }[]
  venues: { venue_id: number; name: string; city: string | null; ipl_matches: number | null; last_ipl_date: string | null }[]
  fixtures?: Fixture[]
  squads: { season: number; retained_only: boolean }[]
  last_ipl_date: string | null
  note?: string
}

export interface PlanRequest {
  own_team: string
  opponent: string
  venue: string
  date: string
}

export async function* readStream(response: Response): AsyncGenerator<StreamEvent> {
  const reader = response.body!.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    buffer += decoder.decode(value ?? new Uint8Array(), { stream: !done })
    let nl
    while ((nl = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, nl).trim()
      buffer = buffer.slice(nl + 1)
      if (line) yield JSON.parse(line) as StreamEvent
    }
    if (done) break
  }
}
