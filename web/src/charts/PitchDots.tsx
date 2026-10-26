// Bowler pitch map: length (rows) x line (columns). Dot size = balls, dot color = economy band.
// A dot is dashed and empty under 15 balls (CLAUDE.md, "Low sample").
import type { PitchCell } from '../lib/api'
import { economyBand } from '../lib/color'
import { econ, num } from '../lib/format'

const COL_W = 76
const ROW_H = 84
const LEFT = 104
const TOP = 34

export default function PitchDots({ cells, balls }: { cells: PitchCell[]; balls: number }) {
  const lines = [...new Map(cells.map((c) => [c.line, c.line_label])).entries()]
  const lengths = [...new Map(cells.map((c) => [c.length, c.length_label])).entries()]
  const max = Math.max(1, ...cells.map((c) => c.balls))
  const width = LEFT + COL_W * lines.length + 8
  const height = TOP + ROW_H * lengths.length + 8
  const stock = cells.reduce((a, b) => (b.balls > a.balls ? b : a), cells[0])
  const label = `Pitch map from ${balls} legal balls with location data. Most balls: ${stock?.length_label}, ${stock?.line_label}, economy ${econ(stock?.economy)}.`
  return (
    <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img" aria-label={label} className="max-w-[640px]">
      <rect x={LEFT} y={TOP} width={COL_W * lines.length} height={ROW_H * lengths.length} fill="#173A2C" />
      {/* The pitch itself: off, stumps and leg columns below the full-toss row. */}
      <rect x={LEFT + COL_W} y={TOP + ROW_H} width={COL_W * 3} height={ROW_H * (lengths.length - 1)} fill="#C9B98E" opacity="0.8" />
      <line x1={LEFT} x2={LEFT + COL_W * lines.length} y1={TOP + ROW_H} y2={TOP + ROW_H} stroke="#FFFFFF" strokeWidth="2" />
      {lines.map(([line, text], i) => (
        <text key={line} x={LEFT + COL_W * i + COL_W / 2} y={TOP - 12} textAnchor="middle" fill="#A9AFBD" fontSize="13" fontWeight="800" letterSpacing="0.5">
          {text.toUpperCase()}
        </text>
      ))}
      {lengths.map(([length, text], j) => {
        // Two-word labels go on two lines, so the text stays large when the map shrinks on a phone.
        const words = text.toUpperCase().split(' ')
        const rows = words.length > 1 ? [words[0], words.slice(1).join(' ')] : words
        const y = TOP + ROW_H * j + ROW_H / 2 - (rows.length - 1) * 8
        return (
          <text key={length} x={6} y={y} fill="#F4F5F7" fontSize="15" fontWeight="800" letterSpacing="0.5">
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
              <circle cx={cx} cy={cy} r={11} fill="none" stroke="#F4F5F7" strokeDasharray="3 3" strokeWidth="1.5" />
              <text x={cx} y={cy + 30} textAnchor="middle" fill="#F4F5F7" fontSize="10">{caption}</text>
            </g>
          )
        }
        const band = economyBand(c.economy)
        return (
          <g key={`${c.length}${c.line}`}>
            <circle cx={cx} cy={cy} r={r} fill={band.fill} />
            <text x={cx} y={cy + 5} textAnchor="middle" fill={band.text} fontSize="15" fontWeight="900" fontStyle="italic">
              {num(c.economy, 1)}
            </text>
            <text x={cx} y={cy + r + 12} textAnchor="middle" fill="#F4F5F7" fontSize="10">{caption}</text>
          </g>
        )
      })}
    </svg>
  )
}
