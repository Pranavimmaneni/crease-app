// UI kit for the declutter rules (plan v4 U1, P-2). Rules in docs/ui_rules.md.
// Crease look: square corners, no shadows, no gradients, label type for small caps text.
// The limits are in the types: a SummaryCard has at most 3 numbers and 1 sentence; ShowMore shows 5.
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'

// ---------------------------------------------------------------- Badge

const BADGE = {
  low: 'border-dashed border-line-strong text-muted', // Low sample
  estimate: 'border-amber text-amber', // Estimate, model value
  data: 'border-line-strong text-muted', // Data to 25 Oct
  info: 'border-blue text-four-blue',
  good: 'border-green text-paper',
  warn: 'border-orange text-orange',
} as const

export type BadgeTone = keyof typeof BADGE

/** A small label in place of a sentence: "Low sample", "Estimate", "Data to 25 Oct". Never colour alone. */
export function Badge({ tone = 'info', children, title }: { tone?: BadgeTone; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={`label inline-flex items-center border px-1.5 py-0.5 text-[9px] leading-none ${BADGE[tone]}`}>
      {children}
    </span>
  )
}

// ---------------------------------------------------------------- StatTile

export interface Stat {
  value: string
  label: string
  /** e.g. <Badge tone="low">Low sample</Badge> */
  badge?: ReactNode
}

/** One number with its label. The value is a string the page made from an API number. */
export function StatTile({ value, label, badge, accent = false }: Stat & { accent?: boolean }) {
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <span className={`display text-[34px] lg:text-[44px] ${accent ? 'text-volt' : ''}`}>{value}</span>
      <span className="label flex flex-wrap items-center gap-1.5 text-[10px] text-muted">
        {label}
        {badge}
      </span>
    </div>
  )
}

// ---------------------------------------------------------------- SummaryCard

type UpToThree<T> = [T] | [T, T] | [T, T, T]

/** The first thing on a screen: a kicker, at most 3 numbers, 1 sentence and 1 main action. */
export function SummaryCard({
  kicker,
  stats,
  sentence,
  badges,
  action,
  tone = 'surface',
}: {
  kicker: ReactNode
  stats?: UpToThree<Stat>
  sentence?: string
  badges?: ReactNode
  action?: ReactNode
  tone?: 'surface' | 'blue'
}) {
  const bg = tone === 'blue' ? 'bg-blue text-white' : 'bg-surface text-paper'
  return (
    <section className={`p-4 lg:p-6 ${bg}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="label text-[11px]">{kicker}</p>
        {badges && <div className="flex flex-wrap gap-1.5">{badges}</div>}
      </div>
      {stats && (
        <div className={`mt-3 grid gap-4 ${stats.length === 3 ? 'grid-cols-3' : stats.length === 2 ? 'grid-cols-2' : 'grid-cols-1'}`}>
          {stats.map((s) => (
            <StatTile key={s.label} {...s} />
          ))}
        </div>
      )}
      {sentence && <p className="mt-3 max-w-[60ch] text-[15px] leading-snug">{sentence}</p>}
      {action && <div className="mt-4">{action}</div>}
    </section>
  )
}

// ---------------------------------------------------------------- Details

/** Everything that is not the summary. Closed by default; native <details>, so it works with no JS. */
export function Details({
  summary = 'Details',
  children,
  open = false,
  count,
}: {
  summary?: ReactNode
  children: ReactNode
  open?: boolean
  /** e.g. the number of rows inside: "Details (12)" */
  count?: number
}) {
  return (
    <details className="group border-t border-line" open={open || undefined}>
      <summary className="label flex min-h-11 cursor-pointer list-none items-center justify-between gap-2 text-[11px] [&::-webkit-details-marker]:hidden">
        <span>
          {summary}
          {count !== undefined && <span className="ml-1 text-muted">({count})</span>}
        </span>
        <span aria-hidden="true" className="text-muted transition-transform group-open:rotate-180">
          ▾
        </span>
      </summary>
      <div className="pb-4">{children}</div>
    </details>
  )
}

// ---------------------------------------------------------------- ShowMore

/** A list that shows `limit` items (5 by default) and a "Show more" button for the rest. */
export function ShowMore<T>({
  items,
  render,
  limit = 5,
  label = 'Show more',
  className = '',
}: {
  items: T[]
  render: (item: T, index: number) => ReactNode
  limit?: number
  label?: string
  className?: string
}) {
  const [all, setAll] = useState(false)
  const shown = all ? items : items.slice(0, limit)
  const listId = useId()
  return (
    <div>
      <ul id={listId} className={className}>
        {shown.map((item, i) => (
          <li key={i}>{render(item, i)}</li>
        ))}
      </ul>
      {items.length > limit && (
        <button
          type="button"
          aria-expanded={all}
          aria-controls={listId}
          onClick={() => setAll((v) => !v)}
          className="label mt-2 min-h-11 border border-line-strong px-3 text-[10px]"
        >
          {all ? 'Show less' : `${label} (${items.length - limit})`}
        </button>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- InfoTip

/** An "i" button for method and licence text. A popover on desktop, a bottom sheet on a phone. */
export function InfoTip({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  const panel = useRef<HTMLDivElement>(null)
  const id = useId()
  useEffect(() => {
    if (!open) return
    panel.current?.focus()
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && close()
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node
      if (!panel.current?.contains(t) && !button.current?.contains(t)) close()
    }
    document.addEventListener('keydown', onKey)
    document.addEventListener('pointerdown', onDown)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('pointerdown', onDown)
    }
  }, [open])
  function close() {
    setOpen(false)
    button.current?.focus()
  }
  return (
    <span className="relative inline-flex align-middle">
      <button
        ref={button}
        type="button"
        aria-label={`About: ${label}`}
        aria-expanded={open}
        aria-controls={id}
        onClick={() => (open ? close() : setOpen(true))}
        className="inline-flex h-11 w-11 items-center justify-center text-muted hover:text-paper"
      >
        <span aria-hidden="true" className="flex h-5 w-5 items-center justify-center border border-current font-mono text-[12px] italic">
          i
        </span>
      </button>
      {open && (
        <div
          ref={panel}
          id={id}
          role="dialog"
          aria-label={label}
          tabIndex={-1}
          className="fixed inset-x-0 bottom-0 z-50 max-h-[70vh] overflow-y-auto border-t-2 border-volt bg-surface p-4 text-[14px] text-paper outline-none sm:absolute sm:inset-x-auto sm:bottom-auto sm:top-full sm:left-0 sm:w-80 sm:border sm:border-line-strong"
        >
          <div className="mb-2 flex items-center justify-between gap-2">
            <p className="label text-[11px]">{label}</p>
            <button type="button" onClick={close} className="label min-h-11 px-2 text-[10px] text-muted">
              Close
            </button>
          </div>
          <div className="leading-snug">{children}</div>
        </div>
      )}
    </span>
  )
}
