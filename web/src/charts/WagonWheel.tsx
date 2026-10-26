// Wagon wheel: one line per four (blue) and six (amber) from the batter to (wagon_x, wagon_y).
// The batter stands at (180, 165) in the ESPNcricinfo coordinates: the 8 wagon zones are 45 degree
// slices around that point (docs/wagon_wheel_check.svg). The bowler's end is at the bottom.
// A right-hander's off side is on the left; for a left-hander it is on the right.
import type { Point } from '../lib/api'

const BATTER = { x: 180, y: 165 }
const FIELD = { x: 182, y: 183, r: 176 }

export default function WagonWheel({
  fours,
  sixes,
  hand,
  size = 360,
}: {
  fours: Point[]
  sixes: Point[]
  hand: 'R' | 'L' | null
  size?: number
}) {
  const offLeft = hand !== 'L'
  const label = `Wagon wheel: ${sixes.length} sixes and ${fours.length} fours drawn.`
  return (
    <svg viewBox="2 3 360 362" width="100%" style={{ maxWidth: size }} role="img" aria-label={label}>
      <defs>
        <clipPath id="field">
          <circle cx={FIELD.x} cy={FIELD.y} r={FIELD.r} />
        </clipPath>
      </defs>
      <circle cx={FIELD.x} cy={FIELD.y} r={FIELD.r} fill="#13291F" stroke="#2F6B52" strokeWidth="1.5" />
      <circle cx={FIELD.x} cy={FIELD.y} r={FIELD.r * 0.45} fill="none" stroke="#2F6B52" strokeDasharray="3 4" />
      <rect x={BATTER.x - 5} y={BATTER.y} width="10" height="44" fill="#C9B98E" opacity="0.5" />
      <g clipPath="url(#field)" strokeLinecap="round">
        {fours.map((p, i) => (
          <line key={`f${i}`} x1={BATTER.x} y1={BATTER.y} x2={p.x} y2={p.y} stroke="#7F9BFF" strokeWidth="1.2" opacity="0.85" />
        ))}
        {sixes.map((p, i) => (
          <line key={`s${i}`} x1={BATTER.x} y1={BATTER.y} x2={p.x} y2={p.y} stroke="#FFB703" strokeWidth="1.6" />
        ))}
      </g>
      <circle cx={BATTER.x} cy={BATTER.y} r="4" fill="#FFFFFF" />
      <text x="16" y={BATTER.y + 4} fill="#A9AFBD" fontSize="12" fontWeight="800" letterSpacing="1">
        {offLeft ? 'OFF' : 'LEG'}
      </text>
      <text x="348" y={BATTER.y + 4} fill="#A9AFBD" fontSize="12" fontWeight="800" letterSpacing="1" textAnchor="end">
        {offLeft ? 'LEG' : 'OFF'}
      </text>
    </svg>
  )
}

// Field-position names for the 8 zones, from the right-hander's view. A left-hander's zones are mirrored.
const ZONES_RIGHT_HANDER: Record<number, string> = {
  1: 'fine leg',
  2: 'square leg',
  3: 'midwicket',
  4: 'long-on',
  5: 'long-off',
  6: 'cover',
  7: 'point',
  8: 'third man',
}
const MIRROR: Record<number, number> = { 1: 8, 2: 7, 3: 6, 4: 5, 5: 4, 6: 3, 7: 2, 8: 1 }

export function zoneName(zone: number, hand: 'R' | 'L' | null): string {
  return ZONES_RIGHT_HANDER[hand === 'L' ? MIRROR[zone] : zone] ?? `zone ${zone}`
}

/** Leg-side zones: 1 to 4 for a right-hander (right half of the picture), 5 to 8 for a left-hander. */
export function isLegSide(zone: number, hand: 'R' | 'L' | null): boolean {
  return hand === 'L' ? zone >= 5 : zone <= 4
}
