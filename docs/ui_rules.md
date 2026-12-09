# Crease UI rules (plan v4 U1, V1-V3)

Use these rules on every page. The parts are in `web/src/ui/index.tsx` and `web/src/charts/Chart.tsx`. See them on `/dev/ui` (admin only).

## 1. One screen, one job
1. A screen has 1 main action. Other actions are small text buttons.
2. Start with a `SummaryCard`: a kicker, at most 3 numbers, 1 sentence and the main action. The type allows only 3 numbers.
3. Put all other content in `Details`. It is closed by default.
4. A list shows 5 items. Use `ShowMore` for the rest.
5. AI text is short. Game plan section 6: at most 6 bullets of at most 20 words.

## 2. Labels, not sentences
1. Use a `Badge` for a state: "Low sample", "Estimate", "Data to 25 Oct", "Checked". A badge has a word, so it never uses colour alone.
2. Put method text and licence text behind an `InfoTip` (the "i" button). It opens a popover on a desktop and a bottom sheet on a phone. Escape closes it.
3. Keep the honesty labels. Make them small, but do not remove them.

## 3. Charts
1. Code makes the chart from SQL rows: `api/app/viz/spec.py` gives a Vega-Lite spec, and `<Chart spec={...} />` draws it.
2. A model never gives a chart value. It can ask for a type from `rules.ALLOWED_KINDS` and give a short title. A number in the title must be in the rows.
3. `check.py` checks every spec. When the check fails, there is no chart. The page shows the table.
4. Code picks the type from the rows:

| Rows | Chart |
|---|---|
| 1 category + 1 number | bar (sorted, value labels up to 12 bars) |
| season or date + 1 number (+ 1 series, at most 8) | line |
| 2 categories + 1 number (at most 12 × 12) | heat map |
| floor/mid/ceiling (or p10/p50/p90) + 1 category | range |
| 2 numbers + 1 name, only when asked | scatter |

5. Low sample: a row under 30 balls gets a hollow mark (a dashed cell on a heat map). The caption says it.
6. Every chart has: a title, a caption with the data date, an `aria-label` from code, "Show table" and "PNG".
7. Colours come only from `theme.ts` (same values as `palette.py`; a test checks them). Use the slots in order. Do not add colours in a page. Do not use a donut or two y-axes.
8. Use a chart in place of a number table where you can. The table stays one tap away.

## 4. Look
1. The look is in `docs/design.md` ("Spotlight", 8 Dec 2026): cards with soft corners, one gradient hero on a screen, no emoji. These declutter rules win over the design spec.
2. Tap targets are at least 44 px. No sideways page scroll at 390 px.
3. Check each page at 390 px and 1440 px.

## 5. Measure
Count the visible words above the first scroll at 390 px, before and after (L-1, L-3). The target is 40% fewer words on Game plan, Fantasy, Auction, Auction plan, Ask and Player.
