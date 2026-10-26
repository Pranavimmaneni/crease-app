// Color ramps for the grids (docs/design.md, "Charts"). Flat fills only, no gradients.

function hex(c: string): [number, number, number] {
  const n = parseInt(c.slice(1), 16)
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
}

function mix(a: string, b: string, t: number): string {
  const [ar, ag, ab] = hex(a)
  const [br, bg, bb] = hex(b)
  const k = Math.max(0, Math.min(1, t))
  const c = (x: number, y: number) => Math.round(x + (y - x) * k).toString(16).padStart(2, '0')
  return `#${c(ar, br)}${c(ag, bg)}${c(ab, bb)}`
}

/** Where value sits between min and max, 0 to 1. */
export function position(value: number, min: number, max: number): number {
  return max > min ? (value - min) / (max - min) : 0.5
}

export const purpleRamp = (t: number) => mix('#F1ECFF', '#4F22D1', t)
export const blueRamp = (t: number) => mix('#DCE4FF', '#1238B8', t)

/** Dark text on light cells, white text on dark cells. */
export function textOn(background: string): string {
  const [r, g, b] = hex(background)
  return 0.299 * r + 0.587 * g + 0.114 * b > 150 ? '#0B0D12' : '#FFFFFF'
}

/** Pitch-map dot color by economy: under 6 green, 6 to 8 white, over 8 orange. */
export function economyBand(economy: number): { fill: string; text: string; band: string } {
  if (economy < 6) return { fill: '#0B7A55', text: '#FFFFFF', band: 'under 6' }
  if (economy <= 8) return { fill: '#F4F5F7', text: '#0B0D12', band: '6 to 8' }
  return { fill: '#FF6B1A', text: '#0B0D12', band: 'over 8' }
}
