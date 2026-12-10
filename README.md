# Crease

Men's T20 cricket analytics as a web app: stat pages, a plain-English "Ask" box, team and player plans, a fantasy
team picker and a mock IPL auction. Rutgers class project, Fall 2026 (Data Management for Advanced Data Science).
Team: Pranav Immaneni, Parth Gupta, Kaitlyn Fidalgo.

- Live app: https://crease-app-eight.vercel.app
- Project page: https://pranavimmaneni.github.io/crease/

## What is live (10 Dec 2026)

- **Data:** 8,887 matches, 2,033,648 balls, 9 competitions, 2005-02-17 to 2026-12-04.
- **Warehouse:** one DuckDB file, 126 tables, 179 MiB, built by the load pipeline in `phase3/pipeline/`. The stat
  pages, Ask, plans and fantasy all read it, read only.
- **App tables:** Postgres on Neon (users, sessions, quotas, saved answers, logs).
- **Hosting:** web on Vercel; API on Azure Container Apps, reached only through the Vercel `/api` function.
- **Models:** Claude Haiku 5.5 routes each question; Claude Sonnet 5.5 writes SQL and plans. Every number comes from
  SQL rows, and code checks it.

## Folders

| Folder | What it holds |
| --- | --- |
| `api/` | FastAPI app (Python 3.12) and its tests |
| `web/` | React + Vite + TypeScript app and its page tests |
| `phase3/pipeline/` | The re-runnable load pipeline that builds the warehouse, and its tests |
| `db/` | Postgres schema, roles and grants, the page views, checks |
| `eval/` | Eval question sets, run scripts, the scale benchmark and its query plans |
| `deploy/` | Dockerfile and deploy scripts for the live site |
| `docs/` | Data dictionary and cricket rules |

The data is not in this repository, because it is licensed. The pipeline and the API read it from a data folder on
the build machine; `api/scripts/snapshot_warehouse.py` copies a warehouse for local tests.

## Set up (Windows, Git Bash)

1. Copy `.env.example` to `.env` and fill in the Neon connection strings (direct host, not `-pooler`).
2. Python: `uv venv --python 3.12 api/.venv`, then
   `uv pip install --python api/.venv/Scripts/python.exe -r api/requirements-dev.txt`.
3. Web: `cd web && npm install`.

## Commands

| Task | Command |
| --- | --- |
| Build the warehouse (about 80 s) | `python -m phase3.pipeline.run --mode full` |
| Build a small test warehouse | `python -m phase3.pipeline.run --mode sample` |
| API | `cd api && .venv/Scripts/python.exe -m uvicorn app.main:app --reload` |
| API tests | `api/.venv/Scripts/python.exe api/scripts/local_env.py test -q` |
| Web | `cd web && npm run dev` (proxies `/api` to port 8000) |
| Page tests (390 px and 1440 px) | `cd web && npx playwright test` |
| Scale benchmark | `python eval/scale/scale_bench.py` |
| Deploy the API | see `deploy/gcr/README.md` |

## API

Every stat endpoint takes the filters `?comp=IPL&from=2021&to=2024`. No filter means all competitions and seasons.
A rate is `null` when its divisor is 0; the page shows a dash.

| Endpoint | For |
| --- | --- |
| `GET /api/meta`, `/api/search?q=`, `/api/home`, `/api/featured` | Filters, search, home cards |
| `GET /api/players/{id}` and `/batting`, `/bowling`, `/batting/wagon`, `/batting/pitch-map`, `/bowling/pitch-map`, `/bowling/vs-batters` | Player pages |
| `GET /api/matchups/{batter_id}` | Heat grid (bowling group by phase), weakest spot, head to head |
| `GET /api/venues`, `/api/venues/{id}` | Venue pages |
| `POST /api/ask`, `GET /api/ask/{id}/export.csv`, `POST /api/ask/{id}/flag` | Ask |
| `POST /api/gameplan`, `POST /api/gameplan/player` | Team and player plans |
| `/api/auction/*`, `/api/fantasy/*`, `/api/fixtures` | Mock auction, fantasy, fixtures |
| `/api/auth/*`, `/api/admin/*` | Accounts, roles, quotas, spend, review |
| `GET /api/health`, `/api/ready` | Health checks |

## How Ask works

1. **Free routes first:** a saved answer (`ask_cache`), then a template. Guests get only these.
2. **Model route:** a signed-in user with quota left. The router (Haiku 5.5, `app/agents/router.py`) sends the
   question to the stats agent (Sonnet 5.5, `app/agents/stats_agent.py`) or to the text agent for rules questions.
3. **SQL guard:** one SELECT, allowed tables and functions only, a row limit, read only, 5 s.
4. **Check:** code checks every number in the answer against the SQL rows (`app/agents/answer_check.py`).
5. **Log:** every request is a row in `query_log`.

## Roles

| Role | Can do |
| --- | --- |
| guest | Stat pages, mock auction, fantasy, saved answers |
| user | + new Ask questions, plans, the auction AI plan (daily quotas) |
| analyst | + CSV export, higher quotas |
| admin | + roles, quotas, the daily spend cap, review queue |

The API checks the role on every request. Passwords use Argon2id. The session is a random token in an HttpOnly,
SameSite=Lax cookie; the database keeps only its sha256.

## Documentation

- `docs/DATA_DICTIONARY.md`: all 126 warehouse tables, with row counts, and the app tables.
- `docs/CRICKET_RULES.md`: the counting rules that the SQL and the tests use.
- `phase3/pipeline/README.md`: the load pipeline.
- `deploy/gcr/README.md`: the live deploy.
- `eval/README.md`: the eval sets and scripts.

Data licence: Cricsheet ball-by-ball data, Open Data Commons Attribution License (ODC-By).
