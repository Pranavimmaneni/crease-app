# Crease

Men's T20 cricket stats as a mobile-first web app (PWA), with a plain-English "Ask" box.
Rutgers class project, Fall 2026. Owner: Pranav Immaneni.

Live: https://crease-app-eight.vercel.app (web on Vercel) · API: Azure Container Apps, reached only through the Vercel `/api` function. How to deploy: `deploy/gcr/README.md` (the older `deploy/README.md` describes the Render plan, which is not used).

> **Status on 10 Dec 2026.** The live app reads warehouse v3: 8,887 matches, 2,033,648 balls, 9 competitions (one DuckDB file, 126 tables, built by the load pipeline in `phase3/pipeline/`; run `python -m phase3.pipeline.run --mode full` where the input data is present). The stat pages (players, venues, matchups, search), Ask, plans and fantasy all read that file. The stat pages run the page SQL through `api/app/stats/duck.py`, which builds the 6 views of `db/views.sql` as temporary tables. Postgres (Neon `crease-v2`) holds the app tables; the midterm cricket tables are still there, but no page reads them. Player and venue IDs in the warehouse are not the IDs of the midterm load.

What to build: `docs/PRD.md`. Look and layout: `docs/design.md` and `docs/mockups/`. Database: `db/schema.sql` and `docs/DATA_DICTIONARY.md`.

## Folders
| Folder | What it holds |
| --- | --- |
| `api/` | FastAPI app (Python 3.12) |
| `web/` | React + Vite + TypeScript app |
| `db/` | Schema, roles, views, checks and the loader |
| `eval/` | Ask eval questions (M4) |
| `docs/` | PRD, design, data dictionary, mockups |

The data is not in this repo. It is in `~/Downloads/crease-data/` (the API reads a snapshot of its warehouse: `api/scripts/snapshot_warehouse.py`; on Render it comes from R2: `api/scripts/fetch_data.py`).

## Set up (Windows, Git Bash)
1. Copy `.env.example` to `.env` and fill in the Neon strings (direct host, not `-pooler`).
2. Python: `uv venv --python 3.12 api/.venv` then `uv pip install --python api/.venv/Scripts/python.exe -r api/requirements-dev.txt`.
3. Web: `cd web && npm install`.

## Commands
| Task | Command |
| --- | --- |
| Check the views on the Parquet files (no Postgres) | `api/.venv/Scripts/python.exe db/verify_duckdb.py` |
| Load the database (all steps) | `api/.venv/Scripts/python.exe db/load.py` |
| Rebuild the views and re-run checks | `api/.venv/Scripts/python.exe db/load.py views checks report` |
| API | `cd api && .venv/Scripts/python.exe -m uvicorn app.main:app --reload` |
| API tests | `cd api && .venv/Scripts/python.exe -m pytest` |
| Web | `cd web && npm run dev` (proxies /api to port 8000) |
| Page tests (390 px and 1440 px) | `cd web && npx playwright test` (starts both servers if needed) |

`db/load.py` runs `schema.sql`, `schema_additions.sql`, `roles.sql`, the CSV load (`load.sql`), `views.sql` and `checks.sql` in that order. Then it checks the test fixtures, the login roles and the database size. It stops without changes if the schema or data is already there.

## API (M2)
Every stat endpoint takes the filters `?comp=IPL&from=2021&to=2024` (comp: T20I, IPL, SMAT, BBL, CPL, VB). No filter means all competitions and seasons. A rate is `null` when its divisor is 0; the UI shows "–".

| Endpoint | Page |
| --- | --- |
| `GET /api/meta` | Competitions and season ranges (filter chips) |
| `GET /api/search?q=` | Players (names and nicknames), teams, venues |
| `GET /api/home` | The 4 popular stat cards |
| `GET /api/featured` | Featured players with one headline stat (SR or economy) |
| `GET /api/players/{id}` | Player header: name, hand, style, teams, years |
| `GET /api/players/{id}/batting` | Batter: summary, phases, bowling groups, weakest group, last 10 innings |
| `GET /api/players/{id}/batting/wagon` | Wagon wheel: fours and sixes, runs by zone |
| `GET /api/players/{id}/batting/pitch-map` | Batter strike rate by length and line |
| `GET /api/players/{id}/bowling` | Bowler: summary, phases, vs left- and right-handers |
| `GET /api/players/{id}/bowling/pitch-map?hand=R\|L` | Bowler economy by length and line, wickets by length |
| `GET /api/players/{id}/bowling/vs-batters` | Bowler head to head vs batters |
| `GET /api/matchups/{batter_id}` | Heat grid (group x phase), weakest spot, head to head vs bowlers |
| `GET /api/venues` | Venues grouped by competition |
| `GET /api/venues/{id}` | Venue: chase win %, first innings, pace vs spin, run rate by phase, faster/slower here |

## Ask (M4)
`POST /api/ask {"question": "..."}` with the header `X-Requested-With: crease`. `POST /api/ask/{query_id}/flag` marks a wrong answer.

1. **Free routes first:** a saved answer (`ask_cache`), then a template (`api/app/ask/templates_v2.py`). Guests get only these.
2. **Model route:** a signed-in user with quota left (10 a day, reset at midnight New York time). Router (Haiku 5.5, `app/agents/router.py`) → stats agent (Sonnet 5.5, `app/agents/stats_agent.py`) with SQL tools, or the text agent for rules questions → every number checked against the SQL rows in code (`app/agents/answer_check.py`). SQL runs as `crease_ask`, read-only, 5 s.
3. **Every request** is logged in `query_log`.

The Phase 1 path (Gemini text-to-SQL, `prompt.py`, `model.py`, `templates.py`) is still in the code for its tests and `eval/run_eval.py`; production does not use it.

## Accounts and admin (M5)
1. **Accounts:** `POST /api/auth/signup`, `/signin`, `/signout` (all need `X-Requested-With: crease`), `GET /api/auth/me` (user and quota), `GET /api/auth/history` (my last 50 questions). Passwords use Argon2id. The session is a random token in an HttpOnly, SameSite=Lax cookie (`crease_session`); the database keeps only its sha256. Sessions last 30 days.
2. **Limits per IP (in memory):** sign-up 5 an hour, sign-in 10 per 15 minutes, guest Ask 30 a minute. Restart the API to reset them.
3. **Admin:** `GET /api/admin/health`, `GET /api/admin/review?kind=all|failed|no_rows|time_limit|flagged|refused`, `POST /api/admin/review/{id}/test|approve|dismiss`. Approving adds the SQL to `nl_sql_examples`, saves it in `ask_cache` (source `admin`) and marks the question fixed. Admin SQL passes the same `sqlcheck.py` and runs as `crease_ask`.
4. **Pages:** `/signin`, `/signup`, `/account`, `/admin`.

| Task | Command (repo root) |
| --- | --- |
| Make the first admin (asks for the password twice; uses `ADMIN_EMAIL` from `.env`) | `api/.venv/Scripts/python.exe api/scripts/create_admin.py` |
| Reset a user's password | `api/.venv/Scripts/python.exe api/scripts/reset_password.py someone@example.com` |

The Playwright tests make their own `e2e-*@crease.test` accounts (`web/e2e/e2e_users.py`) and remove them at the end.

## PWA and deploy (M6)
The web app installs on Android and iPhone (manifest, icons, service worker). Stat pages you opened work offline; Ask and sign-in need a connection. The service worker is off in `npm run dev`: run `npm run build` and `npm run preview` to try it.

| Task | Command |
| --- | --- |
| Offline test on the production build | `cd web && npx playwright test -c playwright.pwa.config.ts` |
| Remake the icons | `cd web && node scripts/make-icons.mjs` |
| Smoke test a running site | `api/.venv/Scripts/python.exe api/scripts/smoke_test.py https://YOUR-SITE.vercel.app` |

Deploy: see `deploy/README.md` (one origin: Vercel serves the app and sends `/api/*` through `web/api/origin-proxy.js` to Render, so the session cookie works on iPhone Safari; data files from R2; production branch `master`). After a deploy, run the smoke test on the Vercel URL.
