# Crease – Phase 1 PRD

> **Status on 10 Dec 2026.** The live app reads warehouse v3: 8,887 matches, 2,033,648 balls, 9 competitions (one DuckDB file, 126 tables, built by the pipeline in `crease-data/phase3/pipeline`). The stat pages (players, venues, matchups, search), Ask, plans and fantasy all read that file. The stat pages run the page SQL through `api/app/stats/duck.py`, which builds the 6 views of `db/views.sql` as temporary tables. Postgres (Neon `crease-v2`) holds the app tables; the midterm cricket tables are still there, but no page reads them. Player and venue IDs in the warehouse are not the IDs of the midterm load. This PRD describes Phase 1 (October). Where it says that pages and Ask read Postgres, read: the DuckDB warehouse.

25 Oct 2026 (review 1 applied) · Pranav Immaneni. Live copy with drawn diagrams: https://claude.ai/artifact/Q4t2M2s7WTKpLMLaNo1b7X (Claude Code cannot open it; this file is the source of truth).

## Summary

Phase 1 ships Crease as a working, deployed web app. It works on phones and on desktop and installs as a PWA. Anyone can look up men's T20 stats from 1.2M balls. Signed-in users can also ask new questions in plain English.

- **Product:** stat pages for players, matchups and venues, plus Ask (text-to-SQL with Gemini 2.5 Flash-Lite).
- **Data:** 5,282 matches and 1,222,887 balls from T20Is, IPL, BBL, CPL, SMAT and the T20 Blast. The data is already cleaned and checked (13 of 13 checks pass).
- **Team:** Pranav Immaneni (app and Ask), Parth Gupta and Kaitlyn Fidalgo.
- **Deadline:** the final class deliverable (working, deployed app). Open: confirm the date from the syllabus.

## Inputs needed from Pranav

Claude Code must not invent these. It stops and asks when it reaches them.

| Input | Needed by | Default if Pranav says "use default" |
| --- | --- | --- |
| Neon connection string (owner role, direct host, not `-pooler`) | M1 | — |
| `eval/ask_questions.csv`: 30 questions + expected answers, written or checked by a person | M4 | Claude Code drafts; Pranav checks every row before it counts |
| The 10 Ask templates and the 3 Home chips | M4 | The list in "Templates" below |
| Featured players for Home and the Players tab | M3 | Suryakumar Yadav, Virat Kohli, MS Dhoni, Jasprit Bumrah, Rashid Khan, Andre Russell |
| Player nickname list (`player_aliases`) | M2 | SKY, King Kohli, Boom Boom, Mahi, Hitman, ABD, Universe Boss |
| Gemini API key | M4 | — |
| Admin email for the first admin account | M5 | — |
| Render, Vercel and GitHub accounts | M6 | — |

## Users

Phase 1 has 3 user types. Only signed-in users can send a new question to the model.

| User | Login | Can do | Cannot do |
| --- | --- | --- | --- |
| Guest | None | All stat pages; templates; saved answers | Ask a new question |
| User | Email and password (free) | Everything a guest can; 10 new questions a day; own question history | Admin pages |
| Admin | Created by script (`create_admin`), not by sign-up | Data health page; Ask review queue; approve fixed SQL into the example bank | — |

A "new question" is one that misses the saved-answer cache and the templates. Each new question that reaches the model counts once, even if it fails or the SQL is refused. The automatic retry does not count again.

## Features and requirements

Every page has a phone layout (390 px) and a desktop layout (1440 px). See `docs/mockups/`. The mockups use IPL 2021–24 as an example filter. Only the numbers in "Test fixtures" are checked values; all other mockup numbers are illustrative.

| ID | Feature | Must do | Priority |
| --- | --- | --- | --- |
| F1 | Home | Ask box; 3 template chips; competition filter (All, T20I, IPL, SMAT, BBL, CPL, Blast = `VB`); 4 popular stat cards (fixed definitions, computed live; raw numbers, no "adjusted"); featured players (fixed list) | Must |
| F2 | Search | Find a player, team or venue by name. Trigram match on players (`full_name`, `scorecard_name`, `unique_name`), `player_aliases`, `teams.name`, `venue_aliases.alias`. Same-name players show team and years to tell them apart | Must |
| F3 | Player page: batter | Runs, average, strike rate, balls, fours, sixes; strike rate by phase; wagon wheel; weakest bowling group; last 10 innings | Must |
| F4 | Player page: bowler | Economy, wickets, balls, dot %, average; economy by phase; pitch map (length × line); wickets by length; vs left- and right-handers | Must |
| F5 | Matchups | Batter vs bowling group by phase (heat grid); head to head vs single bowlers | Must |
| F6 | Venue page | Chase win %; average first innings; pace vs spin wickets; first innings by season; run rate by phase (bat first vs chase); players who score faster or slower here than elsewhere (min 60 balls at the venue) | Must |
| F7 | Ask | Question → big number + one sentence + result table (up to 20 rows) + the SQL used. "Wrong answer? Tell us" button. Templates also show the ball breakdown strip | Must |
| F8 | Accounts | Sign up, sign in, sign out; quota bar "N of 10 new questions left today"; resets at midnight America/New_York. No email check or password reset in Phase 1 (admin can reset) | Must |
| F9 | Admin | Data health (table counts, 13 checks, last load from `pipeline_runs`); Ask review queue (failed and flagged questions, edit SQL, approve). The "Run data load" button in the mockup is shown disabled: out of scope | Must |
| F10 | Filters | Every page filters by competition and season range. Default: all competitions, all seasons. Season picker bounds per competition: T20I 2005–2026, IPL 2008–2026, BBL 2011–2025, CPL 2013–2026, SMAT 2016–2024, Blast 2018–2024 | Must |
| F11 | PWA | Manifest, icons, service worker; installable on Android and iPhone; offline page | Should |
| F12 | Share | Share link = the page URL with filters in the query string | Could |

**Navigation.** Phone: bottom tabs Home, Players, Matchups, Venues. Players lands on search + featured players. Venues lands on venues grouped by competition. Sign-in and account sit behind the avatar in the top bar. A player who bats and bowls gets a Batting / Bowling switch. Player sub-tabs: Overview, Shots or Pitch map, Phases. Desktop: the same pages with a top nav.

**Templates (default list).** 1. X's strike rate vs a bowling group. 2. X's economy in a phase. 3. Best strike rate at the death (min balls). 4. Best economy in the powerplay (min balls). 5. Who gets X out most. 6. X vs bowler Y head to head. 7. Chase win % at a venue. 8. Average first-innings score at a venue. 9. Most sixes in a season of a competition. 10. X's record at a venue. Home chips: "Fastest at the death", "Who gets Kohli out?", "Chasing at Wankhede".

## Data and database

PostgreSQL 18 on Neon, with pg_trgm. 13 cricket tables + app tables, about 343 MB with indexes before the views. Schema: `db/schema.sql`. Data: `../crease-data/master/` (CSV and Parquet).

**Cricket tables (read-only to the app):** competitions (6), teams (138), venues (200), venue_aliases (315), bowling_styles (28), players (4,663), matches (5,282), match_players (116,957), innings (10,585), deliveries (1,222,887), wickets (64,989), ball_locations (665,796), commentary (50,063).

**App tables:** users, question_texts, query_log, nl_sql_examples, pipeline_runs, plus the additions below.

**Schema additions (approved in this PRD; put them in `db/schema_additions.sql`):**

1. `player_aliases (alias text PK, player_id FK)` with a trigram index.
2. `ask_cache (body_hash PK, sql_text, answer_template, result_shape jsonb, source text, hits int, created_at)` for saved answers.
3. `sessions (token_hash PK, user_id FK, created_at, expires_at)`: server-side sessions, 30-day expiry, deleted on sign-out.
4. Trigram indexes on `players.scorecard_name`, `teams.name`, `venue_aliases.alias`.
5. `db/roles.sql`: login roles `crease_api` (member of `crease_app`) and `crease_ask` (member of `ask_reader`). Set `statement_timeout = '5s'` and `default_transaction_read_only = on` on `crease_ask` itself, because role settings are not inherited.

**Materialized views (`db/views.sql`).** Store sums and counts, never averages, so any season range can be added up. Exclude super overs. Grant SELECT to `ask_reader`. Refresh as the owner at the end of each load.

1. `mv_batter_phase`: batter, competition, season, phase, bowling group → balls faced, runs, outs, fours, sixes, dots.
2. `mv_bowler_phase`: bowler, competition, season, phase, batter hand → legal balls, runs conceded, wickets, dots.
3. `mv_pitch_map`: bowler, competition, season, pitch length, pitch line → legal balls, runs conceded, wickets.
4. `mv_batter_venue`: batter, venue, competition, season → balls faced, runs, outs.
5. `mv_venue_season`: venue, competition, season → matches, results, chase wins, first-innings runs total and count, pace wickets, spin wickets, unknown-style wickets.
6. `mv_innings_totals`: innings, match, competition, season, venue, innings number, batting team, won flag → runs, wickets, legal balls, runs and balls by phase.

**Data coverage (show empty states, never zeros):**

| Competition | Bowling style known | Batter hand known | Pitch map data | Wagon data |
| --- | --- | --- | --- | --- |
| T20I | 92% | 94% | 9% | 15% |
| IPL | 92% | 97% | 56% | 74% |
| BBL | 97% | 98% | 58% | 49% |
| CPL | 99% | 99% | 66% | 54% |
| SMAT | 25% | 29% | 0% | 0% |
| Blast | 100% | 100% | 0% | 99% |

Shares are of balls. Unknown style or hand goes to an "Unknown" bucket and is never dropped silently.

**Test fixtures (checked against the data, IPL 2021–24):**

- Jasprit Bumrah: economy 7.05 from 961 legal balls; death overs 7.26 from 361 balls.
- Suryakumar Yadav: 1,570 runs from 969 balls faced, strike rate 162.0, 72 sixes.
- Virat Kohli: 2,126 runs from 1,569 balls faced, strike rate 135.5.
- Wankhede Stadium: 45 matches, chasing side won 27.

## Ask pipeline

Ask tries free routes first. Only a new question from a signed-in user with quota left goes to Gemini.

```mermaid
flowchart LR
  Q[Question] --> D1{Saved answer<br/>or template?}
  D1 -- yes --> R[Run as crease_ask<br/>read-only, 5 s]
  R --> A[Answer + log]
  D1 -- no --> D2{Signed in,<br/>quota left?}
  D2 -- no --> S[Ask to sign in]
  D2 -- yes --> M[Match names] --> G[Gemini returns JSON] --> C[Check SQL]
  C -- valid --> R
```

1. **Reuse ($0):** normalize the question, hash it (`body_hash`), look it up in `ask_cache`, then try the templates (intent + matched names). No quota used.
2. **Quota:** in one transaction, take a per-user advisory lock, count today's `query_log` rows with `route = 'model'` (today = `(created_at AT TIME ZONE 'America/New_York')::date`), and insert a pending row. This blocks the 11th question even with two requests at once.
3. **Prompt:** the question, the schema of the needed tables and views only, matched player, venue and team IDs, and 3–5 close examples from `nl_sql_examples`. Never data rows. About 1,500 input tokens. Thinking off.
4. **Model output (JSON, max 400 tokens):** `{"refuse": false, "reason": "", "sql": "...", "answer_template": "{player} scores at {strike_rate} against {group}", "big_number": "strike_rate", "unit": "strike rate"}`. Non-cricket questions return `refuse: true`.
5. **Check (`sqlcheck.py`, sqlglot):** one SELECT; WITH (CTEs) and UNION allowed; tables only from the cricket list and `mv_*`; no schema prefixes; no `pg_catalog` or `information_schema`; functions only from an allowlist (aggregates, `round`, `coalesce`, `nullif`, `cast`, `case`, date parts, string basics); no `SELECT INTO`, `FOR UPDATE` or locking; add `LIMIT 200`.
6. **Run:** connection as `crease_ask`; `BEGIN READ ONLY; SET LOCAL statement_timeout = '5s'`; run; roll back. On an error, send the error to Gemini once. Still failing → status `failed`, goes to admin review.
7. **Answer:** fill the template only with column names from the result (others → refuse). Render it as plain text, never HTML. Save a good answer in `ask_cache`.

**Cost:** about $0.0002 per new question ($0.10 per 1M input tokens, $0.40 per 1M output tokens), so under $1 for 5,000. The model name is in `GEMINI_MODEL`. Gemini 2.5 Flash-Lite has no shutdown date on the Gemini API, but Google recommends Gemini 3.5 Flash-Lite for new projects. In M4, run the eval on both and keep the better one.

## Tech stack and architecture

One responsive web app talks to one API. The API holds all keys and is the only part that reaches Gemini and the database. Vercel rewrites `/api/*` to the Render API, so the browser sees one origin and the session cookie works on iPhone Safari.

```mermaid
flowchart LR
  B[Phone or desktop<br/>React + Vite PWA] -- /api via Vercel rewrite --> API[FastAPI on Render]
  API <-- SQL --> DB[(Neon PostgreSQL 18)]
  API -- prompt --> G[Gemini]
  G -- JSON --> API
  V[Vercel] -- app files --> B
```

| Layer | Choice | Status |
| --- | --- | --- |
| Frontend | React + Vite + TypeScript; Tailwind with the Crease colors; SVG charts | Proposed |
| PWA | vite-plugin-pwa (manifest, service worker, icons) | Proposed |
| Frontend host | Vercel (static + `/api` rewrite) | Proposed |
| API | FastAPI (Python 3.12), psycopg 3, Pydantic | Decided |
| API host | Render free (sleeps after 15 min, about 1 min to wake) | Proposed |
| Database | PostgreSQL 18 on Neon free (1 GB per project; sleeps after 5 min) | Decided |
| Model | Gemini through the google-genai SDK | Decided |
| SQL check | sqlglot | Proposed |
| Passwords | Argon2id (argon2-cffi) | Decided |
| Tests | pytest (API), Playwright (pages at 390 px and 1440 px) | Proposed |

Cold starts are acceptable for the class. Before a demo, open the app 2 minutes early to wake both services.

## Non-functional requirements

| Area | Requirement |
| --- | --- |
| Speed | When warm: stat pages under 1 s; saved answers under 1 s; new Ask answers under 5 s |
| Security | Ask SQL rules above. Page endpoints use bound parameters only. Admin pages escape all question text |
| Sessions | Server-side `sessions` table; cookie HttpOnly, Secure, SameSite=Lax; POST requests need header `X-Requested-With: crease` (CSRF) |
| Abuse limits | Sign-up 5 per hour per IP; sign-in 10 per 15 min per IP; guest Ask 30 per minute per IP |
| Quota | As in Ask step 2 |
| Privacy | `visitor_hash` = salted hash of the session ID (`VISITOR_SALT`); no IP addresses stored |
| Mobile | Mobile-first. Breakpoints 640 px and 1024 px. Tap targets at least 44 px. No sideways page scroll |
| Accessibility | Text contrast 4.5:1; every chart has a text label; keyboard works |
| Storage | Measure database size after M1; stay under 800 MB |
| Logging | Every Ask request goes to `query_log` |

## Out of scope and success measures

**Not in Phase 1 (Phase 2):** other leagues, RAG over commentary, pitch reports and weather reports, strategy answers, the Analyst user, Ask modes (`query_log.mode` stays `'stats'`), email checks and password reset, the "Run data load" button.

**Phase 1 is done when:**

- [ ] The app is live on a public URL and installs on an Android phone and an iPhone.
- [ ] All pages work at 390 px and 1440 px, with empty states for missing data.
- [ ] The API returns the test fixtures exactly.
- [ ] Ask answers at least 25 of the 30 checked eval questions correctly.
- [ ] Ask refuses a write, a catalog query, `pg_sleep`, and a non-cricket question.
- [ ] Guest, User and Admin each work as the Users table says; the 11th new question is blocked.

## Build milestones

Each milestone ends with something that runs and a report to Pranav. Days are working-day estimates.

1. **M1 Database (1.5 days):** roles, schema additions, load, views, checks, a `pipeline_runs` row; size report. Load with `psql` or, if psql is missing, `db/load.py` (psycopg COPY).
2. **M2 API for pages (2 days):** search, player (batter and bowler), matchups, venue, home cards; tests on the fixtures.
3. **M3 Frontend pages (3 days):** Home, Players, batter, bowler, Matchups, Venues, venue, mobile-first. SVG wagon wheel (find the batter's point in the wagon data and show Pranav a plot first), pitch map, heat grid.
4. **M4 Ask (2.5 days):** cache, templates, name matching, Gemini JSON call, SQL check, run, answer, eval on 2 models.
5. **M5 Accounts and admin (1.5 days):** sessions, sign up and sign in, limits, quota bar, `create_admin` script, data health, review queue.
6. **M6 PWA and deploy (1 day):** manifest, service worker, icons; Render + Vercel rewrite; smoke test on two phones.

Total: about 11.5 working days.
