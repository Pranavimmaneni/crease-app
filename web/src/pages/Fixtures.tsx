// Fixtures (UC8): upcoming men's T20 matches from public fixture lists, grouped by date.
// Team, venue and source text come from other sites: React renders them as plain text, never HTML.
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { query, useApi } from '../lib/api'
import type { Fixture, FixturesResponse } from '../lib/types_ops'
import { DASH, num } from '../lib/format'
import { Empty, ErrorBox, Hero, Loading, Page, SectionTitle, Tag } from '../components/ui'

const DAYS = [14, 60, 180] as const

function dateHeading(iso: string): string {
  const date = new Date(`${iso.slice(0, 10)}T00:00:00`)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
}

function byDate(fixtures: Fixture[]): [string, Fixture[]][] {
  const groups = new Map<string, Fixture[]>()
  for (const f of fixtures) {
    const day = f.match_date.slice(0, 10)
    const list = groups.get(day)
    if (list) list.push(f)
    else groups.set(day, [f])
  }
  return [...groups.entries()]
}

/** "Final", "Match 12" or "Group A · Match 12". */
function stageText(f: Fixture): string {
  const parts: string[] = []
  if (f.stage) parts.push(f.stage)
  if (f.match_no !== null && f.match_no !== '') parts.push(`Match ${f.match_no}`)
  return parts.join(' · ')
}

function FixtureRow({ f }: { f: Fixture }) {
  const stage = stageText(f)
  return (
    <li className="flex gap-3 bg-surface px-4 py-3">
      <div className="min-w-0 flex-1">
        <p className="font-semibold break-words">
          {f.team1_name ?? 'TBC'} <span className="text-muted">v</span> {f.team2_name ?? 'TBC'}
        </p>
        <p className="mt-1 text-xs text-muted">
          <span className="label text-[10px] text-volt">{f.league}</span>
          {stage && <> · {stage}</>}
        </p>
        <p className="mt-1 text-xs text-muted break-words">
          {f.page_venue_id ? (
            <Link to={`/venues/${f.page_venue_id}`} className="text-paper underline underline-offset-2">
              {f.venue_name ?? 'Venue'}
            </Link>
          ) : (
            (f.venue_name ?? 'Venue to be confirmed')
          )}
        </p>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          {f.is_placeholder && <Tag>TBC</Tag>}
          {f.source_url && (
            <a
              href={f.source_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex min-h-11 items-center text-xs text-four-blue underline underline-offset-2"
            >
              Source{f.source ? ` (${f.source})` : ''}
            </a>
          )}
        </div>
      </div>
      <div className="shrink-0 text-right">
        <p className="display text-[28px] text-white">{f.local_start_time ? f.local_start_time.slice(0, 5) : DASH}</p>
        <p className="label text-[9px] text-muted">Local time</p>
      </div>
    </li>
  )
}

export default function Fixtures() {
  const [league, setLeague] = useState<string | undefined>(undefined)
  const [days, setDays] = useState<number>(60)
  const list = useApi<FixturesResponse>(`/api/fixtures${query({}, { league, days })}`)
  const data = list.data
  const chip = (active: boolean) =>
    `label h-11 shrink-0 border px-3 text-[11px] ${active ? 'border-volt bg-volt text-ink' : 'border-line-strong text-paper'}`
  return (
    <>
      <Hero color="blue">
        <Page className="py-6 lg:py-12">
          <Tag>Men's T20</Tag>
          <h1 className="display mt-3 text-[52px] uppercase sm:text-[80px] lg:text-[120px]">Fixtures</h1>
          <p className="mt-2 max-w-[560px] text-[15px] text-white">
            The next matches in each league. Start times are local to the ground.
          </p>
        </Page>
      </Hero>
      <Page className="py-4 lg:py-8">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="scroll-x -mx-4 flex gap-2 px-4 lg:mx-0 lg:px-0" role="group" aria-label="League">
            <button onClick={() => setLeague(undefined)} aria-pressed={league === undefined} className={chip(league === undefined)}>
              All
            </button>
            {data?.leagues.map((l) => (
              <button key={l.league} onClick={() => setLeague(l.league)} aria-pressed={league === l.league} className={chip(league === l.league)}>
                {l.league}
              </button>
            ))}
          </div>
          <div className="flex items-center gap-2" role="group" aria-label="Days ahead">
            <span className="label text-[10px] text-muted">Days ahead</span>
            {DAYS.map((d) => (
              <button key={d} onClick={() => setDays(d)} aria-pressed={days === d} className={chip(days === d)}>
                {d}
              </button>
            ))}
          </div>
        </div>

        {list.error && <ErrorBox message={list.error} />}
        {list.loading && !data && <Loading />}
        {data && data.fixtures.length === 0 && (
          <div className="mt-6">
            <Empty>No fixtures in the next {days} days{league ? ` for ${league}` : ''}.</Empty>
          </div>
        )}
        {data &&
          byDate(data.fixtures).map(([day, fixtures]) => (
            <section key={day}>
              <SectionTitle note={fixtures.length === 1 ? '1 match' : `${num(fixtures.length)} matches`}>{dateHeading(day)}</SectionTitle>
              <ul className="grid gap-1 lg:grid-cols-2">
                {fixtures.map((f) => (
                  <FixtureRow key={f.fixture_id} f={f} />
                ))}
              </ul>
            </section>
          ))}
        {data?.note && <p className="mt-8 text-xs text-muted">{data.note}</p>}
      </Page>
    </>
  )
}
