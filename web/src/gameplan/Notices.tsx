// Error and edge states. Each names the reason and says whether the plan was counted.
import type { ReactNode } from 'react'
import type { ErrorEvent, PlanEvent } from './types'

// Reasons from api/app/routers/gameplan.py. The plan is always the data-only (rules) plan for these.
const PLAN_REASON: Record<string, string> = {
  daily_quota: 'Model daily limit reached',
  rate_limit: 'Model busy this minute',
  server: 'Model server error',
  network: 'Model not reached',
  timeout: 'Model timed out',
  no_model: 'No model key',
  auth: 'Model key refused',
  config: 'Model not set up',
  bad_request: 'Model refused the request',
  rejected: 'Model plan failed the number check',
  no_submit: 'Model stopped early',
  spend_cap: 'App spend limit reached',
  data_only: 'Data-only plan',
}

const RETRY = new Set(['rate_limit', 'server', 'network', 'timeout', 'no_submit', 'data', 'error'])

function Box({ tone, title, sub, children, actions }: { tone: 'amber' | 'orange' | 'line'; title: string; sub?: string; children?: ReactNode; actions?: ReactNode }) {
  // A card with a 4 px left line: warn for a note, red for an error (ErrorBox look).
  const border = tone === 'amber' ? 'border-l-warn' : tone === 'orange' ? 'border-l-red' : 'border-l-line-strong'
  const color = tone === 'amber' ? 'text-amber' : tone === 'orange' ? 'text-orange' : 'text-muted'
  return (
    <div role={tone === 'orange' ? 'alert' : 'status'} className={`card mt-6 border-l-4 p-4 text-sm lg:px-[22px] ${border}`}>
      <p className={`label text-[11px] ${color}`}>{title}</p>
      {sub && <p className="mt-1 text-[15px] font-semibold">{sub}</p>}
      {children && <div className="mt-1 text-muted">{children}</div>}
      {actions && <div className="mt-4 flex flex-wrap gap-2">{actions}</div>}
    </div>
  )
}

export function ActionButton({ onClick, children, primary = false }: { onClick: () => void; children: ReactNode; primary?: boolean }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`btn ${primary ? 'btn-primary' : 'btn-secondary'}`}
    >
      {children}
    </button>
  )
}

/** The note above a plan that did not get model text. */
export function PlanNotice({ e, onRetry }: { e: PlanEvent; onRetry: () => void }) {
  if (!e.reason) return null
  const title = PLAN_REASON[e.reason] ?? `Model failed (${e.reason})`
  const sub = e.reason === 'data_only' ? 'Data-only plan, as you asked. Not counted.' : `Data-only plan shown, not counted.`
  return (
    <Box
      tone={e.reason === 'data_only' ? 'line' : 'amber'}
      title={title}
      sub={sub}
      actions={RETRY.has(e.reason) ? <ActionButton onClick={onRetry}>Try the model again</ActionButton> : undefined}
    >
      {e.message}
    </Box>
  )
}

/** The data could not be read: no plan. */
export function ErrorNotice({ e, onRetry }: { e: ErrorEvent; onRetry: () => void }) {
  return (
    <Box
      tone="orange"
      title={e.reason === 'data' ? 'Data error' : 'Plan failed'}
      sub={e.counted === false ? 'No plan. Not counted.' : 'No plan.'}
      actions={<ActionButton onClick={onRetry}>Try again</ActionButton>}
    >
      {e.message}
    </Box>
  )
}

/** HTTP 429 from POST /api/gameplan, or no plans left before the user presses the button. */
export function QuotaNotice({ limit, onDataOnly }: { limit: number | null; onDataOnly: () => void }) {
  return (
    <Box
      tone="amber"
      title="Quota reached"
      sub={`You have used ${limit === null ? 'all your' : `all ${limit}`} game plans for today.`}
      actions={
        <ActionButton primary onClick={onDataOnly}>
          Make the data-only plan
        </ActionButton>
      }
    >
      The data-only plan is free: code picks the points from the numbers by fixed rules and writes the text, with no
      model. Your plans reset tomorrow.
    </Box>
  )
}

/** Any other request failure (unknown team, signed out, server down). */
export function RequestNotice({ status, message }: { status: number | null; message: string }) {
  const title = status === 401 ? 'Signed out' : status === 400 || status === 422 ? 'Check the form' : status === null ? 'No connection' : 'Request failed'
  return (
    <Box tone="orange" title={title}>
      {message}
    </Box>
  )
}
