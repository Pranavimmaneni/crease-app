// Shapes for the Fixtures, About and Phase 3 admin routes (api/app/routers/info.py, admin_ops.py, auction.py).

// ---------- fixtures and about (guests too)

export interface Fixture {
  fixture_id: number
  league: string
  season_key: string | null
  match_date: string
  local_start_time: string | null
  match_no: number | string | null
  stage: string | null
  is_placeholder: boolean
  team1_name: string | null
  team2_name: string | null
  team1_id: number | null
  team2_id: number | null
  team_link_confidence: string | number | null
  venue_name: string | null
  venue_id: number | null
  page_venue_id?: number | null // the venue ID of the stat pages; none = no link
  venue_link_confidence: string | number | null
  source_url: string | null
  source: string | null
}

export interface FixtureLeague {
  league: string
  n: number
  first: string
  last: string
}

export interface FixturesResponse {
  today: string
  fixtures: Fixture[]
  leagues: FixtureLeague[]
  note: string
}

export interface AboutSource {
  name: string
  use: string
  licence: string
  url: string | null
}

export interface AboutResponse {
  sources: AboutSource[]
  limits: string[]
}

// ---------- admin: users and roles

export type UserRole = 'user' | 'analyst' | 'admin'
// Guests never use the model, so they have no quota.
export type QuotaRole = 'user' | 'analyst' | 'admin'

export interface AdminUser {
  user_id: number
  email: string
  role: UserRole
  created_at: string
  last_login_at: string | null
  model_questions_30d: number
}

export interface AdminUsersResponse {
  users: AdminUser[]
  analyst_role: boolean
}

export interface RoleChange {
  user_id: number
  email: string
  role: UserRole
}

// ---------- admin: settings and spend

/** Model questions a day for each role. null = no quota. */
export type QuotaMap = Record<QuotaRole, number | null>

export interface SettingValues {
  quota_ask: QuotaMap
  quota_game_plan: QuotaMap
  quota_auction_assistant: QuotaMap
  daily_cap_usd: number
  auction_require_review: boolean
  agent_gameplan_analyst: boolean
  agent_auction_assistant: boolean
  agent_auction_teams: boolean
}

export type SettingKey = keyof SettingValues

export interface AdminSettingsResponse {
  values: SettingValues
  defaults: SettingValues
  editable: boolean
  spend_today_usd: number
  timezone: string
  /** Spend and held money against the daily cap (plan v3 W-60). alert = 50% or more, or no spend table. */
  spend?: SpendStatus
}

export interface SpendStatus {
  spent_usd: number
  held_usd: number
  cap_usd: number
  share: number
  alert: boolean
  reason: string | null
}

/** One invite code (plan v3 W-24b). The list never has the code: it is shown once, when it is made. */
export interface InviteRow {
  invite_id: number
  name: string
  created_at: string
  used_at: string | null
  used_by_email: string | null
  revoked_at: string | null
  state: 'open' | 'used' | 'revoked'
}

export interface AdminInvitesResponse {
  invites: InviteRow[]
}

export interface InviteMade {
  invite_id: number
  code: string
}

export interface SpendDay {
  day: string
  calls: number
  usd: number
  input_tokens: number
  output_tokens: number
}

export interface SpendAgent {
  agent: string
  model: string | null
  calls: number
  usd: number
  p90_ms: number | null
}

export interface AdminSpendResponse {
  days: SpendDay[]
  by_agent: SpendAgent[]
}

// ---------- admin: coverage

export interface CoverageLayer {
  comp: string
  layer: string
  layer_group: string
  unit: string | null
  numerator: number | null
  denominator: number | null
  pct: number | null
}

export interface CoverageTables {
  layer: string
  tables: number
  rows: number | null
  private: number | null
  built_at_utc: string | null
}

export interface AdminCoverageResponse {
  layers: CoverageLayer[]
  tables: CoverageTables[]
  style_gap_players: number | null
  backend: string
}

// ---------- admin: evals

export interface EvalSuite {
  suite: string
  model: string | null
  cases: number
  passed: number
  last_run: string | null
}

export interface EvalRun {
  file: string
  title: string
  lines: string[]
}

export interface AdminEvalsResponse {
  suites: EvalSuite[]
  runs: EvalRun[]
}

// ---------- admin: auction

export interface AuctionPool {
  pool_version: number
  label: string
  source: string
  players: number
  is_active: boolean
  created_at: string | null
  /** false for the derived pool that lives only in the API's memory (before the migration). */
  stored: boolean
}

export interface PriceModelCard {
  model?: string
  target?: string
  train?: string
  test?: string
  features?: string[]
  mae_cr?: number | null
  median_ae_cr?: number | null
  spearman?: number | null
  band_coverage_p10_p90?: number | null
  baselines?: {
    last_price?: { n: number; mae_cr: number | null; model_mae_cr_same_rows: number | null }
    min_base_price?: { mae_cr: number | null }
  }
  assumptions?: string[]
}

export interface PlanGap {
  role: string
  priority: 'high' | 'medium' | string
  count: number
  overseas_ok: boolean
}

export interface PlanTarget {
  player_id: number | null
  name: string
  tier: number
  max_bid_cr: number
  reason: string
  basis?: string
}

export interface PlanHistory {
  seasons?: string
  buys?: number
  spend_cr?: number
  top_buy?: { name: string | null; season: number; cr: number }
  mean_top3_vs_league?: number | null
  indian_spend_share?: number | null
}

export interface TeamPlan {
  team: string
  source: string
  /** The reviewer's email once approved, else null. */
  reviewed_by: string | null
  reviewed_at: string | null
  gaps: PlanGap[]
  modifiers: Record<string, number>
  overseas_policy: string
  targets: PlanTarget[]
  history: PlanHistory | null
}

export interface AdminAuctionResponse {
  pools: AuctionPool[]
  active: number
  model_card: PriceModelCard | null
  stored: boolean
  migrated: boolean
  require_review: boolean
  plans: TeamPlan[]
}

export interface PoolUploadResult {
  pool_version: number
  players: number
  unlinked: string[] // names with no player in the data: priced from the base price only
}

export interface GenerateResult {
  pool_version: number
  stored: number
}
