// The plan: one card per item, grouped Toss and conditions -> Phase plan -> Batters (batting order) -> Threats.
// Each card shows a big figure from its evidence numbers, a sample label, tags, the text and its evidence cells.
import { Link } from 'react-router-dom'
import { contextLine, figure, NUMBER_NAMES, parseCell, phaseName, sampleLabel } from './figures'
import type { InputsEvent, Plan, PlanItem } from './types'

const SECTIONS: { key: string; title: string; types: PlanItem['type'][] }[] = [
  { key: 'ground', title: 'Toss and conditions', types: ['toss', 'conditions'] },
  { key: 'phase', title: 'Phase plan', types: ['phase'] },
  { key: 'batters', title: 'Their batters', types: ['weakness'] },
  { key: 'threats', title: 'Their threats', types: ['threat'] },
]

const EDGE: Record<PlanItem['type'], string> = {
  weakness: 'border-purple',
  threat: 'border-orange',
  phase: 'border-blue',
  toss: 'border-green',
  conditions: 'border-green',
}

type Names = Map<number, string>

function names(inputs: InputsEvent): Names {
  const out: Names = new Map()
  for (const b of inputs.data.batters) if (b.name) out.set(b.player_id, b.name)
  for (const w of inputs.data.bowlers) if (w.name) out.set(w.player_id, w.name)
  return out
}

function ownNames(inputs: InputsEvent): Names {
  return new Map((inputs.data.own_bowlers ?? []).filter((w) => w.name).map((w) => [w.player_id, w.name as string]))
}

/** Items of one section, in the order the section needs. The model's batter cards keep its order (most important
 * first); the rules' batter cards follow the batting order. */
function ordered(plan: Plan, inputs: InputsEvent, types: PlanItem['type'][]): PlanItem[] {
  const items = plan.items.filter((it) => types.includes(it.type))
  if (types[0] === 'weakness' && plan.writer !== 'model') {
    const order = plan.top_order ?? inputs.data.batters.map((b) => b.player_id)
    const at = (pid?: number) => {
      const i = pid === undefined ? -1 : order.indexOf(pid)
      return i < 0 ? 99 : i
    }
    return items.map((it, i) => ({ it, i })).sort((a, b) => at(a.it.player_id) - at(b.it.player_id) || a.i - b.i).map((x) => x.it)
  }
  if (types[0] === 'phase') return [...items].sort((a, b) => (a.phase ?? 0) - (b.phase ?? 0))
  return items
}

function years(inputs: InputsEvent): string {
  const from = inputs.window.from.slice(0, 4)
  const to = inputs.date.slice(0, 4)
  return `from=${from}&to=${to}`
}

/** "Show the balls": the Matchups page for a batter card, the bowling page for a threat card. Only when the player
 * is on the stat pages (pageIds maps the warehouse ID to the stat-page ID). */
function ballsLink(it: PlanItem, inputs: InputsEvent, pageIds: Record<string, number>) {
  const first = it.evidence[0]
  if (!first || it.player_id === undefined) return null
  const pageId = pageIds[String(it.player_id)]
  if (!pageId) return null
  const cell = parseCell(first.cell_id)
  if (cell.family === 'bat') {
    const comp = cell.ipl ? 'comp=IPL&' : ''
    return {
      to: `/matchups/${pageId}?${comp}${years(inputs)}`,
      label: `Show the balls: ${cell.kind}, ${phaseName(cell.phase)}`,
      note: `Matchups shows raw strike rates for ${cell.ipl ? 'IPL' : 'all T20'} ${inputs.window.from.slice(0, 4)}–${inputs.date.slice(0, 4)}, by bowling type and phase. It does not shrink or compare with expected.`,
    }
  }
  if (cell.family === 'bowl') {
    return {
      to: `/players/${pageId}?view=bowling&${years(inputs)}`,
      label: 'Show the balls: bowling page',
      note: `Raw bowling numbers for all T20 ${inputs.window.from.slice(0, 4)}–${inputs.date.slice(0, 4)}.`,
    }
  }
  return null
}

function SmallTag({ children, tone = 'muted' }: { children: string; tone?: 'muted' | 'amber' | 'volt' }) {
  const color = tone === 'amber' ? 'border-amber text-amber' : tone === 'volt' ? 'border-volt text-volt' : 'border-line-strong text-muted'
  return <span className={`label inline-block border px-1.5 py-0.5 text-[9px] ${color}`}>{children}</span>
}

function PhaseRows({ it, who, own }: { it: PlanItem; who: Names; own: Names }) {
  return (
    <ul className="mt-2 space-y-1 text-[13px]">
      {it.evidence.map((e) => {
        const c = parseCell(e.cell_id)
        const n = e.numbers
        if (c.family === 'bat') {
          return (
            <li key={e.cell_id} className="flex justify-between gap-3 border-t border-line pt-1">
              <span>{(c.playerId !== undefined && who.get(c.playerId)) || 'Batter'}</span>
              <span className="shrink-0 text-muted">
                SR {n.sr_shrunk} vs {n.expected_sr} · {n.balls} b
              </span>
            </li>
          )
        }
        if (c.family === 'own') {
          return (
            <li key={e.cell_id} className="flex justify-between gap-3 border-t border-line pt-1">
              <span>Your {(c.playerId !== undefined && own.get(c.playerId)) || 'bowler'}</span>
              <span className="shrink-0 text-muted">
                Econ {n.economy} vs {n.expected_economy} · {n.balls} b
              </span>
            </li>
          )
        }
        return null
      })}
    </ul>
  )
}

function Card({ it, inputs, pageIds, who, own }: { it: PlanItem; inputs: InputsEvent; pageIds: Record<string, number>; who: Names; own: Names }) {
  const fig = figure(it)
  const sample = sampleLabel(it)
  const ctx = contextLine(it)
  const name = it.player_id !== undefined ? who.get(it.player_id) : undefined
  const kicker =
    it.type === 'weakness'
      ? [name, it.no_clear_weakness ? 'no clear weakness · best match-up' : ctx].filter(Boolean).join(' · ')
      : it.type === 'threat'
        ? [name, ctx].filter(Boolean).join(' · ')
        : it.type === 'phase'
          ? phaseName(it.phase)
          : it.type === 'toss'
            ? 'Toss'
            : 'Conditions'
  const link = ballsLink(it, inputs, pageIds)
  return (
    <article className={`border-l-4 bg-surface p-4 ${it.no_clear_weakness ? 'border-line-strong' : EDGE[it.type]}`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p className="label text-[10px] text-muted">{kicker}</p>
        <div className="flex flex-wrap gap-1">
          {it.low_sample && <SmallTag tone="amber">Low sample</SmallTag>}
          <SmallTag tone={it.text_source === 'model' ? 'volt' : 'muted'}>{it.text_source === 'model' ? 'Written by AI' : 'Written by code'}</SmallTag>
        </div>
      </div>
      {fig && (
        <div className="mt-2">
          <p className="display text-[44px] leading-none uppercase sm:text-[52px]">
            {fig.big}
            {fig.unit && <span className="ml-2 text-[20px] text-muted normal-case">{fig.unit}</span>}
          </p>
          {fig.vs && <p className="mt-1 text-[15px] font-semibold">{fig.vs}</p>}
          {fig.extra && <p className="text-[13px] text-muted">{fig.extra}</p>}
        </div>
      )}
      {sample && <p className="label mt-2 text-[10px] text-muted">{sample}</p>}
      {it.type === 'phase' && <PhaseRows it={it} who={who} own={own} />}
      <p className="mt-3 text-[14px] leading-snug">{it.text}</p>
      {link && (
        <div className="mt-3">
          <Link to={link.to} target="_blank" className="label inline-flex min-h-11 items-center text-[11px] text-volt underline underline-offset-4">
            {link.label} (new tab) →
          </Link>
          <p className="text-[11px] text-muted">{link.note}</p>
        </div>
      )}
      <details className="mt-2">
        <summary className="label flex min-h-11 cursor-pointer items-center text-[10px] text-muted">
          Evidence · {it.evidence.length} cell{it.evidence.length === 1 ? '' : 's'}
        </summary>
        <ul className="space-y-2 pb-1 text-[12px]">
          {it.evidence.map((e) => (
            <li key={e.cell_id}>
              <code className="font-mono text-[11px] text-four-blue">{e.cell_id}</code>
              {e.question ? (
                <p className="text-muted">
                  <span className="font-semibold text-ink">Asked:</span> {e.question}
                  {e.answer ? <> · {e.answer}</> : null}
                </p>
              ) : (
              <p className="text-muted">
                {Object.entries(e.numbers)
                  .map(([k, v]) => `${NUMBER_NAMES[k] ?? k} ${v}`)
                  .join(' · ')}
              </p>
              )}
            </li>
          ))}
        </ul>
      </details>
    </article>
  )
}

export default function PlanCards({ plan, inputs, pageIds }: { plan: Plan; inputs: InputsEvent; pageIds: Record<string, number> }) {
  const who = names(inputs)
  const own = ownNames(inputs)
  const anyModel = plan.items.some((it) => it.text_source === 'model')
  const byModel = plan.writer === 'model'
  return (
    <section className="mt-8" aria-labelledby="plan-title">
      <div className="bg-blue p-4 lg:p-6">
        <p className="label text-[11px] text-white/80">
          Game plan · {inputs.opponent} at {inputs.venue} · {inputs.date}
        </p>
        <h2 id="plan-title" className="display mt-2 text-[40px] uppercase lg:text-[64px]">
          The plan
        </h2>
        <p className="mt-2 max-w-[760px] text-[14px]">
          Every number on these cards comes from the data cells shown under Evidence.{' '}
          {byModel
            ? 'The AI chose the points and wrote this plan from the data. Code checked every card: a number that is not in the card’s cells, an ID or a date removes the card.'
            : anyModel
              ? 'Model text is checked against its own card: a number that is not in the card’s cells, an ID or a date is rejected, and the card keeps the data text.'
              : 'Code chose the points by fixed rules and wrote every card from those numbers, with no model.'}
        </p>
        <p className="mt-2 text-[12px] text-white/80">
          SR = strike rate shrunk toward the batter’s own level (60-ball prior). Expected = the league rate for the same
          competition, season, bowler kind and phase. Data from {inputs.window.from} to the day before the match.
        </p>
      </div>
      {plan.summary && (
        <div className="mt-4 border-l-4 border-volt bg-surface p-4">
          <p className="label text-[10px] text-muted">The plan in brief · Written by AI</p>
          <p className="mt-2 text-[16px] leading-snug">{plan.summary.text}</p>
        </div>
      )}
      {SECTIONS.map((s) => {
        const items = ordered(plan, inputs, s.types)
        if (!items.length) return null
        return (
          <div key={s.key} className="mt-6">
            <h3 className="display text-[28px] uppercase lg:text-[36px]">{s.title}</h3>
            <div className="mt-3 grid gap-3 lg:grid-cols-2">
              {items.map((it) => (
                <Card key={it.id} it={it} inputs={inputs} pageIds={pageIds} who={who} own={own} />
              ))}
            </div>
          </div>
        )
      })}
    </section>
  )
}
