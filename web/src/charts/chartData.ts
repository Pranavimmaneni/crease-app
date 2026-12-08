// Types and helpers for <Chart> (api/app/viz/spec.py usermeta.crease).
import type { VisualizationSpec } from 'vega-embed'

export interface ChartColumn {
  field: string
  label: string
  format: string // ",d", ",.2~f", "N" (text), "O" (ordinal), "T" (date)
}

export interface ChartMeta {
  kind: 'bar' | 'line' | 'heatmap' | 'range' | 'scatter'
  title: string | null
  caption: string
  y: string | null
  sample: string | null
  sample_min: number
  low_count: number
  rows: number
  columns: ChartColumn[]
}

export type ChartSpec = VisualizationSpec & { description?: string; usermeta?: { crease?: ChartMeta } }

export type Row = Record<string, unknown>

/** The rows in the spec (all layers share them). */
export function specRows(spec: ChartSpec): Row[] {
  const s = spec as { data?: { values?: Row[] }; layer?: { data?: { values?: Row[] } }[] }
  return s.data?.values ?? s.layer?.find((l) => l.data?.values)?.data?.values ?? []
}

export function formatCell(value: unknown, format: string): string {
  if (value === null || value === undefined) return '–'
  if (typeof value !== 'number') return String(value)
  if (format === ',d') return Math.round(value).toLocaleString('en-US')
  if (format.startsWith(',')) return value.toLocaleString('en-US', { maximumFractionDigits: 2 })
  return String(value)
}
