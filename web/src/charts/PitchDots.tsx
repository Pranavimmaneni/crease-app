// Bowler pitch map: length (rows) x line (columns). Dot size = balls, dot color = economy band.
// A dot is dashed and empty under 15 balls (docs/CRICKET_RULES.md, "Low sample").
// Look (design spec v2, 4.2): a navy slab with a thin edge and zone bands; the labels sit outside the slab and
// follow the theme. The slab is navy in both themes, so the dots and their captions keep the same colours.
// Motion (spec 4.2 and 7): the slab leans back a little in 3D, and a ball drops onto each zone in turn with a
// ring where it lands, in a 6 s loop. The numbers do not move. No motion with prefers-reduced-motion.
// The CSS classes (pm3d, pm-drop) are in index.css.
import type { CSSProperties } from 'react'
import type { PitchCell } from '../lib/api'
import { economyBand } from '../lib/color'
import { econ, num } from '../lib/format'

const COL_W = 76
const ROW_H = 84
const LEFT = 104
const TOP = 34
const EDGE = 5
const SLAB = '#1A2452'
const SLAB_EDGE = '#0E1433'
const CAPTION = '#E6E9F5'

export default function PitchDots({ cells, balls }: { cells: PitchCell[]; balls: number }) {
  const lines = [...new Map(cells.map((c) => [c.line, c.line_label])).entries()]
  const lengths = [...new Map(cells.map((c) => [c.length, c.length_label])).entries()]
  const max = Math.max(1, ...cells.map((c) => c.balls))
  const slabW = COL_W * lines.length
  const slabH = ROW_H * lengths.length
  const width = LEFT + slabW + 8
  const height = TOP + slabH + EDGE + 8
  const stock = cells.reduce((a, b) => (b.balls > a.balls ? b : a), cells[0])
  const label = `Pitch map from ${balls} legal balls with location data. Most balls: ${stock?.length_label}, ${stock?.line_label}, economy ${econ(stock?.economy)}.`
  return (
    <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img" aria-label={label} className="pm3d max-w-[640px] text-fg">
      <rect x={LEFT} y={TOP + EDGE} width={slabW} height={slabH} rx="8" fill={SLAB_EDGE} />
      <rect x={LEFT} y={TOP} width={slabW} height={slabH} rx="8" fill={SLAB} />
      {/* Zone bands: every second length row is a little lighter. */}
      {lengths.map(([length], j) =>
        j % 2 === 1 ? <rect key={length} x={LEFT} y={TOP + ROW_H * j} width={slabW} height={ROW_H} fill="#FFFFFF" opacity="0.04" /> : null,
      )}
      {/* The pitch itself: off, stumps and leg columns below the full-toss row. */}
      <rect x={LEFT + COL_W} y={TOP + ROW_H} width={COL_W * 3} height={ROW_H * (lengths.length - 1) - 4} fill="#FFFFFF" opacity="0.07" />
      <line x1={LEFT} x2={LEFT + slabW} y1={TOP + ROW_H} y2={TOP + ROW_H} stroke="#FFFFFF" strokeOpacity="0.8" strokeWidth="2" />
      {lines.map(([line, text], i) => (
        <text key={line} x={LEFT + COL_W * i + COL_W / 2} y={TOP - 12} textAnchor="middle" className="fill-muted" fontSize="12" fontWeight="800" letterSpacing="0.8">
          {text.toUpperCase()}
        </text>
      ))}
      {lengths.map(([length, text], j) => {
        // Two-word labels go on two lines, so the text stays large when the map shrinks on a phone.
        const words = text.toUpperCase().split(' ')
        const rows = words.length > 1 ? [words[0], words.slice(1).join(' ')] : words
        const y = TOP + ROW_H * j + ROW_H / 2 - (rows.length - 1) * 8
        return (
          <text key={length} x={6} y={y} fill="currentColor" fontSize="15" fontWeight="800" letterSpacing="0.5">
            {rows.map((row, k) => (
              <tspan key={row} x={6} dy={k ? 17 : 0}>{row}</tspan>
            ))}
          </text>
        )
      })}
      {cells.map((c) => {
        const i = lines.findIndex(([l]) => l === c.line)
        const j = lengths.findIndex(([l]) => l === c.length)
        const cx = LEFT + COL_W * i + COL_W / 2
        const cy = TOP + ROW_H * j + ROW_H / 2 - 8
        if (c.balls === 0) return null
        const r = 9 + 21 * Math.sqrt(c.balls / max)
        const caption = `${c.balls}b${c.wickets ? ` · ${c.wickets}W` : ''}`
        if (c.low_sample || c.economy == null) {
          return (
            <g key={`${c.length}${c.line}`}>
              <circle cx={cx} cy={cy} r={11} fill="none" stroke={CAPTION} strokeDasharray="3 3" strokeWidth="1.5" />
              <text x={cx} y={cy + 30} textAnchor="middle" fill={CAPTION} fontSize="10">{caption}</text>
            </g>
          )
        }
        const band = economyBand(c.economy)
        return (
          <g key={`${c.length}${c.line}`}>
            <circle cx={cx} cy={cy} r={r} fill={band.fill} stroke="#FFFFFF" strokeOpacity="0.55" strokeWidth="1" />
            <text x={cx} y={cy + 5} textAnchor="middle" fill={band.text} fontSize="15" fontWeight="900" fontStyle="italic">
              {num(c.economy, 1)}
            </text>
            <text x={cx} y={cy + r + 12} textAnchor="middle" fill={CAPTION} fontSize="10">{caption}</text>
          </g>
        )
      })}
      {cells.filter((c) => c.balls > 0).map((c, k) => {
        const i = lines.findIndex(([l]) => l === c.line)
        const j = lengths.findIndex(([l]) => l === c.length)
        const cx = LEFT + COL_W * i + COL_W / 2
        const cy = TOP + ROW_H * j + ROW_H / 2 - 8
        return (
          <g key={`drop${c.length}${c.line}`} className="pm-drop" aria-hidden="true" style={{ '--d': `${(k * 0.35) % 6}s` } as CSSProperties}>
            <circle className="pm-ring" cx={cx} cy={cy} r="10" style={{ transformOrigin: `${cx}px ${cy}px` }} />
            <circle className="pm-ball" cx={cx} cy={cy} r="4" />
          </g>
        )
      })}
    </svg>
  )
}
