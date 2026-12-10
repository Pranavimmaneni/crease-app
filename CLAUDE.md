# Crease – Claude Code rules

> **Status on 10 Dec 2026.** The live app reads warehouse v3: 8,887 matches, 2,033,648 balls, 9 competitions (one DuckDB file, 126 tables, built by the pipeline in `crease-data/phase3/pipeline`). The stat pages (players, venues, matchups, search), Ask, plans and fantasy all read that file. The stat pages run the page SQL through `api/app/stats/duck.py`, which builds the 6 views of `db/views.sql` as temporary tables. Postgres (Neon `crease-v2`) holds the app tables; the midterm cricket tables are still there, but no page reads them. Player and venue IDs in the warehouse are not the IDs of the midterm load.

Crease is a men's T20 cricket stats app. Phase 1 = a mobile-first web app (PWA) with stat pages and a text-to-SQL "Ask" feature. Rutgers class project, Fall 2026. Owner: Pranav Immaneni.

Read these first, in this order:
1. `docs/PRD.md` – what to build and when it is done.
2. `docs/design.md` – colors, type, layout rules. Mockup images are in `docs/mockups/`.
3. `db/schema.sql` and `docs/DATA_DICTIONARY.md` – the database.

## Writing style
- Write all docs, comments and messages to Pranav in simple English: short sentences, active voice.
- Lead with the result. Number steps. At most 5 items in a list. End a report with one next step.
- Do not invent numbers. A stat in the UI, a test or a doc comes from a query on the real data.

## Repo layout (create it in M1–M3)
```
api/        FastAPI app (Python 3.12)
  app/routers/   pages, ask, auth, admin, admin_ops, gameplan, auction, fantasy, info
  app/ask/       pipeline.py, templates_v2.py, agent_step.py, guard.py, sqlcheck.py (Phase 1 path: prompt, model, templates)
  app/agents/    router, stats_agent, text_agent, answer_check
  tests/
web/        React + Vite + TypeScript + Tailwind, vite-plugin-pwa
db/         schema.sql, schema_additions.sql, roles.sql, views.sql, load.sql, checks.sql, seed_aliases.sql
eval/       ask_questions.csv (30 questions + expected SQL), run_eval.py
docs/
```

## Data
- Clean data is NOT in this repo. It is in `~/Downloads/crease-data/` (the folder in `../crease-data` on the Desktop is an old copy; do not use it). Freeze 2 (2 Dec 2026): 8,740 matches, 1,999,338 balls. The Phase 1 pages on Neon still use 5,282 matches and 1,222,887 balls.
- Never commit data files, `.env` or keys. Add them to `.gitignore`.
- Database: PostgreSQL 18 on Neon. Connection strings come from `.env` (see `.env.example`).
- For quick local checks without Postgres, DuckDB can query the Parquet files directly.

## Cricket rules (get these right; tests must cover them)
- Super overs: leave them out of all stats (`innings.is_super_over`; 478 balls).
- Phases: 1 = overs 1–6, 2 = overs 7–15, 3 = overs 16–20. Use the `phase` column.
- Balls faced (batter) = deliveries with `wides = 0`. No-balls count as balls faced. Strike rate = runs_batter × 100 / balls faced.
- Legal balls (bowler) = `is_legal` (no wide, no no-ball). Runs conceded = runs_batter + wides + noballs (not byes, not leg-byes). Economy = runs conceded × 6 / legal balls.
- Dot ball: batter = `wides = 0 AND runs_batter = 0`; bowler = legal ball with 0 runs conceded.
- Batter outs: join `wickets.player_out_id` (not the striker: 2,241 dismissals are the non-striker). "retired hurt" and "retired not out" are not outs.
- Bowler wickets: `wickets.bowler_credited = true`.
- Batting average = runs / outs (show "–" when outs = 0). Bowling average = runs conceded / wickets.
- Bowling groups (for matchups and "weakest group"): right-arm pace, left-arm pace, off-spin, leg-spin, left-arm orthodox, left-arm wrist-spin, Unknown. Map the 28 `bowling_styles` rows to these in a seed table and show Pranav the map.
- Weakest group = lowest strike rate among groups with at least 60 balls.
- Venue: chase win % = chasing wins / matches with a result (no ties, no results). First-innings average leaves out D/L and no-result matches.
- Low sample: heat grid and tables warn under 30 balls; pitch-map dots are dashed under 15 balls.
- Pitch map counts legal balls. It uses `ball_locations.pitch_length` and `pitch_line`. Wagon wheel uses `wagon_x`, `wagon_y`. Coverage is uneven (SMAT has none). Always show "from N balls with location data" and an empty state at 0.
- Same-name players exist (10 duplicate full names). Always work with `player_id`.
- Test fixtures are in `docs/PRD.md` ("Test fixtures"). Only those numbers are checked; other mockup numbers are illustrative.

## Ask safety rules (never break these)
- Only signed-in users with quota left can reach the model. Guests get saved answers and templates only.
- Model SQL must pass `sqlcheck.py` (rules in PRD, Ask step 5): one SELECT, CTE and UNION allowed, cricket tables and `mv_*` only, function allowlist, no catalogs, add `LIMIT 200`.
- Run model SQL as login role `crease_ask` on the direct (non-pooler) Neon host, inside `BEGIN READ ONLY; SET LOCAL statement_timeout = '5s'`, then roll back.
- Never send data rows to the model. Treat model output as untrusted: render the answer sentence as plain text; fill only placeholders that match result columns.
- Never build SQL by string-joining user text. Page endpoints use bound parameters.
- Log every Ask request in `query_log`.

## How to work
- Build one milestone at a time (M1 to M6 in `docs/PRD.md`). At the end of each milestone: run the tests, show Pranav what works, and stop for a check.
- The schema additions listed in the PRD are approved. Ask before any other schema change, a paid service, a deploy, or a delete.
- If an input from "Inputs needed from Pranav" (PRD) is missing, stop and ask. Do not invent it.
- This is a Windows PC. Use Git Bash or PowerShell syntax that works there. If `psql` is not installed, write `db/load.py` (psycopg COPY) instead of asking Pranav to install it.
- Keep the Crease design. Match the mockups in `docs/mockups/`. Phone first (390 px), then desktop (1440 px).
- Commit after each working step with a clear message.

## Commands (fill in as you create them)
- Python env: `api/.venv` (Python 3.12, made with `uv`). Install: `uv pip install --python api/.venv/Scripts/python.exe -r api/requirements-dev.txt`
- API: `cd api && .venv/Scripts/python.exe -m uvicorn app.main:app --reload`
- Web: `cd web && npm run dev`
- Tests: `cd api && .venv/Scripts/python.exe -m pytest` · `cd web && npx playwright test`
- Check views on Parquet (no Postgres): `api/.venv/Scripts/python.exe db/verify_duckdb.py`
- Load data (repo root, owner role): `api/.venv/Scripts/python.exe db/load.py` runs schema.sql → schema_additions.sql → roles.sql → load.sql (COPY) → views.sql → checks.sql → fixture/role/size report. Pick steps by name, e.g. `db/load.py views checks report`.
- Bowling-group seed rows are at the top of `db/views.sql` (they need `bowling_styles` loaded first).
- Admin account: `api/.venv/Scripts/python.exe api/scripts/create_admin.py` (password typed twice, never stored in files). Reset a password: `api/scripts/reset_password.py EMAIL`.
- Playwright makes and removes its own `e2e-*@crease.test` accounts (`web/e2e/e2e_users.py`). Restart the API if a rerun hits the sign-in limit.
- PWA test (production build): `cd web && npx playwright test -c playwright.pwa.config.ts`. Smoke test a site: `api/.venv/Scripts/python.exe api/scripts/smoke_test.py URL`.
- Deploy: `render.yaml` (API on Render) and `web/vercel.json` (app on Vercel; `/api/*` goes through `web/api/origin-proxy.js` to Render). Steps in `deploy/README.md`.
- Ask gate: `eval/run_gate.py` (see below). `eval/run_eval.py` is the Phase 1 Gemini eval; production does not use that path.

## Phase 3 commands (Session A, branch session-a)
- Plan: `../crease-data/phase3/PRD_APP_BUILD.md` (PRD v2) wins over `docs/PRD.md`.
- Warehouse snapshot for dev (outside git; never open the data side's own file): `api/.venv/Scripts/python.exe api/scripts/snapshot_warehouse.py`
- Data layer `api/app/data/` (DuckDB or Postgres, `:name` params, ANSI SQL), SQL guard `api/app/data/sqlguard.py`, tools `api/app/tools/`, model adapter `api/app/llm/` (`MODEL_PROVIDER=ANTHROPIC|GEMINI`).
- Lean text index (outside git, private text): build `api/.venv/Scripts/python.exe api/scripts/build_lean_index.py`; recall `api/scripts/eval_lean_index.py`; memory `api/scripts/measure_memory.py`.
- Ask gate questions: `eval/gate_30.csv` (made by `eval/make_gate_30.py`, seed 20261125). Never put a held_out question in a prompt or an example.
- Gate answers: `api/.venv/Scripts/python.exe eval/fill_gate_30.py` fills expected_value, expected_sql and checked_against (two SQL paths). checked_by and checked_on are for the teammate who checks by hand.
- Ask v1: router `api/app/agents/router.py` (rules, then Haiku), stats agent `api/app/agents/stats_agent.py` (tools + submit_answer), answer check `api/app/agents/answer_check.py`, glue `api/app/ask/agent_step.py`.
- Ask guard (off-topic, betting, length limits): `api/app/ask/guard.py`, tests `api/tests/test_ask_guard.py`.
- Real as_of for agent SQL: `api/app/tools/asof.py` (set `ToolContext.as_of`), tests `api/tests/test_stats_asof.py`.
- Ask templates on the warehouse: `api/app/ask/templates_v2.py` (no model; used first). `eval/run_gate.py --templates-only` scores them with no model call.
- Benchmark: `eval/bench_300.csv` (made by `eval/make_bench_300.py`), run `eval/run_bench.py` (model; resumable).
- Gate run (calls the model, costs money; ask first): `api/.venv/Scripts/python.exe eval/run_gate.py --split dev`. Results in `eval/results/`.
- Text search (Mode 2): tools `api/app/tools/text_tools.py`, agent `api/app/agents/text_agent.py`, quote and citation check `api/app/agents/text_check.py`. Eval: `eval/text_60.jsonl`, run `eval/run_text.py [--judge]` (model).
- Player plan: pack `api/app/gameplan/player_plan.py`, section 6 writer `api/app/gameplan/player_writer.py`, route `POST /api/gameplan/player` (NDJSON: pack, then section 6).
- Game plan: inputs `api/app/gameplan/inputs.py` (all before the match date; leakage test in `api/tests/test_gameplan.py`), agent and plan check `api/app/gameplan/agent.py`, route `POST /api/gameplan` (NDJSON stream).
- Phase 3 app tables (Analyst role, guest model quota, settings, agent runs, auction): `db/phase3_app.sql`. Dry run `api/.venv/Scripts/python.exe db/migrate.py`; apply (owner role, ask Pranav first) `... db/migrate.py --execute`. Code works before it with the defaults in `api/app/appsettings.py`.
- Quotas and the daily spend cap: `api/app/appsettings.py` (defaults: user 10 + 2 plans, analyst 50 + 10, admin none; cap $10). Guests never use the model (decision 26 Nov): saved answers, templates, pages and the auction only. Admin pages: `api/app/routers/admin_ops.py`.
- Mock auction: pool and price model `api/app/auction/pool.py`, `valuation.py` (numpy quantile boosting; train 2018-24, test 2025-26), team plans by rules `plans.py`, routes `api/app/routers/auction.py`. Engine in the browser `web/src/auction/engine.ts`; tests `npm --prefix web run test:engine` (real data after `api/.venv/Scripts/python.exe api/scripts/dump_auction_state.py`, which writes outside git). Engine tests read `%LOCALAPPDATA%/crease/auction/state_official.json` first (the official pool), then `state.json` (old derived pool). Freeze: `python -m app.auction.freeze` (from api/). Accuracy: `python -m app.auction.accuracy FORECAST.json RESULTS.csv`. Value model v2: `python -m app.auction.value_v2_backtest` (from api/; writes value_v2_report.json and state_v2.json outside git).
- Fixtures and About: `api/app/routers/info.py`; pages `web/src/pages/Fixtures.tsx`, `About.tsx`.
- Model-free tests: `api/.venv/Scripts/python.exe -m pytest api/tests/test_sqlguard.py api/tests/test_stats_tools.py api/tests/test_llm_adapter.py api/tests/test_gate_30.py api/tests/test_lean_index.py api/tests/test_stats_agent.py api/tests/test_templates_v2.py api/tests/test_text_agent.py api/tests/test_gameplan.py`

## Project source of truth
- At the start of each task, read ~/Downloads/crease-data/CREASE_MASTER.md (sections 0, 2, 18, 19).
- When you change a decision, a schema, a model, a threshold or the status, update the master file
  in the same task: the relevant section, plus one line in sections 18 and 21.
- If the master file and the code disagree, say so and ask me which one is right.
