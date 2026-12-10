# Crease phase-3 data pipeline

> **Status on 10 Dec 2026.** This is a copy of the load pipeline that built warehouse v3 for the live app: 8,887 matches, 2,033,648 balls, 126 tables. The counts below (8,740 matches) are from the 22 Nov 2026 run. The input data (`master/`, `phase2/out/`) is licensed and is not in this repository, so the pipeline runs only where that data is present.

This folder holds the warehouse pipeline for Crease (men's T20 stats app). The pipeline reads `master/` and
`phase2/out/` (read-only). It writes only to `phase3/warehouse/`. That folder is git-ignored because it holds licensed
data. The pipeline makes no network requests. It never reads ESPN text (commentary, stories). From
`phase2/out/espn/matches.parquet` it reads only numbers, ids, times and flags.

## How to run

From the project root (Git Bash, Windows Python 3.14):

```bash
export PYTHONIOENCODING=utf-8
python -m phase3.pipeline.run --mode sample   # IPL 2024-2026 + T20I 2025-2026 -> phase3/warehouse/sample/  (15-40 s)
python -m phase3.pipeline.run --mode full     # all 8,740 matches                -> phase3/warehouse/         (about 80 s)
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

## Table catalog (full build, 23 Nov 2026 20:11 UTC)

Freshness = the latest modification time (UTC) of the input files, or the build time for derived tables.
The table `etl_table_catalog` holds the same data, plus description, column count and build seconds. It is regenerated
on each run (this README table is a copy). It is the source for the stats agent's schema card and SQL allow-list
(layers core, ref and mart where private = false).

| Table | Layer | Grain | Key | Sources | Rows | Freshness |
|---|---|---|---|---|---|---|
| `competitions` | core | one row per competition | competition_id | master/parquet | 9 | 2026-11-22 01:42 |
| `teams` | core | one row per team name | team_id | master/parquet | 219 | 2026-11-22 01:42 |
| `venues` | core | one row per ground | venue_id | master/parquet | 335 | 2026-11-22 01:42 |
| `venue_aliases` | core | one row per venue string | alias | master/parquet | 485 | 2026-11-22 01:42 |
| `bowling_styles` | core | one row per bowling style | style_id | master/parquet | 28 | 2026-11-22 01:42 |
| `players` | core | one row per player | player_id | master/parquet | 8,689 | 2026-11-22 01:42 |
| `matches` | core | one row per match | match_id | master/parquet | 8,740 | 2026-11-22 01:42 |
| `match_players` | core | one row per player per match (XI) | match_id, player_id | master/parquet | 193,037 | 2026-11-22 01:42 |
| `innings` | core | one row per innings (super overs included) | innings_id | master/parquet | 17,485 | 2026-11-22 01:42 |
| `deliveries` | core | one row per ball | delivery_id | master/parquet | 1,999,338 | 2026-11-22 01:42 |
| `wickets` | core | one row per dismissal | delivery_id, wicket_no | master/parquet | 109,649 | 2026-11-22 01:42 |
| `ball_locations` | core | one row per ball with line/length/wagon | delivery_id | master/parquet | 669,741 | 2026-11-22 01:42 |
| `core_ball` | core | one row per ball (deliveries enriched) | delivery_id | deliveries; innings; matches; wickets; core_player | 1,999,338 | built |
| `core_innings_summary` | core | one row per innings | innings_id | deliveries; wickets; innings; matches | 17,485 | built |
| `core_match_context` | core | one row per match | match_id | matches; innings; stg_official_matches; stg_espn_match_facts; stg_start_times; stg_match_captain_keeper; stg_match_home; stg_substitutions; stg_venue_geo | 8,740 | built |
| `core_match_officials` | core | one row per match, role and official | match_id, role, person_key | cricsheet_extras/officials.parquet | 32,682 | 2026-10-27 22:40 |
| `core_match_weather` | core | one row per match with hourly weather | match_id | stg_weather_hourly; core_match_context | 8,497 | built |
| `core_player` | core | one row per player | player_id | players; stg_player_styles; stg_player_bio; stg_player_caps; match_players | 8,689 | built |
| `core_player_match` | core | one row per player per match (XI) | match_id, player_id | match_players; core_ball; wickets; matches | 193,037 | built |
| `core_player_team_season` | core | player x competition x season_key x team | player_id, competition_id, season_key, team_id | core_player_match; core_player; teams | 31,275 | built |
| `core_reviews` | core | one row per DRS review | review_id | cricsheet_extras/reviews.parquet | 3,533 | 2026-10-27 22:40 |
| `core_season` | core | competition x season_key | competition_id, season_key | matches | 108 | built |
| `core_venue` | core | one row per venue | venue_id | venues; stg_venue_geo; stg_venue_boundaries; stg_venue_boundary_osm; stg_venue_attributes; matches | 335 | built |
| `stg_auction2027_purse` (private) | staging | one row per IPL team | team | auction2027/purse.csv | 10 | 2026-11-21 18:01 |
| `stg_auction2027_released` (private) | staging | player released before IPL 2027 | team, player | auction2027/released.csv | 89 | 2026-11-21 18:01 |
| `stg_auction2027_retained` (private) | staging | player retained for IPL 2027 | team, player | auction2027/retained.csv | 184 | 2026-11-21 18:01 |
| `stg_auction_pool_2027` (private) | staging | one row per candidate | candidate_id | scouts/auction_ipl/auction_pool_2027_candidates.csv | 312 | 2026-11-22 00:40 |
| `stg_bbl_power_surge` | staging | BBL innings since 2020-21 | match_id, innings_no | scouts/ball_layers/bbl_power_surge_overs.csv | 614 | 2026-11-21 20:52 |
| `stg_context_player_form` | staging | player x context league | cricsheet_key, league | scouts/auction_context/context_player_form_2024_2026.csv; context_league_summary.csv | 2,217 | 2026-11-21 19:39 |
| `stg_espn_match_facts` (private) | staging | match scraped from ESPNcricinfo | match_id | espn/matches.parquet (numbers/flags only) | 3,650 | 2026-11-23 20:07 |
| `stg_ipl_auction_sales` (private) | staging | IPL auction sale 2008-2026 | sale_id | scouts/auction_ipl/ipl_auction_prices_2008_2026.csv | 1,649 | 2026-11-22 00:37 |
| `stg_ipl_capped_status_2027` (private) | staging | one row per player | player_id | scouts/auction_ipl/player_ipl_capped_status_2027.csv | 4,169 | 2026-11-22 00:40 |
| `stg_ipl_retentions` (private) | staging | retention/icon/draft record | retention_id | scouts/auction_ipl/ipl_retentions_history.csv | 2,353 | 2026-11-22 00:37 |
| `stg_ipl_salary_by_season` (private) | staging | player x team x season | season, player_id, team_id | scouts/auction_ipl/ipl_salary_by_season.csv | 4,020 | 2026-11-22 00:37 |
| `stg_ipl_squads` (private) | staging | squad member per IPL season | season, team_id, player_key | scouts/ipl/ipl_squads.csv | 4,181 | 2026-11-22 00:12 |
| `stg_match_captain_keeper` (private) | staging | match x team | match_id, team_id | espn/matches.parquet; scouts/ipl/ipl_match_captain_keeper.csv; master | 7,907 | 2026-11-23 20:07 |
| `stg_match_home` | staging | match with a home/neutral decision | match_id | scouts/ipl/ipl_match_home_flag.csv; scouts/international/match_home_away.csv | 2,889 | 2026-11-22 01:42 |
| `stg_official_matches` (private) | staging | IPL match on iplt20.com linked to master | match_id | scouts/official_sites/official_matches.csv | 1,242 | 2026-11-22 02:58 |
| `stg_player_bio` | staging | one row per master player | player_id | player_meta.parquet; wikidata_players.csv; scouts/players_bio/player_infobox.csv | 8,689 | 2026-11-22 01:42 |
| `stg_player_caps` | staging | player with any international cap record | player_id | scouts/players_bio/player_intl_caps_summary.csv | 2,647 | 2026-11-21 22:01 |
| `stg_player_styles` | staging | one row per master player | player_id | player_styles/player_styles.csv; player_meta.parquet; master players, bowling_styles | 8,689 | 2026-11-22 01:42 |
| `stg_player_teams_history` | staging | player x club in the infobox | player_id, club | scouts/players_bio/player_teams_history.csv | 10,723 | 2026-11-21 22:01 |
| `stg_player_workload_12m` | staging | IPL-relevant player | player_id | scouts/availability_injuries/player_workload_12m.csv | 872 | 2026-11-21 20:43 |
| `stg_start_times` | staging | master match (pre-D3 set) with a merged start time | match_id | scouts/catalog_qa/start_time_coverage.csv | 5,765 | 2026-11-22 01:16 |
| `stg_substitutions` | staging | substitution event | sub_id | cricsheet_extras/substitutions.parquet; master | 1,124 | 2026-11-22 01:42 |
| `stg_team_needs_2027` (private) | staging | one row per IPL team | team | scouts/auction_ipl/team_needs_2027.csv | 10 | 2026-11-22 00:40 |
| `stg_venue_attributes` | staging | venue with any attribute | venue_id | scouts/venues_weather/venue_attributes.csv | 77 | 2026-11-21 21:10 |
| `stg_venue_boundaries` | staging | linked ground | venue_id | boundaries.csv (cricketboundary.com, CC BY-NC) | 93 | 2026-10-27 22:55 |
| `stg_venue_boundary_osm` | staging | ground with an OSM field polygon | venue_id | scouts/venues_weather/boundary_estimates_osm.csv | 112 | 2026-11-22 17:57 |
| `stg_venue_geo` | staging | one row per master venue | venue_id | scouts/venues_weather/venue_coordinates.csv, venue_elevation.csv; weather_new/venues_geocoded.csv | 335 | 2026-11-22 17:49 |
| `stg_weather_hourly` | staging | match x local hour (10:00-23:00) | match_id, local_hour | weather/match_weather_hourly.parquet; scouts/venues_weather/match_weather_fill.parquet | 118,958 | 2026-11-23 03:44 |
| `ref_aliases` | ref | entity x normalised alias | entity_type, entity_id, alias_norm | aliases/aliases.csv | 18,182 | 2026-11-21 17:50 |
| `ref_glossary` | ref | one row per glossary term | term | scouts/knowledge/glossary_ontology.csv | 84 | 2026-11-21 20:53 |
| `feat_ball_tags` | feat | ball x tag group x tag | delivery_id, tag_group, tag, source, text_source, extractor_version | phase3/rag/index/commentary_ball_tags.parquet (rules-v1) | 235,454 | 2026-11-23 20:02 |
| `mart_auction_player_2027` (private) | mart | player relevant to the IPL 2027 auction | player_id | capped status; 2027 lists; pool; sales; salaries; mart_player_form_current; context form; workload; core_player | 1,593 | built |
| `mart_auction_team_2027` (private) | mart | IPL team (2027) | team | stg_auction2027_purse; stg_team_needs_2027 | 10 | built |
| `mart_ball_tag_rates` | mart | player x role x competition x season_key x phase x tag | player_id, role, competition_id, season_key, phase, tag | mart_ball_tags_wide; core_ball | 94,476 | built |
| `mart_ball_tags_wide` | mart | ball with commentary text | delivery_id | feat_ball_tags; core_ball | 161,665 | built |
| `mart_batter_line_length` | mart | batter x competition x season_key x line x length | batter_id, competition_id, season_key, pitch_line, pitch_length | ball_locations; core_ball | 52,844 | built |
| `mart_batter_phase` | mart | batter x competition x season_key x phase (0 = all) | player_id, competition_id, season_key, phase | core_ball; wickets; core_player_match | 85,338 | built |
| `mart_batter_vs_bowler` | mart | batter x bowler (all competitions, seasons) | batter_id, bowler_id | core_ball | 273,405 | built |
| `mart_bowler_length_mix` | mart | bowler x competition x season_key x phase x length | bowler_id, competition_id, season_key, phase, pitch_length | ball_locations; core_ball | 48,965 | built |
| `mart_bowler_phase` | mart | bowler x competition x season_key x phase (0 = all) | player_id, competition_id, season_key, phase | core_ball | 67,851 | built |
| `mart_bowler_vs_hand` | mart | bowler x competition x season_key x phase x batter hand | bowler_id, competition_id, season_key, phase, batter_hand | core_ball | 129,376 | built |
| `mart_coverage` | mart | competition x season_key x layer (data health) | competition_id, season_key, layer | all layers | 2,052 | built |
| `mart_dew_match` | mart | match | match_id | core_match_context; core_match_weather; core_innings_summary | 8,497 | built |
| `mart_ipl_price_history` (private) | mart | player x IPL season x kind x team | player_id, season, kind, team_id | stg_ipl_auction_sales; stg_ipl_retentions | 3,882 | built |
| `mart_matchup_style_phase` | mart | batter x competition x season_key x phase x bowl_kind | batter_id, competition_id, season_key, phase, bowl_kind | core_ball | 271,829 | built |
| `mart_matchup_style_venue` | mart | batter x venue x pace/spin | batter_id, venue_id, pace_or_spin | core_ball | 88,671 | built |
| `mart_pitch_map` | mart | bowler x competition x season_key x line x length | bowler_id, competition_id, season_key, pitch_line, pitch_length | ball_locations; core_ball | 44,063 | built |
| `mart_player_career` | mart | player x competition x season_key | player_id, competition_id, season_key | mart_batter_phase; mart_bowler_phase; core_player_match | 31,208 | built |
| `mart_player_dismissals` | mart | player x competition x season_key x role x kind | player_id, competition_id, season_key, role, kind | wickets; core_ball | 87,899 | built |
| `mart_player_form` | mart | player x match (pre-match windows) | player_id, match_id | core_player_match | 193,037 | built |
| `mart_player_form_current` | mart | player (as of the last match in the data) | player_id | core_player_match | 7,762 | built |
| `mart_team_likely_xi` | mart | team x competition x player (last 5 matches of the latest season) | team_id, competition_id, player_id | core_player_match; core_player | 3,955 | built |
| `mart_team_phase` | mart | team x competition x season_key x phase x bat/bowl | team_id, competition_id, season_key, phase, side | core_ball | 14,615 | built |
| `mart_team_season` | mart | team (canonical) x competition x season_key | team_id, competition_id, season_key | core_player_match; core_player; core_match_context; core_ball; stg_ipl_squads | 1,831 | built |
| `mart_toss_chase_venue` | mart | venue x competition x season_key x day/night | venue_id, competition_id, season_key, day_night | core_match_context | 2,341 | built |
| `mart_venue_par_phase` | mart | venue x competition x season_key x innings x phase | venue_id, competition_id, season_key, innings_no, phase | core_innings_summary; core_match_context | 10,277 | built |
| `mart_venue_profile` | mart | venue (all-time and since 2023) | venue_id | match frame; core_venue | 335 | built |
| `mart_venue_summary` | mart | venue x competition x season_key | venue_id, competition_id, season_key | core_match_context; core_match_weather; core_innings_summary; core_ball | 1,760 | built |
| `mart_wagon` | mart | batter x competition x season_key x wagon zone | batter_id, competition_id, season_key, wagon_zone | ball_locations; core_ball | 50,874 | built |
| `mart_wagon_by_kind` | mart | batter x bowl_kind x wagon zone (all seasons) | batter_id, bowl_kind, wagon_zone | ball_locations; core_ball | 44,947 | built |
| `etl_table_catalog` | meta | warehouse table | table_name | pipeline registry | 84 | built |

Use cases and their main tables:

| Use case | Tables |
|---|---|
| Player batting/bowling by competition-season and phase, rates, dismissals | `mart_batter_phase`, `mart_bowler_phase`, `mart_player_career`, `mart_player_dismissals` |
| Recent form | `mart_player_form` (pre-match, leakage-safe), `mart_player_form_current` |
| Matchups | `mart_matchup_style_phase` (arm, pace/spin, spin type via `bowl_kind`), `mart_matchup_style_venue`, `mart_bowler_vs_hand`, `mart_batter_vs_bowler` |
| Game plan | `mart_batter_line_length`, `mart_wagon`, `mart_wagon_by_kind`, `mart_bowler_length_mix`, `mart_pitch_map`, `mart_team_likely_xi`, `mart_ball_tag_rates` |
| Venues and conditions | `mart_venue_profile`, `mart_venue_summary`, `mart_venue_par_phase`, `mart_toss_chase_venue`, `mart_dew_match`, `core_venue`, `core_match_weather` |
| Team strategy | `mart_team_season` (squad, overseas use, left-handers, spin share, Impact Player, captains, age), `mart_team_phase` |
| IPL 2027 auction | `mart_auction_player_2027`, `mart_auction_team_2027`, `mart_ipl_price_history` |
| Officials and DRS | `core_match_officials`, `core_reviews` |
| Ask (names, terms) | `ref_aliases`, `ref_glossary`, `etl_table_catalog` |
| Data health | `mart_coverage`, `etl_table_catalog` |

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

## Known gaps (what blocks use cases)

Coverage over all 8,740 matches (`mart_coverage` gives it per competition-season):

| Layer | Coverage | Effect |
|---|---|---|
| Start time and day/night | 51% of matches | Toss, chase and dew splits use about half of the matches. The weather windows of the other matches use an imputed start hour. ESPN tier t2 fills most of this. |
| Captain and keeper, both sides | 42% of matches | Captain and keeper features are partial (IPL is best). SMAT match-level captains are names only (`catalog_qa/captain_keeper_smat_match_level.csv`) and are not linked. |
| Home/neutral flag | 33% (IPL and T20I only) | Home advantage is available only for the IPL and T20Is. |
| Weather | 97% (243 matches have no ground coordinates) | No dew features for those matches. |
| Ground-level coordinates | 81% of matches (the rest city level) | For the rest, the weather point is the city centre. |
| Measured boundary size | 49% of matches (93 grounds) | `boundary_*` is empty for the other venues. OSM estimates are kept in separate columns. |
| Line/length; wagon wheel | 18%; 30% of balls (none for 2025-26) | `mart_pitch_map`, `mart_batter_line_length`, `mart_bowler_length_mix` and the wagon marts are thin for recent seasons. |
| Commentary tags | 8% of balls (rules-v1 tagger) | Tag marts use balls with text as the denominator. `feat_tag_quality` is empty (no gold set yet), so all rule tags have confidence 0.8. |
| Bowler style; batter hand | 95.6%; 96.9% of balls | Matchup marts have `unknown` bowl_kind rows. |
| Overseas flag | depends on nationality | A player with no known nationality counts as local, so overseas use can be a little low for leagues with many associate players (MLC, CPL). |

Other gaps:
- Master does not have Afghanistan's 34 T20 World Cup matches or about 132 other Afghanistan T20Is (withheld by Cricsheet).
- Squads with non-playing members exist only for the IPL (`stg_ipl_squads`). Other leagues have XIs only.
- Auction:
  - The official 2027 register is not published yet. The pool is the scout's candidate list.
  - Context-league form is one 2024-2026 total per league (no seasons, no dates), so it is not in the leakage-safe form windows.
  - ILT20 prices are missing.
  - `capped_2027` is parsed from the scout's text label (`unknown` when the label is not clear).
- Wikipedia and Wikidata were blocked for the scouts. Most dates of birth come from player_meta (ESPN metadata).
  `age_at_auction` is empty when there is no date of birth.
- Benchmarks not checked: T20I rows (event scope) and league-stage team wins (no league-stage flag in master).
- Not run: the Postgres load (no credentials, by design).

Packages: the pipeline needs only pandas, numpy, pyarrow and the standard library. `duckdb` (installed) is optional,
for `crease.duckdb`. `psycopg` (installed) is needed only for `load_postgres.py --execute`. No other package is needed.

## Scouts2 merge (25 Nov 2026)

`phase3/pipeline/s2/` adds 42 tables from `phase2/out/scouts2/` (strategy scouts): 32 staging (`stg_ctx_*` other T20
leagues, tracking, tag counts, team news, story and pitch facts) and 10 reference (`ref_rules_matrix`,
`ref_rule_change_points`, `ref_fixtures`, field templates, tactics and research principles, tag ontology v2, style gap).
- One module per group: `context_leagues`, `tracking_tags`, `knowledge`, `fixtures_news`, `text_facts`. Each registers its
  stages with `staging.stage(..., layer=...)`, so they use the same cache. `s2/__init__.py` imports them; a missing
  module is skipped with a log line.
- Each folder's `load_rules.csv` is applied at load. `s2/LOAD_RULES_APPLIED_<module>.md` lists each rule and how it was
  applied (filter, flag, map or use-time), with row counts.
- Helpers in `s2/common.py`: `clean_public` drops quote, copied-text and private-path columns; `only_master` keeps master
  ids only, so every declared foreign key resolves.
- Postgres: the new tables are in `export.PG_STAGING_LOADED`, except `stg_tracking_ball` (1.97 M rows), until the Neon
  plan size is known.
- Full build: 126 tables, 74 s; tests: 28 passed, 1,079 subtests. SQLite grew to 1.5 GB (mostly `stg_tracking_ball`);
  DuckDB is 165 MB.
