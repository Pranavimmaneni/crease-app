// Filters live in the URL query string, so a shared link keeps them (PRD F12).
import { useSearchParams } from 'react-router-dom'
import type { Comp, Filters } from './api'

export const COMPS: { comp: Comp | undefined; label: string }[] = [
  { comp: undefined, label: 'All T20' },
  { comp: 'T20I', label: 'T20I' },
  { comp: 'IPL', label: 'IPL' },
  { comp: 'SMAT', label: 'SMAT' },
  { comp: 'BBL', label: 'BBL' },
  { comp: 'CPL', label: 'CPL' },
  { comp: 'VB', label: 'T20 Blast' },
  { comp: 'SA20', label: 'SA20' },
  { comp: 'MLC', label: 'MLC' },
  { comp: 'IT20', label: 'Non-official T20I' },
]

const VALID = new Set(['T20I', 'IPL', 'SMAT', 'BBL', 'CPL', 'VB', 'IT20', 'MLC', 'SA20'])

export function useFilters(): [Filters, (next: Filters) => void] {
  const [params, setParams] = useSearchParams()
  const comp = params.get('comp') ?? undefined
  const from = Number(params.get('from')) || undefined
  const to = Number(params.get('to')) || undefined
  const filters: Filters = { comp: comp && VALID.has(comp) ? (comp as Comp) : undefined, from, to }
  const set = (next: Filters) => {
    const updated = new URLSearchParams(params)
    for (const key of ['comp', 'from', 'to'] as const) {
      const value = next[key]
      if (value === undefined) updated.delete(key)
      else updated.set(key, String(value))
    }
    setParams(updated, { replace: true })
  }
  return [filters, set]
}

/** Keep the filters when moving to another page. */
export function withFilters(path: string, f: Filters): string {
  const params = new URLSearchParams()
  if (f.comp) params.set('comp', f.comp)
  if (f.from) params.set('from', String(f.from))
  if (f.to) params.set('to', String(f.to))
  const text = params.toString()
  return text ? `${path}?${text}` : path
}

/** "IPL 2021–24", "All T20", "BBL 2023" */
export function filterLabel(f: Filters): string {
  const comp = COMPS.find((c) => c.comp === f.comp)?.label ?? 'All T20'
  if (!f.from && !f.to) return comp
  if (f.from && f.from === f.to) return `${comp} ${f.from}`
  const from = f.from ? String(f.from) : 'start'
  const to = f.to ? (f.from ? String(f.to).slice(2) : String(f.to)) : 'now'
  return `${comp} ${from}–${to}`
}
