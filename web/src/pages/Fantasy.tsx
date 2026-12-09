// Fantasy (W-34): the default XI for the next BBL match, swaps, H2H/GL, "Last 10 matches", India pool.
// Plan v4 F-2 (U1 declutter): a summary card (2 numbers, badges, 1 main action) and the pitch first; the range
// chart (F-1) next; squads, backtest and the India pool behind Details; method text behind 1 InfoTip.
// Code only, no model: every number comes from /api/fantasy/* (SQL). Guests get all of it; only "Ask about this"
// needs an account.
// Spotlight look (spec v2, mockup 10): violet hero, the team in a card on the green field, table style for squads.
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useApi } from '../lib/api'
import { useAuth } from '../lib/auth'
import { DASH, num, shortDate } from '../lib/format'
import { ErrorBox, Hero, Loading, Page, SubTabs } from '../components/ui'
import Chart from '../charts/Chart'
import type { ChartSpec } from '../charts/chartData'
import { Badge, Details, InfoTip, SummaryCard } from '../ui'
import { SwapRuleError, swapPlayer } from '../fantasy/api'
import { AdminXi } from '../fantasy/AdminXi'
import { BacktestSection } from '../fantasy/Backtest'
import { Last10Panel } from '../fantasy/Last10'
import { Pitch } from '../fantasy/Pitch'
import { PoolTable } from '../fantasy/PoolTable'
import { startLines } from '../fantasy/time'
import type { FantasyDefault, FantasyPlayer, FantasyTeam, IndiaPool } from '../fantasy/types'
import { dayDate, dayMonth, pts } from '../fantasy/ui'

type Mode = 'h2h' | 'gl'

const MODES: { id: Mode; label: string }[] = [
  { id: 'h2h', label: 'H2H team' },
  { id: 'gl', label: 'GL team' },
]

function IndiaPoolList() {
  const { data, error, loading } = useApi<IndiaPool>('/api/fantasy/india-pool')
  if (loading) return <Loading />
  if (error) return <ErrorBox message={error} />
  if (!data) return null
  return (
    <div>
      <p className="text-sm text-warn">{data.note}</p>
      <p className="mt-1 text-xs text-muted">{data.window}. Projection = average fantasy points in the last 10 T20 matches.</p>
      <ul className="mt-3 grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
        {data.players.map((p) => (
          <li key={p.player_id ?? p.name} className="flex items-center justify-between gap-2 rounded-tile bg-soft px-3 py-2.5 text-sm">
            <span>
              <span className="font-semibold">{p.name}</span>
              <span className="ml-2 text-xs text-muted">
                {p.role ?? DASH} · {num(p.t20i_last_12_months)} T20I
              </span>
            </span>
            <span className="text-[13px] font-bold tabular-nums">{pts(p.projection)}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

export default function Fantasy() {
  const { user } = useAuth()
  const [params] = useSearchParams()
  const fixtureParam = Number(params.get('fixture')) || undefined
  const [maxPerSide, setMaxPerSide] = useState(7)
  const [reload, setReload] = useState(0) // a new path after an admin change, so the page cache is not used
  const path = `/api/fantasy/default?max_per_side=${maxPerSide}${fixtureParam ? `&fixture_id=${fixtureParam}` : ''}${reload ? `&r=${reload}` : ''}`
  const { data, error, loading } = useApi<FantasyDefault>(path)

  const [mode, setMode] = useState<Mode>('h2h')
  const [teams, setTeams] = useState<Record<Mode, FantasyTeam | null>>({ h2h: null, gl: null })
  const [charts, setCharts] = useState<Record<Mode, ChartSpec | null>>({ h2h: null, gl: null })
  const [swapping, setSwapping] = useState(false)
  const [swapOut, setSwapOut] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ tone: 'rule' | 'note'; text: string } | null>(null)
  const [open, setOpen] = useState<number | null>(null)

  const stopSwap = useCallback(() => {
    setSwapping(false)
    setSwapOut(null)
  }, [])

  useEffect(() => {
    if (data) {
      setTeams({ h2h: data.h2h, gl: data.gl })
      setCharts({ h2h: data.charts?.h2h ?? null, gl: data.charts?.gl ?? null })
    }
    stopSwap()
    setMessage(null)
  }, [data, stopSwap])

  // After the player to take out is picked, go to the squads (they have the "Bring in" buttons).
  useEffect(() => {
    if (swapOut !== null) document.getElementById('fantasy-squads')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [swapOut])

  const byId = useMemo(() => {
    const map = new Map<number, FantasyPlayer>()
    for (const p of data?.players ?? []) if (p.player_id !== null) map.set(p.player_id, p)
    return map
  }, [data])

  const team = teams[mode]
  const score = useCallback(
    (p: FantasyPlayer) => (mode === 'gl' ? (p.gl_score ?? p.projection) : p.projection),
    [mode],
  )
  const closePanel = useCallback(() => setOpen(null), [])

  const bringIn = async (inId: number) => {
    if (!data || !team || swapOut === null) return
    setBusy(true)
    setMessage(null)
    try {
      const result = await swapPlayer({
        fixtureId: data.fixture.fixture_id,
        team: team.player_ids,
        out: swapOut,
        in: inId,
        captain: team.captain,
        viceCaptain: team.vice_captain,
        maxPerSide,
      })
      setTeams((t) => ({ ...t, [mode]: { ...result.team, same_as_h2h: false, note: null } }))
      setCharts((c) => ({ ...c, [mode]: result.charts?.xi ?? null }))
      stopSwap()
      setMessage(result.notes.length ? { tone: 'note', text: result.notes.join(' ') } : null)
      document.getElementById('fantasy-team')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    } catch (e) {
      setMessage({ tone: 'rule', text: e instanceof SwapRuleError ? e.message : (e as Error).message })
    } finally {
      setBusy(false)
    }
  }

  const resetTeam = () => {
    if (!data) return
    setTeams((t) => ({ ...t, [mode]: data[mode] }))
    setCharts((c) => ({ ...c, [mode]: data.charts?.[mode] ?? null }))
    stopSwap()
    setMessage(null)
  }

  if (loading) return <Page className="py-6"><Loading label="Loading the squads" /></Page>
  if (error) return <Page className="py-6"><ErrorBox message={error} /></Page>
  if (!data) return null

  const fx = data.fixture
  const inTeam = new Set(team?.player_ids ?? [])
  const changed = team && data[mode] && team.player_ids.join(',') !== data[mode]!.player_ids.join(',')
  const starts = startLines(data.start, fx.match_date)
  const m = data.rules.multipliers
  const noDataNotes = data.notes.filter((n) => n.includes('no data'))

  const about = (
    <InfoTip label="How this team is made">
      <p>
        {mode === 'h2h' ? 'H2H team: the 11 with the highest projected points.' : 'GL team: the 11 with the highest ceiling (GL score), for big contests.'}{' '}
        C = highest score (×{m.captain}), VC = second (×{m.vice_captain}).
      </p>
      <p className="mt-2">{data.rules.projection}</p>
      <p className="mt-2">{data.texts.credits}</p>
      <p className="mt-2">
        Points from matches before {dayDate(data.as_of)}. Data {data.data_version}. {data.rules.label}.
      </p>
      {data.confirmed && <p className="mt-2">{data.confirmed.note}</p>}
      <p className="mt-2 font-semibold">{fx.venue_name ?? 'Venue to be confirmed'}{data.venue?.city ? `, ${data.venue.city}` : ''}</p>
      {data.venue?.note && <p className="mt-1 text-warn">{data.venue.note}</p>}
      {data.venue && data.venue.matches_before.length > 0 && (
        <p className="mt-1">
          Matches at this ground in our data: {data.venue.matches_before.map((v) => `${v.competition} ${num(v.matches)}`).join(' · ')}.
        </p>
      )}
      <ul className="mt-2">
        {starts.map((s) => (
          <li key={s.label}>{s.label}: {s.text}</li>
        ))}
      </ul>
    </InfoTip>
  )

  // During a swap the user is at the squads table, so a broken rule shows there.
  const messageBox = message && (
    <p role={message.tone === 'rule' ? 'alert' : 'status'} className={`rounded-card border border-l-4 bg-card p-3 text-sm ${message.tone === 'rule' ? 'border-line border-l-warn text-warn' : 'border-line border-l-line-strong text-muted'}`}>
      {message.text}
    </p>
  )

  const swapStatus = swapOut !== null
    ? <>Take out <strong>{byId.get(swapOut)?.name}</strong>: pick who comes in from the squads.</>
    : 'Tap the player to take out.'

  return (
    <div>
      <Page className="pt-4">
        <Hero color="purple">
          <div className="p-[18px] lg:px-8 lg:py-9">
            <p className="label text-[11px] text-white/85">
              Fantasy · {fx.league} {fx.season_key} · Match{' '}{fx.match_no ?? DASH}
            </p>
            <h1 className="display mt-3 text-[34px] leading-[0.95] uppercase sm:text-[48px] lg:text-[64px]">
              {fx.team1_name} <span className="text-volt">v</span> {fx.team2_name}
            </h1>
            <p className="mt-3 text-[15px] font-semibold text-white/90">
              {starts[0].text}{data.venue?.city ? ` · ${data.venue.city}` : ''}
            </p>
          </div>
        </Hero>

        <div id="fantasy-team" className="mt-[14px] grid scroll-mt-20 gap-[14px] lg:mt-[18px] lg:grid-cols-[minmax(0,1fr)_400px] lg:items-start lg:gap-[18px]">
          <div className="flex flex-col gap-[14px] lg:col-start-2 lg:row-start-1">
            <SummaryCard
              kicker={mode === 'gl' ? 'Your GL team' : 'Your team'}
              badges={
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge tone="data" title={data.data_to ? `Data to ${dayDate(data.data_to)}` : undefined}>Data to {data.data_to ? dayMonth(data.data_to) : DASH}</Badge>
                  <Badge tone="estimate" title="An estimate from past matches">Estimate</Badge>
                  {data.confirmed ? <Badge tone="good">{data.confirmed.badge}</Badge> : <Badge tone="info" title="The team is picked from the squads.">XIs not named</Badge>}
                  {data.venue?.note && <Badge tone="warn" title={data.venue.note}>New ground</Badge>}
                  {about}
                </div>
              }
              stats={team ? [
                { value: pts(team.projected_points), label: 'Projected points' },
                { value: pts(team.gl_points), label: 'Ceiling' },
              ] : undefined}
              sentence={team ? 'Tap a player: last 10 matches.' : (data.notes[0] ?? 'No team.')}
              action={team && (
                <div className="flex flex-wrap gap-2">
                  {swapping ? (
                    <button onClick={stopSwap} className="btn btn-secondary">
                      Cancel the swap
                    </button>
                  ) : (
                    <button onClick={() => { setSwapping(true); setMessage(null) }} className="btn btn-primary">
                      Swap a player
                    </button>
                  )}
                  {changed && !swapping && (
                    <button onClick={resetTeam} className="btn btn-secondary">
                      Back to the default
                    </button>
                  )}
                </div>
              )}
            />
            {swapping && (
              <p role="status" className="rounded-card border-[1.5px] border-mark bg-card p-3 text-sm">{swapStatus}</p>
            )}
            {message && swapOut === null && messageBox}
          </div>

          <div className="card card-pad lg:col-start-1 lg:row-span-2 lg:row-start-1">
            <SubTabs tabs={MODES} active={mode} onChange={(next) => { setMode(next); stopSwap(); setMessage(null) }} />
            {mode === 'gl' && team?.note && <p className="mt-2 text-sm text-volt">{team.note}</p>}
            {team && (
              <div className="mt-[14px]">
                <Pitch
                  team={team}
                  byId={byId}
                  scoreLabel={mode === 'gl' ? 'GL score' : 'Projected'}
                  score={score}
                  swapOut={swapOut}
                  swapping={swapping}
                  onOpen={setOpen}
                  onSwap={(id) => setSwapOut(swapOut === id ? null : id)}
                />
              </div>
            )}
          </div>

          {team && (
            <div className="lg:col-start-2">
              {charts[mode] && <Chart spec={charts[mode]!} />}
              <Details summary="Team balance">
                <p className="text-sm">{Object.entries(team.role_counts).map(([r, n]) => `${r} ${n}`).join(' · ')}</p>
                <p className="mt-1 text-sm">
                  {fx.team1_name} {team.side_counts.team1} · {fx.team2_name} {team.side_counts.team2}
                </p>
                <label className="label mt-3 flex flex-col gap-2 text-[11px] text-muted">
                  Max from one team
                  <select
                    value={maxPerSide}
                    onChange={(e) => setMaxPerSide(Number(e.target.value))}
                    className="field h-[50px] text-[16px] normal-case tracking-normal"
                  >
                    {Array.from({ length: data.rules.max_per_side_allowed - 6 }, (_, i) => 7 + i).map((n) => (
                      <option key={n} value={n}>{n}</option>
                    ))}
                  </select>
                </label>
              </Details>
            </div>
          )}
        </div>

        <div id="fantasy-squads" className="mt-4 scroll-mt-20">
          <Details summary="Squads" count={data.players.length} open={swapOut !== null}>
            <p className="mb-2 text-xs text-muted">
              Tap a name for the last 10 matches.{swapOut === null ? ' To change the team, use “Swap a player”.' : ''}
            </p>
            {swapOut !== null && <div className="mb-2">{messageBox}</div>}
            {noDataNotes.map((n) => (
              <p key={n} className="mb-2 text-xs text-muted">{n}</p>
            ))}
            <PoolTable
              players={data.players}
              inTeam={inTeam}
              roleRule={data.rules.role_rule}
              swapping={swapOut !== null}
              busy={busy}
              onOpen={setOpen}
              onBringIn={bringIn}
            />
            <p className="mt-3 text-xs text-muted">{data.rules.role_rule} {data.texts.squads}</p>
          </Details>
        </div>
        <Details summary="Backtest: would this team have worked?">
          <BacktestSection />
        </Details>
        <Details summary="India T20I pool (a list, not a team)">
          <IndiaPoolList />
        </Details>

        {user?.role === 'admin' && <AdminXi key={data.confirmed?.set_at ?? 'none'} data={data} onSaved={() => setReload((n) => n + 1)} />}

        <p className="mt-10 border-t border-line pt-4 text-[13px] text-muted">{data.texts.disclaimer}</p>
        <p className="mt-1 text-[13px] text-muted">
          Fixture from the league's public fixture list{fx.source_url ? ' ' : '.'}
          {fx.source_url && (
            <a href={fx.source_url} target="_blank" rel="noreferrer" className="underline">(source)</a>
          )}
          {' '}· {shortDate(fx.match_date)}
        </p>
      </Page>

      {open !== null && (
        <Last10Panel fixtureId={fx.fixture_id} playerId={open} signedIn={!!user} roleRule={data.rules.role_rule} onClose={closePanel} />
      )}
    </div>
  )
}
