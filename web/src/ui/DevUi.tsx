// /dev/ui (admin only): the 4 chart types and the UI kit on one page (plan v4 P-1, P-2).
// The charts and every number here come from /api/viz/samples (SQL on the warehouse).
import { useState } from 'react'
import Chart from '../charts/Chart'
import { specRows, type ChartSpec } from '../charts/chartData'
import type { Mode } from '../charts/theme'
import { Page } from '../components/ui'
import { useApi } from '../lib/api'
import { useAuth } from '../lib/auth'
import { Badge, Details, InfoTip, ShowMore, SummaryCard } from './index'

interface Sample {
  kind: string
  spec: ChartSpec | null
  why: string
}

function num(v: unknown, digits = 2): string {
  return typeof v === 'number' ? v.toLocaleString('en-US', { maximumFractionDigits: digits }) : '–'
}

export default function DevUi() {
  const auth = useAuth()
  const admin = auth.user?.role === 'admin'
  const samples = useApi<{ charts: Sample[] }>(admin ? '/api/viz/samples' : null)
  const [mode, setMode] = useState<Mode>('dark')
  if (!auth.ready) return null
  if (!admin)
    return (
      <Page className="py-10">
        <p className="text-muted">This page is for admins.</p>
      </Page>
    )
  const charts = samples.data?.charts ?? []
  const bar = charts.find((c) => c.kind === 'bar')?.spec
  const barRows = bar ? specRows(bar) : []
  const top = barRows[0]
  const meta = bar?.usermeta?.crease
  return (
    <Page className="flex flex-col gap-6 py-6">
      <h1 className="display text-[40px] uppercase">UI kit</h1>
      <div className="flex gap-2" role="group" aria-label="Chart theme">
        {(['dark', 'light'] as const).map((m) => (
          <button
            key={m}
            type="button"
            aria-pressed={mode === m}
            onClick={() => setMode(m)}
            className={`label h-11 border px-3 text-[11px] ${mode === m ? 'border-volt bg-volt text-ink' : 'border-line-strong'}`}
          >
            {m}
          </button>
        ))}
      </div>

      {top && meta && (
        <SummaryCard
          kicker="Summary card"
          badges={<Badge tone="data">{meta.caption.split(' · ')[0]}</Badge>}
          stats={[
            { value: num(top.strike_rate), label: `SR v ${String(top.bowling_type)}`, badge: top._low ? <Badge tone="low">Low sample</Badge> : undefined },
            { value: num(top.balls, 0), label: 'Balls' },
            { value: String(barRows.length), label: 'Bowling types' },
          ]}
          sentence="One sentence that says what the numbers mean. Everything else goes under Details."
          action={<button type="button" className="label h-11 bg-volt px-4 text-[11px] text-ink">Main action</button>}
        />
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="low">Low sample</Badge>
        <Badge tone="estimate">Estimate</Badge>
        <Badge tone="data">Data to date</Badge>
        <Badge tone="info">Info</Badge>
        <Badge tone="good">Checked</Badge>
        <Badge tone="warn">Check failed</Badge>
        <InfoTip label="How we count strike rate">
          Strike rate = runs × 100 / balls faced. Balls faced leave out wides; no-balls count. Super overs are not
          in any stat.
        </InfoTip>
      </div>

      {samples.loading && <p className="text-muted">Loading charts…</p>}
      <div className="grid gap-4 lg:grid-cols-2">
        {charts.map((c) =>
          c.spec ? (
            <Chart key={c.kind} spec={c.spec} mode={mode} />
          ) : (
            <p key={c.kind} role="status" className="border border-dashed border-line-strong p-4 text-sm text-muted">
              No {c.kind} chart: {c.why}
            </p>
          ),
        )}
      </div>

      <Details summary="Details" count={barRows.length}>
        <ShowMore
          items={barRows}
          className="flex flex-col gap-1"
          render={(r) => (
            <span className="flex justify-between bg-surface px-3 py-2 text-sm">
              <span>{String(r.bowling_type)}</span>
              <span className="tabular-nums">{num(r.strike_rate)}</span>
            </span>
          )}
        />
      </Details>
    </Page>
  )
}
