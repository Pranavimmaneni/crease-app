// Fantasy (W-34): the default XI for the next BBL match, swaps, H2H/GL, "Last 10 matches", India pool.
// Code only, no model: every number comes from /api/fantasy/* (SQL). Guests get all of it; only "Ask about this"
// needs an account.
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useApi } from '../lib/api'
import { useAuth } from '../lib/auth'
import { DASH, num, shortDate } from '../lib/format'
import { ErrorBox, Hero, Loading, Page, SectionTitle, SubTabs, Tag } from '../components/ui'
import { SwapRuleError, swapPlayer } from '../fantasy/api'
import { AdminXi } from '../fantasy/AdminXi'
import { BacktestSection } from '../fantasy/Backtest'
import { Last10Panel } from '../fantasy/Last10'
import { Pitch } from '../fantasy/Pitch'
import { PoolTable } from '../fantasy/PoolTable'
import { startLines } from '../fantasy/time'
import type { FantasyDefault, FantasyPlayer, FantasyTeam, IndiaPool } from '../fantasy/types'
import { dayDate, pts } from '../fantasy/ui'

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
      <p className="text-sm text-orange">{data.note}</p>
      <p className="mt-1 text-xs text-muted">{data.window}. Projection = average fantasy points in the last 10 T20 matches.</p>
      <ul className="mt-3 grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
        {data.players.map((p) => (
          <li key={p.player_id ?? p.name} className="flex items-center justify-between gap-2 bg-surface px-3 py-2 text-sm">
            <span>
              <span className="font-semibold">{p.name}</span>
              <span className="ml-2 text-xs text-muted">
                {p.role ?? DASH} · {num(p.t20i_last_12_months)} T20I
              </span>
            </span>
            <span className="text-xs">{pts(p.projection)}</span>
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
  const [swapOut, setSwapOut] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ tone: 'rule' | 'note'; text: string } | null>(null)
  const [open, setOpen] = useState<number | null>(null)
  const [showIndia, setShowIndia] = useState(false)

  useEffect(() => {
    if (data) setTeams({ h2h: data.h2h, gl: data.gl })
    setSwapOut(null)
    setMessage(null)
  }, [data])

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
      setSwapOut(null)
      setMessage(result.notes.length ? { tone: 'note', text: result.notes.join(' ') } : null)
    } catch (e) {
      setMessage({ tone: 'rule', text: e instanceof SwapRuleError ? e.message : (e as Error).message })
    } finally {
      setBusy(false)
    }
  }

  const resetTeam = () => {
    if (!data) return
    setTeams((t) => ({ ...t, [mode]: data[mode] }))
    setSwapOut(null)
    setMessage(null)
  }

  if (loading) return <Page className="py-6"><Loading label="Loading the squads" /></Page>
  if (error) return <Page className="py-6"><ErrorBox message={error} /></Page>
  if (!data) return null

  const fx = data.fixture
  const inTeam = new Set(team?.player_ids ?? [])
  const changed = team && data[mode] && team.player_ids.join(',') !== data[mode]!.player_ids.join(',')

  return (
    <div>
      <Page className="pt-4">
        <Hero color="purple">
          <div className="p-5 lg:p-8">
            <div className="flex flex-wrap gap-2">
              <Tag>Fantasy</Tag>
              <Tag tone="green">Free · no account needed</Tag>
            </div>
            <p className="label mt-4 text-[12px] text-white/80">
              {fx.league} {fx.season_key} · Match {fx.match_no ?? DASH}
            </p>
            <h1 className="display mt-1 text-[36px] leading-[0.95] uppercase sm:text-[56px] lg:text-[80px]">
              {fx.team1_name} <span className="text-volt">v</span> {fx.team2_name}
            </h1>
            <p className="mt-2 text-[15px] font-semibold">
              {dayDate(fx.match_date)} · {fx.venue_name ?? 'Venue to be confirmed'}
              {data.venue?.city ? `, ${data.venue.city}` : ''}
            </p>
            <dl className="mt-3 grid gap-1 text-sm sm:grid-cols-3">
              {startLines(data.start, fx.match_date).map((s) => (
                <div key={s.label}>
                  <dt className="label text-[10px] text-white/70">{s.label}</dt>
                  <dd>{s.text}</dd>
                </div>
              ))}
            </dl>
          </div>
        </Hero>

        {/* As-of bar */}
        <div role="note" className="mt-3 flex flex-wrap gap-x-4 gap-y-1 border-l-4 border-volt bg-surface px-3 py-2 text-xs">
          <span>Data to {data.data_to ? dayDate(data.data_to) : DASH}</span>
          <span>Points from matches before {dayDate(data.as_of)}</span>
          <span>Data {data.data_version}</span>
          <span>{data.rules.label}</span>
        </div>
        {data.venue?.note && <p className="mt-2 text-sm text-orange">{data.venue.note}</p>}
        {data.venue && data.venue.matches_before.length > 0 && (
          <p className="mt-1 text-xs text-muted">
            Matches at this ground in our data:{' '}
            {data.venue.matches_before.map((v) => `${v.competition} ${num(v.matches)}`).join(' · ')}.
          </p>
        )}

        <SectionTitle note={data.texts.credits}>Your team</SectionTitle>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          {data.confirmed ? (
            <>
              <Tag tone="green">{data.confirmed.badge}</Tag>
              <span className="text-xs text-muted">{data.confirmed.note}</span>
            </>
          ) : (
            <span className="text-xs text-muted">Playing XIs not named yet: the team is picked from the squads.</span>
          )}
        </div>
        <SubTabs tabs={MODES} active={mode} onChange={(m) => { setMode(m); setSwapOut(null); setMessage(null) }} />
        <p className="mt-2 text-xs text-muted">
          {mode === 'h2h'
            ? 'H2H team: the 11 with the highest projected points.'
            : 'GL team: the 11 with the highest ceiling (GL score), for big contests.'}{' '}
          C = highest score (×{data.rules.multipliers.captain}), VC = second (×{data.rules.multipliers.vice_captain}).
        </p>
        {mode === 'gl' && team?.note && <p className="mt-1 text-sm text-volt">{team.note}</p>}

        {!team ? (
          <p className="mt-4 text-sm text-orange">{data.notes[0] ?? 'No team.'}</p>
        ) : (
          <div className="mt-3 grid gap-4 lg:grid-cols-[minmax(0,1fr)_300px]">
            <Pitch
              team={team}
              byId={byId}
              scoreLabel={mode === 'gl' ? 'GL score' : 'Projected'}
              score={score}
              swapOut={swapOut}
              onOpen={setOpen}
              onSwap={(id) => { setSwapOut(swapOut === id ? null : id); setMessage(null) }}
            />
            <aside className="flex flex-col gap-2">
              <div className="bg-surface p-4">
                <p className="label text-[11px] text-muted">{mode === 'gl' ? 'GL points (ceiling)' : 'Projected points'}</p>
                <p className="display text-[56px] text-volt">{pts(mode === 'gl' ? team.gl_points : team.projected_points)}</p>
                <p className="text-xs text-muted">With C and VC. An estimate from past matches.</p>
              </div>
              <div className="bg-surface p-4 text-sm">
                <p>
                  {Object.entries(team.role_counts).map(([r, n]) => `${r} ${n}`).join(' · ')}
                </p>
                <p className="mt-1">
                  {fx.team1_name} {team.side_counts.team1} · {fx.team2_name} {team.side_counts.team2}
                </p>
                <label className="mt-3 flex items-center gap-2 text-xs text-muted">
                  Max from one team
                  <select
                    value={maxPerSide}
                    onChange={(e) => setMaxPerSide(Number(e.target.value))}
                    className="h-9 border border-line-strong bg-transparent px-2 text-sm text-paper"
                  >
                    {Array.from({ length: data.rules.max_per_side_allowed - 6 }, (_, i) => 7 + i).map((n) => (
                      <option key={n} value={n}>{n}</option>
                    ))}
                  </select>
                </label>
              </div>
              {changed && (
                <button onClick={resetTeam} className="label h-11 border border-line-strong text-[11px] hover:text-volt">
                  Back to the default team
                </button>
              )}
            </aside>
          </div>
        )}

        {swapOut !== null && (
          <p role="status" className="mt-3 border border-volt p-3 text-sm">
            Swap out <strong>{byId.get(swapOut)?.name}</strong>: pick a player with “Bring in” in the table below.{' '}
            <button onClick={() => setSwapOut(null)} className="underline">Cancel</button>
          </p>
        )}
        {message && (
          <p role={message.tone === 'rule' ? 'alert' : 'status'} className={`mt-3 border p-3 text-sm ${message.tone === 'rule' ? 'border-orange text-orange' : 'border-line-strong text-muted'}`}>
            {message.text}
          </p>
        )}

        <SectionTitle note={`${data.players.length} squad players. Tap a name for the last 10 matches.`}>Squads</SectionTitle>
        {data.notes.filter((n) => n.includes('no data')).map((n) => (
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
        <details className="mt-3 text-xs text-muted">
          <summary className="cursor-pointer text-paper">How roles and projections work</summary>
          <p className="mt-2">{data.rules.role_rule}</p>
          <p className="mt-2">{data.rules.projection}</p>
          <p className="mt-2">{data.texts.squads}</p>
        </details>

        <SectionTitle note="Would this default team have worked last season?">Backtest</SectionTitle>
        <BacktestSection />

        <SectionTitle>India pool</SectionTitle>
        {showIndia ? (
          <IndiaPoolList />
        ) : (
          <button onClick={() => setShowIndia(true)} className="label h-11 border border-line-strong px-4 text-[11px] hover:text-volt">
            Show the India T20I pool (a list, not a team)
          </button>
        )}

        {user?.role === 'admin' && <AdminXi key={data.confirmed?.set_at ?? 'none'} data={data} onSaved={() => setReload((n) => n + 1)} />}

        <p className="mt-10 border-t border-line pt-4 text-xs text-muted">{data.texts.disclaimer}</p>
        <p className="mt-1 text-xs text-muted">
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
