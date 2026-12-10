# Crease phase-3 data pipeline

> **Status on 10 Dec 2026.** This pipeline built warehouse v3 for the live app: 8,887 matches, 2,033,648 balls, 126 tables. The table list with row counts is in `docs/DATA_DICTIONARY.md`. The input data (`master/`, `phase2/out/`) is licensed and is not in this repository, so the pipeline runs only where that data is present.

This folder holds the warehouse pipeline for Crease (men's T20 stats app). The pipeline reads `master/` and
`phase2/out/` (read-only). It writes only to `phase3/warehouse/`. That folder is git-ignored because it holds licensed
data. The pipeline makes no network requests. It never reads ESPN text (commentary, stories). From
`phase2/out/espn/matches.parquet` it reads only numbers, ids, times and flags.

## How to run

From the project root (Git Bash, Windows Python 3.14):

```bash
export PYTHONIOENCODING=utf-8
python -m phase3.pipeline.run --mode sample   # IPL 2024-2026 + T20I 2025-2026 -> phase3/warehouse/sample/  (15-40 s)
python -m phase3.pipeline.run --mode full     # all matches                      -> phase3/warehouse/         (about 80 s)
#   --force      rebuild the staging layer also when its inputs did not change
#   --no-sqlite  --no-duckdb  skip that output        --out DIR  other output folder

# tests (stdlib unittest; pytest also runs them)
CREASE_WAREHOUSE=phase3/warehouse/sample python -m unittest discover -s phase3/pipeline/tests -t .
CREASE_WAREHOUSE=phase3/warehouse        python -m unittest discover -s phase3/pipeline/tests -t .

# Postgres (Neon). Dry run prints the plan. --execute needs DATABASE_URL, which the user sets. Not run so far.
python -m phase3.pipeline.load_postgres [--execute]
```

- The run sets its process to below-normal priority, so the ESPN scraper keeps its CPU share.
- Each output file is written to a temporary name and then replaced. A failed run keeps the last good warehouse.
- Re-running gives the same result for the same inputs (idempotent).

Outputs (in `phase3/warehouse/`, or in `phase3/warehouse/sample/`):

| File | Contents |
|---|---|
| `parquet/<table>.parquet` | one file per table, all layers, including the 12 master tables |
| `crease.sqlite` | stdlib SQLite with the same tables. `core_ball` is a VIEW (deliveries + innings + matches + wickets + core_player). |
| `crease.duckdb` | DuckDB copy of the parquet files (`core_ball` is a table). The app can read this file. |
| `postgres_marts.sql` | Postgres 16 DDL for the new tables (core enrichments, ref, marts, catalog, the auction staging tables), indexes and grants, in the style of `sql/schema.sql`. `feat_ball_tags` is already in `sql/schema.sql`; this file does not create it again. |
| `run_manifest.json` | mode, build time, seconds per layer, row count per table |
| `_staging_cache/` | staging parquet files and input fingerprints (incremental refresh) |

Files: `config.py` (paths, constants, licences), `util.py` (registry, context, readers), `staging.py`, `core.py`,
`reference.py`, `marts.py`, `export.py`, `run.py`, `load_postgres.py`, `tests/`.

## Layers

```
 master/parquet (Cricsheet + cricreadR, stable ids)      phase2/out/*  and  phase2/out/scouts/*   (read-only)
          |                                                          |
          |                                    staging.py   stg_*  (typed copies + source + licence columns,
          |                                                         cached by input fingerprint)
          v                                                          |
 core.py       12 master tables unchanged (commentary left out) <----+
               core_season  core_player  core_venue  core_ball  core_innings_summary
               core_match_context  core_match_weather  core_player_match  core_player_team_season
 reference.py  core_match_officials  core_reviews  ref_aliases  ref_glossary  feat_ball_tags
          |
          v
 marts.py      mart_*  (players, form, matchups, game plan, venues, dew, teams, auction 2027, tags, coverage)
          |
          v
 export.py     parquet -> crease.sqlite -> crease.duckdb -> postgres_marts.sql ; etl_table_catalog
               load_postgres.py (manual, upsert) -> Neon
```

### Conventions

- Group seasons by `season_key` (not `season`). All ids are master ids. They stay the same when master is rebuilt.
- `phase`: 0 = whole innings, 1 = powerplay (overs 1-6), 2 = middle (overs 7-15), 3 = death (overs 16-20).
  All marts exclude super overs.
- Formulas (from the glossary):
  - balls faced = balls with `wides = 0`
  - bowler runs = `runs_batter + wides + noballs`
  - economy = 6 x bowler runs / legal balls
  - strike rate = 100 x runs / balls faced
  - bowler wickets = `wickets.bowler_credited`
  - batting outs do not include `retired hurt` and `retired not out`
- `bowl_kind` values: right-arm pace, left-arm pace, off-spin, leg-spin, left-arm orthodox, left-arm wrist-spin,
  spin (other), unknown. Source order: phase-2 `player_styles`, then master `bowling_styles`, then `player_meta` (parsed).
- Start time, in this order: iplt20.com official, ESPN (time published), catalog_qa merged start (published:
  Wikipedia, fixture audits), ESPN (time not published). `start_source` and `start_confidence` give the source used.
- Weather windows. The hourly rows are local 10:00-23:00.
  - Innings 1 = start + 0 to 1.5 h. Innings 2 = start + 1.75 to 3.5 h.
  - `dew_gap` = air temperature minus dew point.
  - `dew_likely_inn2` = the minimum dew gap in the innings-2 window is 3 C or less.
  - If the start time is not known, the pipeline uses the median known start hour of the competition and sets
    `start_basis = imputed_start`.
- Overseas flag: the player's nationality is not in the league home country (`config.LEAGUE_HOME`). Nationality =
  the national team of the player in master T20I/IT20 XIs, else the bio country.
- Form windows (`mart_player_form`) use only matches on dates before the match date: last 5 and 10 batting innings,
  last 10 bowling matches, last 365 days. They include all master T20 competitions.
- Privacy. Tables marked private come from terms-restricted inputs (iplt20.com, ESPN facts). They hold only numbers
  and flags. No ESPN text gets into a table. `feat_ball_tags` has no text and no evidence offsets.

## Table catalog

All 126 tables, with layer, grain, key and row count: `docs/DATA_DICTIONARY.md`. The same list is in the warehouse table `etl_table_catalog`.

## Incremental refresh

- Each staging stage lists its input files. `fingerprint()` keeps the size and modification time in
  `_staging_cache/fingerprints.json`. If the inputs of a stage did not change, the stage is read from the cache.
- The core, reference and mart layers are rebuilt on each run (about 30 s in full mode). They cannot go stale.
- **New ESPN tier.** Run `06_espn.py ... --build-only` (no network) to rebuild `phase2/out/espn/matches.parquet`. Then
  run the pipeline.
  - `stg_espn_match_facts` and `stg_match_captain_keeper` are rebuilt.
  - `core_match_context` gets the new start times, floodlit flags, captains and keepers.
  - `core_match_weather` then uses the known start hour (`start_basis` changes from `imputed_start` to `known_start`).
  - The venue, dew and toss marts and `mart_coverage` follow.
  - The full run of 23 Nov read 3,650 ESPN matches (the sample run earlier the same day read 995).
- **New weather** (new hourly rows in `phase2/out/weather/match_weather_hourly.parquet`, or the ERA5 archive fill).
  `stg_weather_hourly` is rebuilt. NASA POWER fill rows keep their own `source` and `licence`.
- **New ball tags** (`phase3/rag/index/commentary_ball_tags.parquet`). `feat_ball_tags`, `mart_ball_tags_wide` and
  `mart_ball_tag_rates` are rebuilt. A new tagger version adds rows with a new `extractor_version`.
- **Auction register and results.** When the scouts update `auction_ipl/*.csv` or `phase2/out/auction2027/*.csv`, the
  auction stages are rebuilt, and `mart_auction_player_2027` and `mart_auction_team_2027` follow. Put the results of
  16 Dec in the scout sales file (season 2027). They then go to `stg_ipl_auction_sales` and `mart_ipl_price_history`.
- **Master rebuild** (new Cricsheet matches). The ids are stable, so all tables keep their keys.
- **Postgres.** `load_postgres.py --execute` upserts every table (`INSERT ... ON CONFLICT DO UPDATE`) in one
  transaction per table and writes one `pipeline_runs` row. A second run with the same parquet files changes nothing.
  The script does not delete rows. If a source removed rows, truncate that table before the load. Surrogate ids
  (`core_reviews.review_id`, `sale_id`, `retention_id`, `candidate_id`, `sub_id`) are positional: truncate and
  reload those tables after their source changes.

## Tests (`tests/`, 28 tests)

| File | What it checks |
|---|---|
| `test_reconciliation.py` | Matches, deliveries, innings and XIs equal master (in scope). Run and wicket totals are equal across `core_ball`, `core_innings_summary`, `core_player_match`, the batting and bowling marts (phase 0 and the sum of phases 1-3) and the matchup marts. Catalog counts equal parquet and SQLite. The SQLite `core_ball` view equals the parquet on 2,000 balls. |
| `test_keys_fks.py` | The primary key is unique and not null in every table. Every declared foreign key resolves (staging tables against full master). |
| `test_form_leakage.py` | Window end date is before the match date. The first match of a player has no history. 400 random rows are recomputed with a simple filter. The current snapshot includes all matches. |
| `test_sanity.py` | Ranges for strike rate, economy, par scores, phase run rates, weather, start hours, team results, ages and coverage. Phase pars add up to the innings par. No long free text in marts. |
| `test_benchmarks.py` | Known answers from `scouts/knowledge/validation_benchmarks.csv` where master agrees: top-3 run scorers and wicket takers per season (and infobox counts), and champions (winner of the final). T20I rows are not used (their scope is one event, not the year). |
