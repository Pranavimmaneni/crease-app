// <Chart spec={...} /> draws a chart spec from the API (api/app/viz/spec.py) with vega-embed (plan v4 P-1).
// - The spec has the SQL rows and no colours; the theme (dark or light) comes from theme.ts.
// - No actions menu. Width follows the box. Tooltips on hover and tap.
// - Title, caption (data date, low-sample note) and the "Show table" view are plain HTML, so screen readers
//   and copy-paste get the same numbers. The figure's aria-label is the spec's description (code-made).
// - "PNG" saves the chart as drawn (2x).
// vega-embed loads only when a chart is on the page (it is a big package).
import { useEffect, useId, useRef, useState } from 'react'
import type { Result } from 'vega-embed'
import { formatCell, specRows, type ChartMeta, type ChartSpec, type Row } from './chartData'
import { useTheme } from '../lib/theme'
import { TOKENS, chartConfig, type Mode } from './theme'

function ChartTable({ meta, rows, id, muted }: { meta: ChartMeta; rows: Row[]; id: string; muted: string }) {
  return (
    <div id={id} className="scroll-x mt-3">
      <table className="w-full text-left text-[13px]">
        <thead>
          <tr className="border-b border-line">
            {meta.columns.map((c) => (
              <th key={c.field} scope="col" className={`label py-2 pr-3 text-[10px] ${muted}`}>
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="border-b border-line last:border-b-0">
              {meta.columns.map((c) => (
                <td key={c.field} className={`py-2 pr-3 ${c.format.startsWith(',') ? 'tabular-nums' : ''}`}>
                  {formatCell(r[c.field], c.format)}
                  {c.field === meta.sample && r._low === true && <span className={`ml-1 ${muted}`}>(low)</span>}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default function Chart({
  spec,
  mode: modeProp,
  title,
  className = '',
  table = false,
}: {
  spec: ChartSpec
  mode?: Mode
  /** Overrides the spec title (for a page that has its own heading, pass ''). */
  title?: string
  className?: string
  /** Show the table first (the chart is one tap away). */
  table?: boolean
}) {
  // The chart follows the app theme unless a page asks for one mode.
  const theme = useTheme().mode
  const mode: Mode = modeProp ?? theme
  const box = useRef<HTMLDivElement>(null)
  const view = useRef<Result | null>(null)
  const [showTable, setShowTable] = useState(table)
  const [failed, setFailed] = useState(false)
  const tableId = useId()
  const meta = spec.usermeta?.crease
  const rows = specRows(spec)
  const heading = title ?? meta?.title ?? ''

  useEffect(() => {
    let live = true
    const el = box.current
    if (!el) return
    import('vega-embed')
      .then(({ default: embed }) =>
        embed(el, spec, {
          actions: false,
          renderer: 'svg',
          // The card behind the chart gives the colour; the palette stays the one in theme.ts.
          config: { ...chartConfig(mode), background: 'transparent' },
          tooltip: { theme: mode },
        }),
      )
      .then((result) => {
        if (!live) return result.finalize()
        view.current = result
        const svg = el.querySelector('svg')
        svg?.setAttribute('aria-hidden', 'true') // the figure has the label; the table has the numbers
      })
      .catch(() => live && setFailed(true))
    return () => {
      live = false
      view.current?.finalize()
      view.current = null
    }
  }, [spec, mode])

  async function savePng() {
    if (!view.current) return
    view.current.view.background(TOKENS[mode].surface) // the PNG gets a solid background
    const url = await view.current.view.toImageURL('png', 2)
    view.current.view.background('transparent')
    const a = document.createElement('a')
    a.href = url
    a.download = `${(heading || meta?.kind || 'chart').toLowerCase().replace(/[^a-z0-9]+/g, '-')}.png`
    a.click()
  }

  // The mode class scopes the theme colours, so a chart that a page sets to light draws on a light card in the dark app too.
  const surface = `card text-fg ${mode}`
  const muted = 'text-muted'
  return (
    <figure
      className={`m-0 rounded-card p-3 lg:p-4 ${surface} ${className}`}
      aria-label={spec.description ?? heading}
      data-chart-kind={meta?.kind}
    >
      {heading && <h3 className="label mb-2 text-[11px]">{heading}</h3>}
      {failed ? (
        <p role="status" className={`py-6 text-sm ${muted}`}>
          The chart could not load. The numbers are in the table.
        </p>
      ) : (
        <div ref={box} className={`w-full ${showTable ? 'hidden' : ''}`} data-testid="chart-canvas" />
      )}
      {(showTable || failed) && meta && <ChartTable meta={meta} rows={rows} id={tableId} muted={muted} />}
      <figcaption className={`mt-2 flex flex-wrap items-center justify-between gap-2 text-[12px] ${muted}`}>
        <span>{meta?.caption}</span>
        <span className="flex gap-1">
          {meta && !failed && (
            <button
              type="button"
              className="label min-h-11 px-2 text-[10px] underline-offset-4 hover:underline"
              aria-expanded={showTable}
              aria-controls={tableId}
              onClick={() => setShowTable((v) => !v)}
            >
              {showTable ? 'Show chart' : 'Show table'}
            </button>
          )}
          {!showTable && !failed && (
            <button
              type="button"
              className="label min-h-11 px-2 text-[10px] underline-offset-4 hover:underline"
              onClick={savePng}
            >
              PNG
            </button>
          )}
        </span>
      </figcaption>
    </figure>
  )
}
