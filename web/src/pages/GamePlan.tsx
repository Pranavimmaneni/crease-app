// Game plan (PRD v2 4.4; fix plan of 1 Dec, Day 3 item 9): a pre-match plan against an opponent at a ground.
// The API streams newline-delimited JSON: the data inputs first (likely XI, bowlers, ground), then the plan. The
// model writes the whole plan from the inputs (since 5 Dec 2026), each item with its evidence cells, and code checks
// every number. When the model is off or fails, the plan is the data-only version (rules) and is not counted.
// Parts: web/src/gameplan/ (form, wait steps, plan cards, data view, notices).
// Tab "Player plan" (?tab=player): a plan against one batter, web/src/gameplan/PlayerPlan.tsx.
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { getFresh, useApi } from '../lib/api'
import { useAuth } from '../lib/auth'
import { Empty, Page, SubTabs } from '../components/ui'
import { InfoTip } from '../ui'
import DataView, { XiNotice } from '../gameplan/DataView'
import { ErrorNotice, PlanNotice, QuotaNotice, RequestNotice } from '../gameplan/Notices'
import PlanCards from '../gameplan/PlanCards'
import PlanForm from '../gameplan/PlanForm'
import PlayerPlan from '../gameplan/PlayerPlan'
import Questions, { questionsFromEvents } from '../gameplan/Questions'
import WaitSteps from '../gameplan/WaitSteps'
import { readStream, type ErrorEvent, type InputsEvent, type Options, type PlanEvent, type PlanRequest, type StreamEvent } from '../gameplan/types'

type Stop = { kind: 'quota' } | { kind: 'request'; status: number | null; message: string }

type Tab = 'team' | 'player'
const TABS: { id: Tab; label: string }[] = [
  { id: 'team', label: 'Team plan' },
  { id: 'player', label: 'Player plan' },
]

const EMPTY_FORM: PlanRequest = { own_team: '', opponent: '', venue: '', date: '' }

function detailText(body: unknown, status: number): string {
  const detail = (body as { detail?: unknown })?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return 'Check the form: pick an opponent, a venue and a date.'
  return `Request failed (${status}).`
}

export default function GamePlan() {
  const { user, ready, game_plans, refresh } = useAuth()
  const options = useApi<Options>('/api/gameplan/options')
  const [form, setForm] = useState<PlanRequest>(EMPTY_FORM)
  const [events, setEvents] = useState<StreamEvent[]>([])
  const [busy, setBusy] = useState(false)
  const [stop, setStop] = useState<Stop | null>(null)
  const [inputsAt, setInputsAt] = useState<number | null>(null)
  const [dataOnly, setDataOnly] = useState(false)
  const [pageIds, setPageIds] = useState<Record<string, number>>({})
  const abort = useRef<AbortController | null>(null)
  const [params, setParams] = useSearchParams()
  const tab: Tab = params.get('tab') === 'player' ? 'player' : 'team'
  const setTab = (t: Tab) => setParams(t === 'player' ? { tab: 'player' } : {}, { replace: true })

  useEffect(() => () => abort.current?.abort(), [])

  const loadPageIds = useCallback((e: InputsEvent, signal: AbortSignal) => {
    const ids = [...new Set([...e.data.batters, ...e.data.bowlers].map((p) => p.player_id))].slice(0, 40)
    if (!ids.length) return
    getFresh<{ ids: Record<string, number> }>(`/api/gameplan/page-ids?ids=${ids.join(',')}`)
      .then((r) => !signal.aborted && setPageIds(r.ids))
      .catch(() => undefined) // no links, the Evidence rows still show the cells
  }, [])

  const submit = useCallback(
    async (wantDataOnly: boolean) => {
      abort.current?.abort()
      const ctl = new AbortController()
      abort.current = ctl
      setEvents([])
      setStop(null)
      setPageIds({})
      setInputsAt(null)
      setDataOnly(wantDataOnly)
      setBusy(true)
      try {
        const response = await fetch('/api/gameplan', {
          method: 'POST',
          signal: ctl.signal,
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'crease' },
          body: JSON.stringify({
            opponent: form.opponent,
            venue: form.venue,
            date: form.date,
            own_team: form.own_team || null,
            data_only: wantDataOnly,
          }),
        })
        if (!response.ok) {
          const body = await response.json().catch(() => ({}))
          setStop(response.status === 429 ? { kind: 'quota' } : { kind: 'request', status: response.status, message: detailText(body, response.status) })
          return
        }
        let ended = false
        for await (const ev of readStream(response)) {
          if (ctl.signal.aborted) return
          if (ev.stage === 'wait') continue // heartbeat only
          if (ev.stage === 'plan' || ev.stage === 'error') ended = true
          if (ev.stage === 'inputs') {
            setInputsAt(Date.now())
            loadPageIds(ev, ctl.signal)
          }
          setEvents((list) => [...list, ev])
        }
        if (!ended) setStop({ kind: 'request', status: null, message: 'The connection closed before the plan was ready. Try again.' })
        refresh()
      } catch (err) {
        if (ctl.signal.aborted) return
        const offline = typeof navigator !== 'undefined' && !navigator.onLine
        setStop({ kind: 'request', status: null, message: offline ? 'You are offline. Connect and try again.' : `The plan stream broke (${(err as Error).message}). Try again.` })
      } finally {
        if (abort.current === ctl) setBusy(false)
      }
    },
    [form, loadPageIds, refresh],
  )

  const inputs = events.find((e): e is InputsEvent => e.stage === 'inputs')
  const plan = events.find((e): e is PlanEvent => e.stage === 'plan')
  const failed = events.find((e): e is ErrorEvent => e.stage === 'error')
  const started = busy || events.length > 0
  const asked = plan?.questions?.length ? plan.questions : questionsFromEvents(events)

  return (
    <Page className="py-6">
      <p className="label text-[11px] text-volt">Game plan</p>
      <div className="mt-2 flex items-center gap-1">
        <h1 className="display text-[44px] uppercase lg:text-[80px]">{tab === 'player' ? 'Plan v a batter' : 'Plan a match'}</h1>
        <InfoTip label={tab === 'player' ? 'About the player plan' : 'About the game plan'}>
          {tab === 'player'
            ? 'A plan against one batter: how he scores and gets out, by bowler kind and phase, the opponent’s bowlers, the ground, and match reports. Only data from before the match date is used.'
            : 'Pick the opponent, the ground and the match date. Crease reads only data from before that date: their likely XI, where each batter is weakest, their bowlers by phase, and the ground’s record.'}
        </InfoTip>
      </div>
      <div className="mt-3">
        <SubTabs tabs={TABS} active={tab} onChange={setTab} />
      </div>
      {ready && !user ? (
        <div className="mt-6 bg-surface p-5">
          <p>Sign in to make a game plan.</p>
          <Link
            to={`/signin?next=${encodeURIComponent(tab === 'player' ? '/gameplan?tab=player' : '/gameplan')}`}
            className="display mt-3 inline-flex h-12 items-center bg-volt px-5 text-[22px] text-ink uppercase"
          >
            Sign in
          </Link>
        </div>
      ) : tab === 'player' ? (
        <PlayerPlan options={options.data} quota={game_plans} refresh={refresh} />
      ) : (
        <>
          <PlanForm
            options={options.data}
            optionsError={options.error}
            value={form}
            onChange={setForm}
            onSubmit={submit}
            busy={busy}
            quota={game_plans}
          />
          {options.error && (
            <div role="alert" className="mt-4 border border-orange p-4 text-sm text-orange">
              Could not load the team and ground lists ({options.error}). Reload the page in a minute.
            </div>
          )}
        </>
      )}

      {tab === 'team' && (
        <>
          {stop?.kind === 'quota' && <QuotaNotice limit={game_plans?.limit ?? null} onDataOnly={() => submit(true)} />}
          {stop?.kind === 'request' && <RequestNotice status={stop.status} message={stop.message} />}

          {started && !stop && (
            <WaitSteps
              inputsMs={inputs ? inputs.ms : null}
              inputsAt={inputsAt}
              model={inputs?.model ?? !dataOnly}
              analyst={!!inputs?.analyst}
              finished={!!plan}
              failed={!!failed || (!busy && !plan)}
              totalMs={plan ? plan.ms : null}
            />
          )}
          {inputs?.analyst && <Questions items={asked} live={busy && !plan} />}
          {inputs && <XiNotice e={inputs} />}
          {plan && <PlanNotice e={plan} onRetry={() => submit(false)} />}
          {failed && <ErrorNotice e={failed} onRetry={() => submit(false)} />}
          {plan && inputs && <PlanCards plan={plan.plan} inputs={inputs} pageIds={pageIds} />}
          {inputs && <DataView e={inputs} />}

          {!started && !stop && user && (
            <div className="mt-8">
              <Empty>Pick the teams, the ground and the date, then press Make plan.</Empty>
            </div>
          )}
        </>
      )}
    </Page>
  )
}
