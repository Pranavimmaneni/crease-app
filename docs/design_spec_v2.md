# Crease design spec v2 ("Spotlight")

Date: 2026-12-08. Status: DRAFT. Pranav must approve this spec before any change in `app:`.
Author: UI designer (Claude). Reader: Claude Code (step 4 of `collab/HANDOFF_DESIGN_2026-12-07.md`).

Reference mockups: the `.html` files in this folder (open them in a browser at 390 px and 1440 px).
Each file is static HTML and CSS. The CSS in the `<style>` block of each file is the source for sizes that this spec does not give.

## 0. Rules for the build

1. Do not change routes, API calls, data, numbers or the text of honest-data marks.
2. Keep all rules in section 6 of the handoff file. Section 9 of this spec lists them again.
3. No new chart library and no new UI library. Charts stay hand-made SVG in `web/src/charts/`.
4. IPL team colours: only in the Auction area (Pranav's decision on 2026-12-08; this changes the old rule in section 6 of the handoff file). No team colours in other areas and no team themes.
5. If a visible label changes, change the e2e test that finds it. Section 8 lists the label changes.
6. Do the work in the order in section 10. Stop after each step for a check.

## 1. Tokens (Tailwind 4 `@theme` in `web/src/index.css`)

The colours are the colours that the app has now. The changes are: a light theme, soft corners, a card shadow, and 4 new names.

```css
@theme {
  --font-sans: "Archivo Variable", system-ui, sans-serif;
  --font-mono: "IBM Plex Mono", ui-monospace, monospace;   /* SQL block only; use the mono font the app has now if there is one */

  --color-blue: #2457FF;      /* main accent, hero, links on dark use --color-accent-text */
  --color-volt: #D4FF3A;      /* primary button, active nav, latest value */
  --color-volt-hover: #C6F21F;
  --color-violet: #6A3BF5;    /* Matchups, Fantasy, overseas tag */
  --color-green: #0B7A55;     /* Venues, fantasy field */
  --color-red: #E52C2C;       /* wickets */
  --color-on-volt: #0B0D12;

  --radius-card: 10px;  --radius-hero: 12px;  --radius-btn: 8px;
  --radius-tile: 8px;  --radius-cell: 6px;  --radius-pill: 999px;   /* pills are for chips and filters only */
}

:root, .dark {              /* dark is the default theme */
  --bg: #0B0D12;  --card: #161922;  --soft: #1E222D;  --line: #262A36;
  --ink: #F4F5F7; --mut: #A3A7B3;
  --accent-text: #9DB4FF;  --accent-bg: #18224A;  --stage: #10131B;
  --four: #9DB4FF; --six: #D4FF3A; --warn: #FF8A4C;
  --shadow-card: 0 1px 0 rgba(255,255,255,.03) inset, 0 10px 30px -18px rgba(0,0,0,.7);
}
.light {
  --bg: #F4F5F7;  --card: #FFFFFF;  --soft: #F0F2F5;  --line: #E1E4EA;
  --ink: #0B0D12; --mut: #5C6170;
  --accent-text: #1D46D6;  --accent-bg: #E4EAFF;  --stage: #EEF1FB;
  --four: #2457FF; --six: #6A3BF5; --warn: #B4430C;
  --shadow-card: 0 1px 2px rgba(11,13,18,.04), 0 12px 28px -20px rgba(11,13,18,.25);
}
```

Hero gradient: `linear-gradient(135deg, #4A76FF, #2457FF 45%, #1738B8)`. Violet hero: `#8A63FF, #6A3BF5, #4A22C9`. Green hero: `#14A070, #0B7A55, #075540`.

Rule for volt on white: volt is weak on a white card. In the light theme, use blue or violet where volt marks a small thing (a tab underline, a ring, a six). Volt stays for filled buttons and filled tiles with black text.

Old tokens that go away: amber `#FFB703`, orange `#FF6B1A` (use `--warn` for low-sample text), `line-strong`. Map `four-blue #7F9BFF` to `--four`.

### Type (Archivo variable, axes wdth 62-125 and wght 100-900)

| Role | Style |
|---|---|
| Display number, player name, page title | italic, weight 900, `font-stretch: 66%`, uppercase for names and titles. Sizes: 84/140 px (Ask headline), 56 px (tile number), 34/52 px (page title, phone/desktop), 24-30 px (list values) |
| Card title, small label | weight 800, `font-stretch: 125%`, 11-12 px, `letter-spacing: .1em`, uppercase |
| Body | weight 400-650, 14-16 px, line-height 1.5 |
| Note | 12 px, `--mut` |
| SQL | mono 12 px on `#07090D` |

All numbers in tables use `font-variant-numeric: tabular-nums`.

### Space and shape

Card padding 18 px (phone), 22 px (desktop). Grid gap 14 px (phone), 18 px (desktop). Page side padding 16 px (phone), 32 px (desktop). Cards: 1 px `--line` border and `--shadow-card`. No square corners and no skewed shapes (the skewed logo plate goes away; the logo is the volt tile with 3 bars, plus the word "Crease" in the display style).

## 2. Frame

One nav list for the two sizes (the app has 2 lists now that do not agree).

- Desktop (1000 px and up): a fixed left rail, 84 px wide. Icon and label for: Home, Ask, Players, Matchups, Venues, Auction, Fantasy, Plan (Game plan), Fixtures. The account avatar is at the bottom of the rail (it opens My account, or Sign in for a guest). Active item: volt fill, black icon and text.
- Desktop top bar: search field (left), 3 scope chips (right): matches, balls, days to the IPL auction. Hide the third chip if no date is known.
- Phone: top bar with logo and a search button (44 px). Bottom tab bar with 5 tabs: Home, Players, Ask, Auction, More. The More screen lists Matchups, Venues, Fantasy, Game plan, Fixtures, Account, About.
- 768 px: use the phone frame, with 2-column grids where a `g2` or `g3` grid is used.
- Footer: one line of `--mut` text with the data dates (the text that the app has now) and the links About, Fixtures, Game plan.
- Role and quota bar: a slim row below the top bar, `--soft` background, 13 px text, same text as now.
- Offline banner: a row at the top, `--warn` text on `--soft`, same text as now.

## 3. Components (`components/ui.tsx`)

| Component | New look |
|---|---|
| `Page` | Sets the frame of section 2. Max content width 1320 px. |
| `Hero` | Gradient block, radius 12, white text. Prop `tone`: blue (default), violet, green. Holds a chip, the name or title, an action row and an optional `StatStrip` and `FilterBar`. Only one hero on a screen. Screens that are forms (Auction setup, Game plan form, Players, More) use a plain page title and no hero. |
| `Tag` | Pill, 12 px, weight 700. In a hero: white 12% fill. On a card: `--soft` fill. |
| `BigName` | Display style, uppercase. |
| `StatStrip` | A row of display numbers with a 13 px label below each one, and a 1 px divider between items. Wraps to 2 rows on phone. |
| `SectionTitle` | The card-title style, with an optional note on the right in `--mut`. |
| `Tile` | Card with a small label, a 56 px number and one line of text. Fills: card (default), blue, volt, green, violet. The "bowl here" tile is a card fill with a `--warn` label. |
| `Empty` | Card with `--mut` text and one action. Never show a zero in place of "no data". |
| `Loading` | Skeleton blocks in `--soft` with the card radius. No spinner in a card. |
| `ErrorBox` | Card with a 4 px red left border, the cause and one action. |
| `SubTabs` | Text tabs with a 3 px underline (volt on dark, blue on light). Min height 44 px. Scrolls sideways on phone. |
| `FilterBar` | Pills, min height 40 px (44 px tap area with the gap). Active pill: volt fill. |
| `PlayerSearch` | Field with radius 10, 16 px text, a volt button on the right. Result list is a card. |
| Button | Height 48, radius 8, weight 700. Primary: flat volt, black text, hover `#C6F21F`. No gradient, no shine, no shadow. Secondary: card fill and 1.5 px border. On a hero: white pill. |
| Table | 14 px, header in the small-label style, 1 px row lines, numbers right-aligned. On phone the table scrolls sideways in `.scroll-x` and the first column is fixed. |

States for each control: normal; hover (the fill goes one step lighter or darker); focus (2 px outline in `--accent-text` with a 2 px offset, always visible); active (volt fill or underline); disabled (50% opacity, no pointer); loading (label changes to the action in progress and the button is disabled).

## 4. Charts (`web/src/charts/`)

All charts: an `aria-label` with the main number, a table view where the app has one now, and the low-sample marks below.

1. **Wagon wheel (shot map).** A tilted disc with a thin edge (7 px at 320 px width), max width 270 px, on a `--stage` panel. Fours are straight lines on the ground in `--four`. Sixes are arcs with a ground shadow in `--six`. Motion: lines draw in sequence, 0.2 s apart, in a 5 s loop. With `prefers-reduced-motion`, show the final frame. The mockup draws 11 sample lines; the app draws the real boundaries. If the full set is slow, draw at most 150 lines with motion and the others without motion.
2. **Pitch map.** A thin navy slab (5 px edge), max width 190 px, with zone bands and labels on the left. Balls are small dots; size and colour show the result (dot, 1-3, 4, 6, wicket in red). Shown on Home and on the Player "Pitch map" tab.
3. **Heat grid** (length by line, and bowling type by phase). Cells with radius 6. Fill is a mix of the accent colour and `--soft`: `color-mix(in srgb, accent X%, var(--soft))`, where X comes from the strike rate. Cell text: the number in display style and the balls below. Under 30 balls: no fill, a dashed border, the count only. "Bowl here" cell: card fill and a 2.5 px ring (volt on dark, black on light) with the words "Bowl here". The accent is blue for a player and violet for a matchup.
4. **Bars** (last 10 innings, first innings by season). Bar radius 4. Value above the bar in display style, label below. The latest innings is volt. A score of 0 is a 2 px line. Order: oldest on the left (the app now shows newest first; say the order in the card note).
5. **Head-to-head rows.** Name, strike rate at the right, a thin bar for balls faced, one red dot for each wicket.
6. **Venue ground model.** In the Venue hero (right side on desktop, below the filters on phone). 9 flat SVG layers in a CSS 3D stack: the field (mown stripes, rope, 30-yard ring, pitch), 7 stand rings that step up and out, and a white segmented roof. 4 floodlight poles. The stack tilts 62 degrees and turns one time in 48 s. No motion with `prefers-reduced-motion`. One generic model for all grounds is OK for the first build; the mockup model follows Wankhede (4 stands, fabric roof) and is not to scale. No WebGL and no library.
7. **Price band** (auction). A track from P10 to P90 with a tick at P50 and a dot at the current bid.

## 5. Screens with a mockup

| File | Screen | Notes |
|---|---|---|
| `01_home` | Home | Spotlight player hero, last 10 innings, quick stats, ask box, live lot, shot map, pitch map, rankings. The hero's "Ask" box keeps the placeholder and the 3 chips that the app has now. |
| `02_ask_answer` | Ask, answer | Hero with the headline number. Result table, "How we got this" SQL card, Copy link, Wrong answer. |
| `03_players` | Players | Title, search, featured players, popular stats tiles. |
| `04_player_batting` | Player, batting overview | Hero with stat strip and filters; 3 tiles; shot map; heat grid; last 10 innings. |
| `05_matchup` | Matchup detail | Violet hero with the weakest spot; type-by-phase grid; bowlers faced. |
| `06_venue` | Venue detail | Green hero; 3 tiles; season bars; phase table; faster and slower lists. |
| `07_auction_setup` | Auction setup | Team cards with a 4 px top line and a 2-colour mark in the team colours; (5 columns desktop, 2 phone), lot time, 2 buttons, rules, price bands. |
| `08_auction_live` | Auction live lot | Lot card, price band, reasons, your team tile in the team's main colour with a second-colour base line, all teams with a 2-colour mark, sticky bid bar. On phone the bid bar is fixed above the tab bar. |
| `09_gameplan` | Game plan, player plan | Form card; result hero with section chips; snapshot list; plan cards with evidence lines. |
| `10_fantasy` | Fantasy | Violet hero; field with player chips; projected points; backtest; squads table. |
| `11_fixtures` | Fixtures | Hero, league and days filters, day groups, match cards. |
| `12_more` | More (phone) | Link list. |

`*_dark.html` is the default theme. `*_light.html` is the light theme for each screen.

## 6. Screens and states with no mockup

Build these from the nearest mockup. Do not design new patterns.

| Screen or state | Use |
|---|---|
| Ask, empty | `03_players` layout: title, ask field, the example chips, the popular questions as tiles. |
| Ask: refusal, quota reached, spend cap, guest limit | The Ask hero in `--soft` (no gradient), the message text that the app has now, and one action. |
| Player, bowling overview | `04_player_batting`; stat strip with economy, wickets, average, strike rate, balls; tiles and grid from the bowling data. |
| Player tabs Shots, Pitch map, Phases | Full-width card with the chart of section 4; Phases uses 3 tiles and the phase table of `06_venue`. |
| Matchups list, Venues list | `03_players` layout with a search field and cards. |
| Auction results, squads, test auctions page | Tiles for the totals and tables from `08_auction_live`. |
| Auction plan | `09_gameplan` layout (form card, then plan cards). |
| Game plan, team plan | `09_gameplan`. |
| Sign in, My account, Accounts, Admin | A 440 px card in the centre (full width on phone), fields 50 px high with 16 px text, one volt button. Admin tables use the table style. |
| About, sources and licences | A text card, max line length 70 characters. |
| Loading, empty, error for each screen | `Loading`, `Empty`, `ErrorBox` of section 3. |

## 7. Motion

Keep it small. No ball sprite and no bouncing ball (removed on 2026-12-08). Hero bars grow one time on load. The venue ground turns slowly. The shot map and pitch map loops of section 4. The countdown bar in the bid bar. Press feedback on buttons (scale .98). All motion stops with `prefers-reduced-motion: reduce`. No other entrance animation.

## 8. Label changes (update e2e tests)

- Desktop nav item "Game plan" shows "Plan" in the rail. Keep `aria-label="Game plan"`.
- New nav items: "Home" and "Ask" on desktop; "Ask" on phone in place of "Venues".
- Last 10 innings order changes to oldest first.
- All other visible text stays the same as now.

## 9. Fixed rules that the build must keep

1. Contrast 4.5:1 or more for text. Check volt on white and `--mut` on `--soft`.
2. Tap targets 44 px or more. Text fields 16 px or more on phone.
3. No sideways page scroll at 390 px. Wide tables scroll in `.scroll-x`.
4. Honest-data marks stay: sample size, dashed low-sample cells, "counts only" text, check tags, sources, empty state in place of zero.
5. p90 under 1.5 s. Load Archivo as one variable font file (subset latin). No images in the frame.

## 10. Build order for Claude Code

1. Tokens and the light and dark classes in `index.css`; font axes.
2. Frame: rail, top bar, phone tabs, More screen, footer.
3. `components/ui.tsx` components and their states.
4. Charts.
5. Screens in this order: Home, Player, Ask, Matchup, Venue, Auction, Game plan, Fantasy, Fixtures, account screens.
6. Run the e2e tests and the 390, 768 and 1440 checks. Fix labels in the tests.

## 11. Assumptions and open points

- The nav list in section 2 is my decision. Pranav can change the 5 phone tabs.
- Team colours in the mockup are close values from memory, not official values: CSK #FFCB05/#0081E9, DC #2561AE/#EF1B23, GT #1B2A4E/#B5975A, KKR #3A225D/#F2C028, LSG #2B5BD7/#F28B00, MI #004BA0/#D1AB3E, PBKS #DD1F2D/#C0C4CC, RCB #D5152C/#C9920E, RR #EA1A85/#254AA5, SRH #F26522/#FBD000. Check them before release. Text on a team colour must pass 4.5:1 (use black on yellow, orange and pink; white on the dark colours).
- Light theme is new. If Pranav wants dark only, drop the `.light` block; nothing else changes.
- The Home hero player, the scope chip numbers "2.03M balls" and "IPL auction in 9 days" are sample content. Use real values or hide the chip.
- The mockup squads table shows 8 of 33 rows and the shot map shows 11 lines. The app shows all the data.
- I checked the mockups as still images at 390 px and 1440 px. I did not test them at 768 px or with a screen reader.
