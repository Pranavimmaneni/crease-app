// Analyst mode (Pranav, 5 Dec 2026): the questions the AI asked through Ask, and the answers it got.
// While the plan runs, the list grows from the stream; when the plan is ready it comes from plan.questions.
import { Link } from 'react-router-dom'
import type { Question } from './types'

const STATUS: Record<string, string> = {
  answered: 'Answered',
  no_rows: 'No data',
  refused: 'Not answered',
  failed: 'Failed',
}

export default function Questions({ items, live }: { items: Question[]; live: boolean }) {
  if (!items.length && !live) return null
  return (
    <section className="card card-pad mt-6" aria-live="polite" aria-labelledby="questions-title">
      <h2 id="questions-title" className="label text-[12px]">
        Questions the AI asked{items.length ? ` · ${items.length}` : ''}
      </h2>
      <p className="mt-1 text-xs text-muted">
        Each question went through Ask: the numbers come from SQL and were checked. The plan cites the answers it uses
        (A1, A2 …).
      </p>
      {!items.length && <p className="mt-3 text-sm text-muted">The AI is reading the data and choosing its questions…</p>}
      <ol className="mt-3 space-y-3">
        {items.map((q, i) => (
          <li key={q.id ?? `q${i}`} className="border-t border-line pt-2">
            <p className="text-[14px] font-semibold">
              {q.id && <span className="mr-2 font-mono text-[12px] text-four-blue">{q.id}</span>}
              {q.question}
            </p>
            {q.status ? (
              <p className="mt-1 text-[13px]">
                <span className={`label mr-2 text-[11px] ${q.status === 'answered' ? 'text-volt' : 'text-amber'}`}>{STATUS[q.status] ?? q.status}</span>
                {q.text}
              </p>
            ) : (
              <p className="mt-1 text-[13px] text-muted">Asking…</p>
            )}
            <Link to={`/ask?q=${encodeURIComponent(q.question)}`} target="_blank" className="label inline-flex min-h-11 items-center text-[11px] text-muted underline underline-offset-4 hover:text-fg">
              Open in Ask (new tab) →
            </Link>
          </li>
        ))}
      </ol>
    </section>
  )
}

/** The question list from the stream: each 'ask' event adds a question, each 'answer' event fills it. */
export function questionsFromEvents(events: { stage: string }[]): Question[] {
  const out: Question[] = []
  for (const e of events as (Question & { stage: string })[]) {
    if (e.stage === 'ask') out.push({ question: e.question })
    if (e.stage === 'answer') {
      const open = out.find((q) => !q.status && q.question === e.question)
      const filled = { id: e.id, question: e.question, status: e.status, text: e.text, source: e.source }
      if (open) Object.assign(open, filled)
      else out.push(filled)
    }
  }
  return out
}
