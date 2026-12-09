// The form: pickers for your team, the opponent and the ground (lists from GET /api/gameplan/options), a date,
// and the quota line. The pickers send IDs, so a name can never fail to resolve.
import type { FormEvent, ReactNode } from 'react'
import type { Quota } from '../lib/api'
import { InfoTip } from '../ui'
import type { Fixture, Options, PlanRequest } from './types'

const EXAMPLES: (PlanRequest & { label: string })[] = [
  { label: 'MI v CSK at Wankhede, 1 May 2026', own_team: '32', opponent: '22', venue: '70', date: '2026-05-01' },
  { label: 'v MI at Wankhede, March 2027 (retained squads)', own_team: '', opponent: '32', venue: '70', date: '2027-03-24' },
]

const field = 'h-12 w-full bg-white px-3 text-[15px] text-ink disabled:opacity-60'

function Select({
  id,
  label,
  value,
  onChange,
  disabled,
  required,
  children,
}: {
  id: string
  label: string
  value: string
  onChange: (v: string) => void
  disabled: boolean
  required: boolean
  children: ReactNode
}) {
  return (
    <label htmlFor={id} className="flex flex-col gap-1">
      <span className="label text-[10px] text-muted">{label}</span>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)} disabled={disabled} required={required} className={field}>
        {children}
      </select>
    </label>
  )
}

type Team = Options['teams'][number]

/** Team options in two groups: IPL franchises and national T20I teams. */
function TeamOptions({ teams, disabledId }: { teams: Team[]; disabledId?: string }) {
  const groups: [string, Team[]][] = [
    ['IPL', teams.filter((t) => (t.group ?? 'IPL') === 'IPL')],
    ['T20 Internationals', teams.filter((t) => t.group === 'T20I')],
  ]
  return (
    <>
      {groups
        .filter(([, list]) => list.length > 0)
        .map(([label, list]) => (
          <optgroup key={label} label={label}>
            {list.map((t) => (
              <option key={t.team_id} value={t.team_id} disabled={String(t.team_id) === disabledId}>
                {t.name}
              </option>
            ))}
          </optgroup>
        ))}
    </>
  )
}

function shortDate(iso: string): string {
  return new Date(`${iso}T12:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
}

/** Two choices per fixture: a plan against each side. The value is "fixture_id:opponent_id". */
function fixtureChoices(fixtures: Fixture[]) {
  return fixtures.flatMap((f) =>
    (
      [
        [f.team1_id, f.team1, f.team2_id, f.team2],
        [f.team2_id, f.team2, f.team1_id, f.team1],
      ] as const
    ).map(([oppId, opp, ownId, own]) => ({
      value: `${f.fixture_id}:${oppId}`,
      label: `${f.league}: v ${opp} (for ${own}), ${shortDate(f.date)}, ${f.city ?? f.venue}`,
      request: { own_team: String(ownId), opponent: String(oppId), venue: String(f.venue_id), date: f.date },
    })),
  )
}

function quotaLine(q: Quota | null | undefined): string {
  if (!q) return 'A failed plan is not counted.'
  if (q.limit === null) return 'No daily limit.'
  const left = q.left ?? 0
  if (left <= 0) return `0 of ${q.limit} plans left. Data-only plan free.`
  return `${left} of ${q.limit} plans left. A failed plan is not counted.`
}

export default function PlanForm({
  options,
  optionsError,
  value,
  onChange,
  onSubmit,
  busy,
  quota,
}: {
  options: Options | undefined
  optionsError: string | undefined
  value: PlanRequest
  onChange: (next: PlanRequest) => void
  onSubmit: (dataOnly: boolean) => void
  busy: boolean
  quota: Quota | null | undefined
}) {
  const loading = !options && !optionsError
  const teams = options?.teams ?? []
  const venues = options?.venues ?? []
  const noneLeft = !!quota && quota.limit !== null && (quota.left ?? 0) <= 0
  const season = value.date ? Number(value.date.slice(0, 4)) : null
  const retainedOnly = !!season && !!options?.squads.find((s) => s.season === season && s.retained_only)
  const same = !!value.own_team && value.own_team === value.opponent
  const fixtures = fixtureChoices(options?.fixtures ?? [])
  const fixtureValue =
    fixtures.find(
      (c) =>
        c.request.opponent === value.opponent &&
        c.request.own_team === value.own_team &&
        c.request.venue === value.venue &&
        c.request.date === value.date,
    )?.value ?? ''
  const examples = EXAMPLES.filter(
    (x) => teams.some((t) => String(t.team_id) === x.opponent) && venues.some((v) => String(v.venue_id) === x.venue),
  )
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!same) onSubmit(noneLeft)
  }
  const set = (key: keyof PlanRequest) => (v: string) => onChange({ ...value, [key]: v })
  const placeholder = loading ? 'Loading…' : 'Pick one'
  return (
    <form onSubmit={submit} className="mt-6" aria-describedby="quota-line">
      {fixtures.length > 0 && (
        <div className="mb-3 max-w-[680px]">
          <Select
            id="gp-fixture"
            label="Fixture (optional)"
            value={fixtureValue}
            onChange={(v) => {
              const pick = fixtures.find((c) => c.value === v)
              if (pick) onChange(pick.request)
            }}
            disabled={loading || busy}
            required={false}
          >
            <option value="">Pick a fixture</option>
            {fixtures.map((c) => (
              <option key={c.value} value={c.value}>
                {c.label}
              </option>
            ))}
          </Select>
        </div>
      )}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 lg:items-end">
        <Select id="gp-own" label="Your team" value={value.own_team} onChange={set('own_team')} disabled={loading || busy} required={false}>
          <option value="">{loading ? 'Loading…' : 'Pick one (optional)'}</option>
          <TeamOptions teams={teams} />
        </Select>
        <Select id="gp-opp" label="Opponent" value={value.opponent} onChange={set('opponent')} disabled={loading || busy} required>
          <option value="">{placeholder}</option>
          <TeamOptions teams={teams} disabledId={value.own_team} />
        </Select>
        <Select id="gp-venue" label="Venue" value={value.venue} onChange={set('venue')} disabled={loading || busy} required>
          <option value="">{placeholder}</option>
          {venues.map((v) => (
            <option key={v.venue_id} value={v.venue_id}>
              {v.name}
              {v.city ? `, ${v.city}` : ''}
            </option>
          ))}
        </Select>
        <label htmlFor="gp-date" className="flex flex-col gap-1">
          <span className="label text-[10px] text-muted">Match date</span>
          <input id="gp-date" type="date" value={value.date} onChange={(e) => set('date')(e.target.value)} required disabled={busy} className={field} aria-describedby="gp-date-words" />
          {value.date && (
            <span id="gp-date-words" className="text-xs text-muted">
              {new Date(`${value.date}T00:00:00`).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'long', year: 'numeric' })}
            </span>
          )}
        </label>
      </div>
      {same && (
        <p role="alert" className="mt-2 text-sm text-orange">
          Your team and the opponent are the same. Pick another opponent.
        </p>
      )}
      {retainedOnly && (
        <p className="mt-2 text-sm text-amber">
          The {season} squads hold retained players only: auction buys unknown. The likely XI will be the retained core.
        </p>
      )}
      <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
        <button
          disabled={busy || loading || !!optionsError || same || !value.opponent || !value.venue || !value.date}
          className="display h-12 bg-volt px-6 text-[22px] text-ink uppercase disabled:opacity-50 sm:w-auto"
        >
          {busy ? 'Working' : noneLeft ? 'Make data-only plan' : 'Make plan'}
        </button>
        <p id="quota-line" className="flex items-center text-sm text-muted">
          {quotaLine(quota)}
        </p>
      </div>
      {/* The lists note comes after the examples: the e2e flow clicks the first example button in the form. */}
      {((examples.length > 0 && !value.opponent) || options?.note) && (
        <div className="mt-2 flex flex-wrap items-center gap-x-3 text-xs text-muted">
          {examples.length > 0 && !value.opponent && <span>Try:</span>}
          {!value.opponent && examples.map((x) => (
            <button
              key={x.label}
              type="button"
              disabled={busy}
              onClick={() => onChange({ own_team: x.own_team, opponent: x.opponent, venue: x.venue, date: x.date })}
              className="min-h-11 underline"
            >
              {x.label}
            </button>
          ))}
          {options?.note && <InfoTip label="Team and ground lists">{options.note}</InfoTip>}
        </div>
      )}
    </form>
  )
}
