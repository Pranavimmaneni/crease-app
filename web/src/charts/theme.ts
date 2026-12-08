// Chart theme (plan v4 V3). Same values as api/app/viz/palette.py; api/tests/test_viz.py checks that.
// Categorical slots: the dataviz reference palette, validated on the Crease surfaces. Use them in order.
// Sequential: the Crease heat-grid purple, small value -> big value.
import type { Config } from 'vega-lite'

export type Mode = 'dark' | 'light'

interface Tokens {
  surface: string
  categorical: string[]
  sequential: string[]
  cellText: string[]
  highlight: string
  text: string
  muted: string
  grid: string
  axis: string
}

export const TOKENS: Record<Mode, Tokens> = {
  dark: {
    surface: '#161922',
    categorical: ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263'],
    sequential: ['#2e2366', '#b9a4ff'],
    cellText: ['#f4f5f7', '#0b0d12'],
    highlight: '#d4ff3a',
    text: '#f4f5f7',
    muted: '#a9afbd',
    grid: '#22262f',
    axis: '#3a3f4b',
  },
  light: {
    surface: '#f4f5f7',
    categorical: ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647'],
    sequential: ['#f1ecff', '#4f22d1'],
    cellText: ['#0b0d12', '#ffffff'],
    highlight: '#0b0d12',
    text: '#0b0d12',
    muted: '#5b6270',
    grid: '#e1e3e8',
    axis: '#a9afbd',
  },
}

const FONT = 'Archivo, system-ui, sans-serif'

/** Vega-Lite config for a mode. The spec from the API has no colours; they all come from here. */
export function chartConfig(mode: Mode): Config {
  const t = TOKENS[mode]
  const slot1 = t.categorical[0]
  const axis = {
    labelColor: t.muted,
    titleColor: t.muted,
    gridColor: t.grid,
    domainColor: t.axis,
    tickColor: t.axis,
    labelFont: FONT,
    titleFont: FONT,
    labelFontSize: 11,
    titleFontSize: 11,
    titleFontWeight: 700 as const,
  }
  return {
    background: t.surface,
    font: FONT,
    view: { stroke: null },
    axis,
    legend: { labelColor: t.text, titleColor: t.muted, labelFont: FONT, titleFont: FONT, orient: 'top', labelFontSize: 11 },
    range: { category: t.categorical, heatmap: t.sequential, ramp: t.sequential, ordinal: t.cellText },
    text: { color: t.text, font: FONT, fontSize: 11 },
    mark: { color: slot1 },
    // The stroke draws the outline of a hollow (low sample) mark; a filled mark hides it.
    bar: { stroke: slot1 },
    point: { stroke: slot1 },
    tick: { color: slot1 },
    rect: { stroke: t.muted },
  }
}
