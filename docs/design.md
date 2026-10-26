# Crease design rules

Match the images in `docs/mockups/`. Files that start with `Phone` are 390 × 844 phone screens. The others are 1440 px desktop pages. If a mockup and this file disagree, ask Pranav.

## Look
- Dark, sporty, poster-like. Big italic condensed numbers. One strong color block per screen.
- Not themed on any IPL team. No team colors.
- No gradients, no shadows on cards, no emoji.

## Colors (Tailwind theme tokens)
| Token | Hex | Use |
| --- | --- | --- |
| `ink` | #0B0D12 | App background (dark) |
| `surface` | #161922 | Cards and stat tiles |
| `line` | #22262F | Dividers, nav top border |
| `line-strong` | #3A3F4B | Chip borders, low-sample cell borders |
| `blue` | #2457FF | Primary: hero blocks, active tab, Ask answers |
| `volt` | #D4FF3A | Accent: stripe on heroes, Ask button, "bowl here" highlight, quota bar |
| `purple` | #6A3BF5 | Matchups and "weak spot" cards; heat grid ramp #F1ECFF → #4F22D1 |
| `green` | #0B7A55 | Venues; economy under 6 on pitch maps |
| `amber` | #FFB703 | Sixes on the wagon wheel; best season bar |
| `orange` | #FF6B1A | Economy over 8 on pitch maps |
| `four-blue` | #7F9BFF | Fours on the wagon wheel |
| `muted` | #A9AFBD | Labels on dark |
| `paper` | #F4F5F7 | Light sections (desktop only) |

## Type
- Font: Archivo variable (Google Fonts, `ital,wdth,wght@0,62..125,100..900;1,62..125,100..900`).
- Display (names, big numbers, headings): italic, weight 900, `font-stretch: 62%`, uppercase for names. Big numbers 56–96 px on phone.
- Labels: weight 800, `font-stretch: 125%`, 10–11 px, letter-spacing 0.1em, uppercase.
- Body: Archivo 13–15 px, normal width.
- SQL: IBM Plex Mono (or ui-monospace).

## Shapes
- Logo: white box, skewed -12°, black "CREASE" in display type.
- Hero block: blue, bottom-right corner cut (clip-path), volt stripe skewed -14° on the right.
- Square corners on cards and buttons (no rounding), except avatar circles and pitch-map dots.

## Layout
- Phone first. Breakpoints: up to 640 px phone, up to 1024 px tablet, above that desktop.
- Phone: 16 px side padding, one column, bottom tab bar (HOME, PLAYERS, MATCHUPS, VENUES). Active tab has a 3 px blue bar on top. Ask lives on Home (no Ask tab).
- Desktop: top nav, max width 1440 px, 2–3 columns.
- Tap targets at least 44 px. No sideways page scroll; wide grids scroll inside their own box with the first column fixed.

## Charts (SVG, no chart library needed)
- Wagon wheel: green field circle, one line per four (blue) and six (amber) from the batter to `wagon_x, wagon_y`. Label OFF and LEG.
- Pitch map: grid of length (rows) × line (columns). Dot size = balls; dot color = economy band (<6 green, 6–8 white, >8 orange). Dashed outline when under 15 balls.
- Heat grid: bowling type × phase; purple ramp by strike rate; dashed cell when under 30 balls; volt outline on the weakest cell with 30+ balls.
- Every chart has an `aria-label` that states the main number.
