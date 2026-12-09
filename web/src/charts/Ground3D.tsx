// Venue ground model (design spec v2, 4.6): 9 flat SVG layers in a CSS 3D stack. The field (mown stripes,
// rope, 30-yard ring, pitch), 7 stand rings that step up and out, a white segmented roof and 4 floodlight
// poles. The stack tilts 62 degrees and turns one time in 48 s (index.css, "Ground model"); no motion with
// prefers-reduced-motion. One generic model for all grounds: it is a drawing, not this ground, not to scale.
// No WebGL and no library.
import { useId } from 'react'

const C = 150 // centre of the 300 x 300 layer
const OUTER = 148
const STANDS = [0, 90, 180, 270] // 4 stands, each 80 degrees wide, gaps at the corners for the poles
const HALF = 40
const TIERS = 7

const f1 = (n: number) => n.toFixed(1)
const pt = (r: number, deg: number) => {
  const a = (deg * Math.PI) / 180
  return `${f1(C + r * Math.cos(a))} ${f1(C + r * Math.sin(a))}`
}
/** A ring sector from angle a to b (degrees), between radius inner and outer. */
function sector(inner: number, outer: number, a: number, b: number) {
  return `M${pt(outer, a)} A${outer} ${outer} 0 0 1 ${pt(outer, b)} L${pt(inner, b)} A${inner} ${inner} 0 0 0 ${pt(inner, a)}Z`
}

const POLES = [
  [89.6, 89.6],
  [10.4, 89.6],
  [10.4, 10.4],
  [89.6, 10.4],
]

export default function Ground3D({ className = '' }: { className?: string }) {
  const id = useId().replace(/:/g, '')
  return (
    <div className={`g3d ${className}`} role="img" aria-label="A 3D drawing of a cricket ground that turns slowly. It is a generic model, not this ground, and not to scale.">
      <div className="g3d-tilt">
        <div className="g3d-spin">
          <svg viewBox="0 0 300 300" style={{ transform: 'translateZ(0)' }} aria-hidden="true">
            <defs>
              <clipPath id={`grass${id}`}>
                <circle cx={C} cy={C} r="112" />
              </clipPath>
            </defs>
            <circle cx={C} cy={C} r="150" fill="#06261C" opacity=".55" />
            <circle cx={C} cy={C} r="112" fill="#2FBF71" />
            <g clipPath={`url(#grass${id})`} fill="#27AD64">
              {Array.from({ length: 8 }, (_, i) => (
                <rect key={i} x={38 + 28 * i} y="30" width="14" height="240" />
              ))}
            </g>
            <circle cx={C} cy={C} r="106" fill="none" stroke="#fff" strokeWidth="1.6" />
            <ellipse cx={C} cy={C} rx="44" ry="52" fill="none" stroke="#fff" strokeOpacity=".7" strokeDasharray="3 5" />
            <rect x="143" y="122" width="14" height="56" rx="1.5" fill="#E2CF9A" />
            <path d="M143 130h14M143 170h14" stroke="#fff" strokeWidth="1" />
          </svg>
          {Array.from({ length: TIERS }, (_, k) => {
            const inner = 114 + 4.5 * k
            const shade = `rgb(${22 + 7 * k},${60 + 7 * k},${132 + 7 * k})`
            return (
              <svg key={k} viewBox="0 0 300 300" style={{ transform: `translateZ(${4 + 5 * k}px)` }} aria-hidden="true">
                {STANDS.map((m) => (
                  <path key={m} d={sector(inner, OUTER, m - HALF, m + HALF)} fill={shade} />
                ))}
              </svg>
            )
          })}
          <svg viewBox="0 0 300 300" style={{ transform: 'translateZ(44px)' }} aria-hidden="true">
            {STANDS.flatMap((m) =>
              Array.from({ length: 6 }, (_, j) => {
                const a = m - 38.85 + j * 13.2
                return <path key={`${m}-${j}`} d={sector(132, 152, a, a + 11.7)} fill={j % 2 ? '#DDE6F5' : '#FFFFFF'} />
              }),
            )}
          </svg>
          {POLES.flatMap(([x, y]) =>
            [0, 90].map((ry) => (
              <i key={`${x}-${y}-${ry}`} className="g3d-pole" style={{ left: `${x}%`, top: `${y}%`, ['--ry' as string]: `${ry}deg` }} />
            )),
          )}
        </div>
      </div>
    </div>
  )
}
