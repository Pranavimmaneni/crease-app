# Crease design rules ("Spotlight", 8 Dec 2026)

The full spec is `docs/design_spec_v2.md` (designer's draft, approved by Pranav on 8 Dec 2026 with the changes below).
The reference mockups are in `crease-data/design_reference/spotlight_2026-12-08/` (HTML and PNG). The old Phase 1
mockups in `docs/mockups/` are out of date. If the spec and the plan (`docs/ui_rules.md`, plan v4) disagree, the plan
wins (Pranav, 8 Dec). If a mockup and this file disagree, ask Pranav.

## Decisions on 8 Dec 2026 (Pranav)
- Two themes: dark (default) and light. The user picks System, Dark or Light on the More and Account pages. System
  follows the device. The choice is kept in `localStorage` (`crease-theme`); `index.html` sets it before the first paint.
- IPL team colours: **only in the Auction area** (team cards, your team tile, the all-teams list). Values are close
  values, not official: check them before release. Text on a team colour passes 4.5:1. No team colours elsewhere.
- The plan wins over the spec: declutter rules (`docs/ui_rules.md`), Vega-Lite charts from SQL rows and the chart
  palette in `charts/theme.ts` stay. Mockup sections that the app does not have are not built.

## Look
- Dark, sporty, calm. Big italic condensed numbers. Cards with soft corners and a soft shadow. One gradient hero on
  a screen (blue; violet for matchups and fantasy; green for venues). Volt for the main button, the active pill and the
  latest value. No skewed shapes, no cut corners, no stripes, no emoji.

## Tokens (`web/src/index.css`)
| Token | Dark | Light | Use |
| --- | --- | --- | --- |
| `bg` | #0B0D12 | #F4F5F7 | Page |
| `card` (`surface`) | #161922 | #FFFFFF | Cards, rail, tab bar |
| `soft` | #1E222D | #F0F2F5 | Fields, skeletons, quota bar |
| `line` / `line-strong` | #262A36 / #3A3F4B | #E1E4EA / #C4C9D3 | Borders |
| `fg` | #F4F5F7 | #0B0D12 | Main text |
| `muted` | #A3A7B3 | #5C6170 | Notes and labels |
| `accent-text` / `accent-bg` | #9DB4FF / #18224A | #1D46D6 / #E4EAFF | Links, avatar, info badges |
| `mark` | volt | #2457FF | Tab underline, "bowl here" ring |
| `four` / `six` / `warn` | #9DB4FF / #D4FF3A / #FF8A4C | #2457FF / #6A3BF5 / #B4430C | Fours, sixes, low-sample text |
| Fixed | `ink` #0B0D12 (text on volt), `paper` #F4F5F7, `blue` #2457FF, `volt` #D4FF3A (hover #C6F21F), `violet`/`purple` #6A3BF5, `green` #0B7A55, `red` #E52C2C | | |

A `.dark` class on a box gives the dark values inside it in both themes (heroes and colour blocks). In the light
theme small volt marks (`text-volt`) turn blue; volt fills do not change.

## Type
- Archivo variable (Google Fonts). Display: italic, weight 900, `font-stretch: 66%`. Page title 34 px phone / 52 px
  desktop; tile numbers 56 px.
- Card title (`label`): weight 800, `font-stretch: 125%`, 11-12 px, letter-spacing 0.1em, uppercase.
- Body 14-16 px, line height 1.5; notes 12-13 px in `muted`. SQL: IBM Plex Mono 12 px on #07090D.
- Numbers in tables: tabular figures, right-aligned.

## Shapes and parts
- Radius: card 10, hero 12, button 8, tile 8, heat cell 6, pill 999 (chips and filters only).
- CSS classes: `card`, `card-pad`, `hero` (+ `hero-violet`, `hero-green`, `hero-soft`), `btn` + `btn-primary` /
  `btn-secondary` / `btn-hero`, `pill`, `field`.
- Logo: a volt tile with 3 black bars, plus "CREASE" in the display style.

## Layout
- Desktop (1000 px and up): left rail 84 px (Home, Ask, Players, Matchups, Venues, Auction, Fantasy, Plan, Fixtures;
  account at the bottom); top bar with search and the match count. Content max 1320 px, 32 px sides.
- Phone and tablet: top bar (logo, search, account); 5 bottom tabs (Home, Players, Ask, Auction, More), 76 px high.
  More lists Matchups, Venues, Fantasy, Game plan, Fixtures, account, About and the theme switch.
- Tap targets 44 px or more; text fields 16 px on a phone. No sideways page scroll; wide tables scroll inside `.scroll-x`.

## Charts
- Vega-Lite charts (`charts/Chart.tsx`) follow `docs/ui_rules.md` and the palette in `charts/theme.ts`; they follow
  the app theme.
- Hand-made SVG charts (wagon wheel, pitch map, heat grid, bars): spec section 4. Low-sample marks stay (dashed under
  30 balls). Every chart has an `aria-label` that states the main number.
- Motion is small and stops with `prefers-reduced-motion: reduce`.
- 3D charts (CSS 3D and SVG only, no WebGL, no library; CSS in `index.css`, "3D charts"): the shot map is a tilted
  disc where 30 sample shots draw in a 5 s loop over a faint flat layer of all shots; the pitch map leans back and a ball
  drops on each zone in a 6 s loop; the Venue hero has a generic ground model (`charts/Ground3D.tsx`) that turns once
  in 48 s. With reduced motion the final frame shows.
