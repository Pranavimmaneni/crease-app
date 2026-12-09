// IPL team colours. Pranav, 8 Dec 2026: allowed in the Auction area only (pages/Auction*.tsx and src/auction/).
// Do not import this file anywhere else. No team themes.
//
// These are CLOSE VALUES from the design spec v2 (section 11), NOT the official team colours. Check them against
// each team's brand guide before release.
//
// Text on a team colour must pass 4.5:1 (WCAG 2). `text` is the colour with the higher contrast on `main`.
// Contrast on `main` (computed with the WCAG relative-luminance formula, 8 Dec 2026):
//   CSK  #FFCB05  black 12.77  (white 1.52)
//   DC   #2561AE  white  6.18  (black 3.15)
//   GT   #1B2A4E  white 14.11  (black 1.38)
//   KKR  #3A225D  white 13.40  (black 1.45)
//   LSG  #2B5BD7  white  5.87  (black 3.31)
//   MI   #004BA0  white  8.35  (black 2.33)
//   PBKS #DD1F2D  white  4.87  (black 3.99)
//   RCB  #D5152C  white  5.29  (black 3.68)
//   RR   #EA1A85  black  4.61  (white 4.21)
//   SRH  #F26522  black  6.16  (white 3.15)
// `second` is used only for marks and lines (no text on it).
import type { CSSProperties } from 'react'

const BLACK = '#0B0D12'
const WHITE = '#FFFFFF'

export interface TeamColor {
  main: string
  second: string
  /** Text colour on `main` (4.5:1 or more). */
  text: string
}

export const TEAM_COLORS: Record<string, TeamColor> = {
  CSK: { main: '#FFCB05', second: '#0081E9', text: BLACK },
  DC: { main: '#2561AE', second: '#EF1B23', text: WHITE },
  GT: { main: '#1B2A4E', second: '#B5975A', text: WHITE },
  KKR: { main: '#3A225D', second: '#F2C028', text: WHITE },
  LSG: { main: '#2B5BD7', second: '#F28B00', text: WHITE },
  MI: { main: '#004BA0', second: '#D1AB3E', text: WHITE },
  PBKS: { main: '#DD1F2D', second: '#C0C4CC', text: WHITE },
  RCB: { main: '#D5152C', second: '#C9920E', text: WHITE },
  RR: { main: '#EA1A85', second: '#254AA5', text: BLACK },
  SRH: { main: '#F26522', second: '#FBD000', text: BLACK },
}

export function teamColor(code: string | null | undefined): TeamColor | null {
  return (code && TEAM_COLORS[code]) || null
}

/** The 2-colour mark: main colour top left, second colour bottom right. */
export function markBackground(c: TeamColor): string {
  return `linear-gradient(135deg, ${c.main} 0 50%, ${c.second} 50%)`
}

/** "Your team" tile: main colour fill, text that passes 4.5:1, and a base line in the second colour. */
export function teamTileStyle(code: string | null | undefined): CSSProperties | undefined {
  const c = teamColor(code)
  if (!c) return undefined
  return { background: c.main, color: c.text, borderColor: c.main, borderBottom: `6px solid ${c.second}` }
}
