// The staged wait: reading the data, writing the plan (live seconds), checking every number.
import { useEffect, useState } from 'react'

type State = 'wait' | 'run' | 'done' | 'skip' | 'stop'

function Step({ state, title, detail }: { state: State; title: string; detail?: string }) {
  const mark = state === 'done' ? '✓' : state === 'run' ? '…' : state === 'skip' ? '–' : state === 'stop' ? '×' : ''
  const color = state === 'done' || state === 'run' ? 'text-fg' : 'text-muted'
  return (
    <li className="flex min-h-11 items-center gap-3 border-t border-line py-2 first:border-t-0">
      <span
        aria-hidden="true"
        className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full border-[1.5px] text-[14px] font-bold ${
          state === 'done' ? 'border-volt bg-volt text-ink' : state === 'run' ? 'border-mark text-fg' : 'border-line-strong text-muted'
        }`}
      >
        {mark}
      </span>
      <span className={`text-[15px] ${color}`}>
        {title}
        {detail && <span className="ml-2 text-[13px] text-muted">{detail}</span>}
      </span>
    </li>
  )
}

/** Seconds since `from` (ms timestamp), updated every 0.5 s while `live`. */
function useSeconds(from: number | null, live: boolean): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!live) return
    const t = window.setInterval(() => setNow(Date.now()), 500)
    return () => window.clearInterval(t)
  }, [live])
  return from === null ? 0 : Math.max(0, Math.floor((now - from) / 1000))
}

export default function WaitSteps({
  inputsMs,
  inputsAt,
  model,
  analyst = false,
  finished,
  failed,
  totalMs,
}: {
  /** server time to read the data (inputs.ms), null until the inputs arrive */
  inputsMs: number | null
  /** browser time the inputs arrived */
  inputsAt: number | null
  /** the model will write the text */
  model: boolean
  /** the model asks its own questions first (longer) */
  analyst?: boolean
  /** the plan arrived */
  finished: boolean
  /** the run stopped with an error */
  failed: boolean
  /** plan.ms when finished */
  totalMs: number | null
}) {
  const writing = inputsMs !== null && !finished && !failed
  const seconds = useSeconds(inputsAt, writing)
  const read: State = inputsMs !== null ? 'done' : failed ? 'stop' : 'run'
  const write: State = inputsMs === null ? (failed ? 'stop' : 'wait') : finished ? (model ? 'done' : 'skip') : failed ? 'stop' : 'run'
  const check: State = finished ? 'done' : failed ? 'stop' : 'wait'
  return (
    <section className="card card-pad mt-6" aria-live="polite" aria-label="Plan progress">
      <ol>
        <Step state={read} title="Reading the data" detail={inputsMs !== null ? `(${(inputsMs / 1000).toFixed(1)} s)` : undefined} />
        <Step
          state={write}
          title={model ? (analyst ? 'Asking questions and writing the plan' : 'Writing the plan') : 'Writing the plan: data-only text, no model'}
          detail={
            write === 'run'
              ? model
                ? `${seconds} s · usually ${analyst ? '1.5-4 min' : '1-2 min'}`
                : undefined
              : model && write === 'wait'
                ? `(usually ${analyst ? '1.5-4 min' : '1-2 min'})`
                : undefined
          }
        />
        <Step state={check} title="Checking every number" />
      </ol>
      {finished && totalMs !== null && <p className="mt-2 text-xs text-muted">Done in {(totalMs / 1000).toFixed(1)} s.</p>}
    </section>
  )
}
