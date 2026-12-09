// Wagon wheel: one line per four (--four) and six (--six) from the batter to (wagon_x, wagon_y).
// The batter stands at (180, 165) in the ESPNcricinfo coordinates: the 8 wagon zones are 45 degree
// slices around that point (docs/wagon_wheel_check.svg). The bowler's end is at the bottom.
// A right-hander's off side is on the left; for a left-hander it is on the right.
// Look (design spec v2, 4.1): a tilted disc with a thin edge on the --stage panel. Fours are straight lines on
// the ground; sixes are arcs in the air with a shadow on the ground. Motion: the first 150 shots draw in
// sequence, 0.2 s apart, in a 5 s loop, over a faint copy of all shots drawn flat on the ground (arcs for
// every six make a dome that hides the directions). The moving set is an even sample of at most 30 shots
// (spec limit 150; more than 30 at a time is too busy to read). With prefers-reduced-motion the final frame shows (index.css, "Shot map"). The CSS classes are in index.css.
import { useId, type CSSProperties } from 'react'
import type { Point } from '../lib/api'

const BATTER = { x: 180, y: 165 }
const FIELD = { x: 182, y: 183, r: 176 }
// The disc in the 320 x 236 view: centre, radius across and the squash that tilts it.
const DISC = { cx: 160, cy: 132, rx: 138, tilt: 0.47 }
const ROPE = 135 / 138
const EDGE = 7
const LIFT = 96 // height of a six's arc at its middle
const MOVING = 30 // spec: at most 150 lines with motion
const LOOP_SLOTS = 25 // 25 slots of 0.2 s = the 5 s loop

type Shot = { x: number; y: number; six: boolean }

/** Ground point in the tilted view. Points past the rope are pulled back to the rope. */
function project(p: { x: number; y: number }): { x: number; y: number } {
  let dx = p.x - FIELD.x
  let dy = p.y - FIELD.y
  const d = Math.hypot(dx, dy)
  const max = FIELD.r * ROPE
  if (d > max) {
    dx = (dx / d) * max
    dy = (dy / d) * max
  }
  const k = DISC.rx / FIELD.r
  return { x: DISC.cx + dx * k, y: DISC.cy + dy * k * DISC.tilt }
}

const f1 = (n: number) => n.toFixed(1)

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
  const label = `Wagon wheel (shot map in 3D): ${sixes.length} sixes in the air and ${fours.length} fours along the ground.`
  const id = useId().replace(/:/g, '')
  const start = project(BATTER)
  // Mix fours and sixes so the moving set has both, in the same order each time.
  const shots: Shot[] = []
  const n = Math.max(fours.length, sixes.length)
  for (let i = 0; i < n; i++) {
    if (i < fours.length) shots.push({ ...project(fours[i]), six: false })
    if (i < sixes.length) shots.push({ ...project(sixes[i]), six: true })
  }
  const step = Math.max(1, shots.length / MOVING)
  const moving = Array.from({ length: Math.min(MOVING, shots.length) }, (_, i) => shots[Math.floor(i * step)])
  const M = `M${f1(start.x)} ${f1(start.y)}`
  const air = (s: Shot) => `${M} Q${f1((start.x + s.x) / 2)} ${f1((start.y + s.y) / 2 - LIFT)} ${f1(s.x)} ${f1(s.y)}`
  const ground = (s: Shot) => `${M} L${f1(s.x)} ${f1(s.y)}`
  const { cx, cy, rx } = DISC
  const ry = rx * DISC.tilt
  return (
    <svg viewBox="0 0 320 236" width="100%" style={{ maxWidth: size }} role="img" aria-label={label} className="w3d">
      <defs>
        <radialGradient id={`grass${id}`} cx="50%" cy="38%" r="70%">
          <stop offset="0" style={{ stopColor: 'color-mix(in srgb, #2457FF 34%, var(--stage))' }} />
          <stop offset="1" style={{ stopColor: 'color-mix(in srgb, #2457FF 14%, var(--stage))' }} />
        </radialGradient>
      </defs>
      <ellipse className="w3d-gsh" cx={cx} cy={cy + 26} rx={rx + 6} ry={ry + 4} />
      <path className="w3d-side" d={`M${cx - rx} ${cy} A${rx} ${f1(ry)} 0 0 0 ${cx + rx} ${cy} L${cx + rx} ${cy + EDGE} A${rx} ${f1(ry)} 0 0 1 ${cx - rx} ${cy + EDGE}Z`} />
      <ellipse cx={cx} cy={cy} rx={rx} ry={ry} fill={`url(#grass${id})`} />
      <g transform={`translate(${cx} ${cy}) scale(1 ${DISC.tilt})`}>
        <path className="w3d-swp" d={`M0 0 L0 -${rx} A${rx} ${rx} 0 0 1 88.7 -105.7Z`} />
      </g>
      <ellipse className="w3d-in" cx={cx} cy={cy} rx={rx * 0.53} ry={ry * 0.53} />
      <ellipse className="w3d-rope" cx={cx} cy={cy} rx={rx * ROPE} ry={ry * ROPE} />
      <path className="w3d-pch" d={`M${start.x - 5} ${start.y - 6} L${start.x + 5} ${start.y - 6} L${start.x + 7} ${start.y + 14} L${start.x - 7} ${start.y + 14}Z`} />
      {/* Every shot, faint, still and flat on the ground: the full picture under the moving set. */}
      <g className="w3d-all" strokeLinecap="round" fill="none">
        {shots.map((s, i) => (
          <path key={i} d={ground(s)} className={s.six ? 'stroke-six' : 'stroke-four'} strokeWidth={s.six ? 1.3 : 1.1} />
        ))}
      </g>
      {/* The moving set: each shot draws, the ball flies, a ring marks where it lands. */}
      <g className="w3d-live" aria-hidden="true">
        {moving.map((s, i) => {
          const d = s.six ? air(s) : ground(s)
          const style = { '--d': `${(i % LOOP_SLOTS) * 0.2}s` } as CSSProperties
          const at = { transformOrigin: `${f1(s.x)}px ${f1(s.y)}px` }
          return (
            <g key={i} style={style}>
              {s.six && <path className="w3d-wg" pathLength={1} d={ground(s)} />}
              {s.six && <ellipse className="w3d-wsh" rx="5" ry="2.2" style={{ offsetPath: `path('${ground(s)}')` }} />}
              <path className={`w3d-ws ${s.six ? 'w6' : 'w4'}`} pathLength={1} d={d} />
              <ellipse className={`w3d-wr ${s.six ? 'w6' : 'w4'}`} cx={s.x} cy={s.y} rx={s.six ? 8 : 7} ry={s.six ? 3.8 : 3.3} style={at} />
              {s.six && <ellipse className="w3d-we" cx={s.x} cy={s.y} rx="5.5" ry="2.8" style={at} />}
              <circle className="w3d-wb" r={s.six ? 4.6 : 4} style={{ offsetPath: `path('${d}')` }} />
            </g>
          )
        })}
      </g>
      <g className="w3d-stm">
        {[-4, -0.9, 2.2].map((dx) => (
          <rect key={dx} x={start.x + dx} y={start.y - 12} width="1.8" height="12" />
        ))}
      </g>
      <text x={cx - rx + 4} y={cy + ry + 26} className="fill-muted" fontSize="11" fontWeight="800" letterSpacing="1">
        {offLeft ? 'OFF' : 'LEG'}
      </text>
      <text x={cx + rx - 4} y={cy + ry + 26} className="fill-muted" fontSize="11" fontWeight="800" letterSpacing="1" textAnchor="end">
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
