// The data the plan is built on, shown as soon as the `inputs` event arrives: likely XI in batting order, their
// bowlers by phase and the ground. Phone first: lists, no wide tables.
import { Details } from '../ui'
import type { InputsEvent, PastReports } from './types'

const PHASE_SHORT = ['', 'PP', 'Mid', 'Death']

/** The XI notice: empty XI, retained-only squads (2027 before the auction), or a short XI. */
export function XiNotice({ e }: { e: InputsEvent }) {
  const n = e.likely_xi.length
  const label = e.data.xi_label
  const auction = !!label && /auction buys unknown/i.test(label)
  if (n === 0) {
    return (
      <div role="status" className="card mt-6 border-l-4 border-l-warn p-4 text-sm lg:px-[22px]">
        <p className="label text-[11px] text-amber">No likely XI</p>
        <p className="mt-1">
          {auction
            ? `The ${e.date.slice(0, 4)} squad for ${e.opponent} holds retained players only, and no likely XI could be made from it. Auction buys unknown.`
            : `No squad players and no matches for ${e.opponent} before ${e.date} in the data.`}{' '}
          The plan below has no batter cards; the toss and ground cards still use the data.
        </p>
      </div>
    )
  }
  if (!auction && n >= 11) return null
  return (
    <div role="status" className="card mt-6 border-l-4 border-l-warn p-4 text-sm lg:px-[22px]">
      <p className="label text-[11px] text-amber">{auction ? 'Auction buys unknown' : 'Short XI'}</p>
      <p className="mt-1">
        {auction
          ? `The ${e.date.slice(0, 4)} squad holds retained players only, so the likely XI (${n} players) has no auction buys. Read it as the retained core.`
          : `Only ${n} players were found for ${e.opponent} before ${e.date}.`}
      </p>
    </div>
  )
}

/** ICC pitch ratings and pitch-report tags from earlier matches here. Always labelled: not today's pitch. */
export function PastReportsBlock({ r }: { r: PastReports }) {
  const ratings = r.icc_ratings.slice(-4)
  const tags = r.pitch_tags.slice(-6)
  return (
    <div className="mt-3 rounded-tile bg-soft p-4">
      <p className="label text-[11px] text-muted">Pitch: {r.label}</p>
      {ratings.length || tags.length ? (
        <ul className="mt-2 space-y-1 text-sm">
          {ratings.map((x) => (
            <li key={`r${x.date}`}>
              {x.date.slice(0, 7)} {x.format}: ICC pitch rating {x.pitch ?? '–'}, outfield {x.outfield ?? '–'}
            </li>
          ))}
          {tags.map((x, i) => (
            <li key={`t${x.date}${i}`}>
              {x.date.slice(0, 7)}: {x.type.replace(/_/g, ' ')} {x.tag ? `· ${x.tag.replace(/_/g, ' ')}` : ''}
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-2 text-sm text-muted">No past pitch reports for this ground in our data.</p>
      )}
      <p className="mt-2 text-xs text-muted">Not today’s pitch.</p>
    </div>
  )
}

export default function DataView({ e }: { e: InputsEvent }) {
  const v = e.data.venue
  const tc = v.toss_chase
  const dew = v.dew_night
  return (
    <section className="mt-8" aria-labelledby="data-title">
      <Details summary={<h2 id="data-title" className="inline text-[11px]">The data behind it</h2>}>
      <p className="mt-1 text-xs text-muted">
        Read before the plan is written. Data from {e.window.from} to the day before {e.date}. No team news is used.
      </p>

      <div className="mt-4 grid gap-6 lg:grid-cols-2">
        <div>
          <h3 className="label text-[11px] text-volt">Likely XI · {e.opponent} · batting order</h3>
          <p className="mt-1 text-xs text-muted">
            Squad players with the most games in the team’s last 10 matches. Order = median position of the first ball they saw.
          </p>
          {e.data.batters.length ? (
            <ol className="mt-2">
              {e.data.batters.map((b, i) => {
                const w = b.weakest[0]
                return (
                  <li key={b.player_id} className="flex min-h-11 items-start gap-3 border-t border-line py-2">
                    <span className="display w-7 shrink-0 text-[24px] text-muted">{i + 1}</span>
                    <span className="min-w-0 flex-1">
                      <span className="font-semibold">{b.name ?? `Player ${b.player_id}`}</span>
                      <span className="ml-2 text-xs text-muted">
                        {b.balls ? `${b.balls} balls · SR ${b.sr}` : 'no balls in the window'}
                        {b.usual_position ? ` · usually no. ${b.usual_position}` : ''}
                      </span>
                      {w && (
                        <span className="block text-xs text-muted">
                          Most below expected: {w.kind}, {w.phase_name} · SR {w.sr_shrunk} vs {w.expected_sr} ({w.balls} b
                          {w.scope === 'ipl' ? ', IPL only' : ''})
                        </span>
                      )}
                    </span>
                  </li>
                )
              })}
            </ol>
          ) : (
            <p className="mt-2 text-sm text-muted">No players.</p>
          )}
          {e.data.bench.length > 0 && <p className="mt-2 text-xs text-muted">Next in line: {e.data.bench.join(', ')}.</p>}
        </div>

        <div>
          <h3 className="label text-[11px] text-volt">Their bowlers · economy by phase (expected)</h3>
          {e.data.bowlers.length ? (
            <ul className="mt-2">
              {e.data.bowlers.map((w) => (
                <li key={w.player_id} className="border-t border-line py-2">
                  <p>
                    <span className="font-semibold">{w.name ?? `Player ${w.player_id}`}</span>
                    <span className="ml-2 text-xs text-muted">
                      {w.bowl_kind ?? 'kind unknown'} · {w.balls} balls · {w.wickets} wkts · econ {w.economy}
                    </span>
                  </p>
                  <p className="mt-1 flex flex-wrap gap-x-3 text-xs text-muted">
                    {w.by_phase.map((p) => (
                      <span key={p.evidence_id}>
                        {PHASE_SHORT[p.phase]} {p.economy} ({p.expected_economy ?? '–'}){p.low_sample ? '*' : ''}
                      </span>
                    ))}
                  </p>
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-2 text-sm text-muted">No bowling in the window.</p>
          )}
          <p className="mt-1 text-xs text-muted">* low sample (under 30 balls).</p>
        </div>
      </div>

      <h3 className="label mt-6 text-[11px] text-volt">
        {v.name}
        {v.city ? `, ${v.city}` : ''} · last {v.window.seasons} seasons{v.window.widened ? ' (widened to reach 20 innings)' : ''}
      </h3>
      <div className="mt-2 grid gap-3 sm:grid-cols-3">
        <div className="rounded-tile bg-soft p-4">
          <p className="label text-[11px] text-muted">Par first innings</p>
          <p className="display mt-2 text-[40px] lg:text-[48px]">{v.first_innings.avg_first_innings ?? '–'}</p>
          <p className="mt-1 text-sm">
            {v.first_innings.innings} innings · powerplay {v.first_innings.avg_pp ?? '–'}, death {v.first_innings.avg_death ?? '–'}
          </p>
        </div>
        <div className="rounded-tile bg-soft p-4">
          <p className="label text-[11px] text-muted">Chasing side won</p>
          <p className="display mt-2 text-[40px] lg:text-[48px]">
            {tc.chase_wins} of {tc.results}
          </p>
          <p className="mt-1 text-sm">
            {tc.chose_field} toss winners chose to field; {tc.toss_winner_won} toss winners won.
          </p>
        </div>
        <div className="rounded-tile bg-soft p-4">
          <p className="label text-[11px] text-muted">Dew likely (night matches)</p>
          {dew && dew.night_matches ? (
            <>
              <p className="display mt-2 text-[40px] lg:text-[48px]">
                {dew.dew_likely_matches} of {dew.night_matches}
              </p>
              <p className="mt-1 text-sm">From reanalysis weather, not measured at the ground.</p>
            </>
          ) : (
            <p className="mt-2 text-sm text-muted">No dew estimate for this ground.</p>
          )}
        </div>
      </div>
      {v.past_reports && <PastReportsBlock r={v.past_reports} />}
      </Details>
    </section>
  )
}
