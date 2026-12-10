# Crease · Phase 1 master datasets · data dictionary

> **Status on 10 Dec 2026.** The live app reads warehouse v3: 8,887 matches, 2,033,648 balls, 9 competitions (one DuckDB file, 126 tables, built by the pipeline in `crease-data/phase3/pipeline`). The stat pages (players, venues, matchups, search), Ask, plans and fantasy all read that file. The stat pages run the page SQL through `api/app/stats/duck.py`, which builds the 6 views of `db/views.sql` as temporary tables. Postgres (Neon `crease-v2`) holds the app tables; the midterm cricket tables are still there, but no page reads them. Player and venue IDs in the warehouse are not the IDs of the midterm load. The row counts below are those of the midterm load (22 Oct, 5,282 matches). The warehouse has the same base tables and columns (without `commentary`), with more rows; its counts are in the `etl_table_catalog` table.

Built 22 Oct 2026 by `src/build_master.py` from Cricsheet (JSON), the Cricsheet register (`people.csv`) and cricreadR (ESPNcricinfo).
Files: `master/csv/<table>.csv` (for PostgreSQL `COPY`) and `master/parquet/<table>.parquet` (for pandas).

| Table | Rows | Primary key | Foreign keys |
|---|---|---|---|
| `competitions` | 6 | competition_id | - |
| `teams` | 138 | team_id | canonical_team_id → teams, main_competition_id → competitions |
| `venues` | 200 | venue_id | - |
| `venue_aliases` | 315 | alias | venue_id → venues |
| `bowling_styles` | 28 | style_id | - |
| `players` | 4,663 | player_id | style_id → bowling_styles |
| `matches` | 5,282 | match_id | competition_id, venue_id, team ids, player_of_match_id |
| `match_players` | 116,957 | match_id + player_id | match_id, player_id, team_id |
| `innings` | 10,585 | innings_id | match_id, batting_team_id, bowling_team_id |
| `deliveries` | 1,222,887 | delivery_id | innings_id, match_id, competition_id, venue_id, batter_id, bowler_id, non_striker_id |
| `wickets` | 64,989 | delivery_id + wicket_no | delivery_id, player_out_id, fielder_id, fielder2_id |
| `ball_locations` | 665,796 | delivery_id | delivery_id |
| `commentary` | 50,063 | delivery_id | delivery_id |

## competitions

One row per competition in Phase 1.

Rows: **6** · Primary key: `competition_id` · Foreign keys: -

| Column | Type | Empty | Meaning |
|---|---|---|---|
| `competition_id` | int64 | 0% | Surrogate key. |
| `short_name` | str | 0% | Code used in the app: T20I, IPL, SMAT, BBL, CPL, VB. |
| `name` | str | 0% | Full name. |
| `grp` | str | 0% | Group for the league switcher: international, india, overseas. |
| `home_country` | str | 17% | Country of a domestic league. |
| `governing_body` | str | 0% | Board that runs the competition. |
| `is_international` | bool | 0% | True for T20Is. |

## teams

One row per team name used by the source. A renamed franchise keeps its old name as a row.

Rows: **138** · Primary key: `team_id` · Foreign keys: canonical_team_id → teams, main_competition_id → competitions

| Column | Type | Empty | Meaning |
|---|---|---|---|
| `team_id` | int64 | 0% | Surrogate key. |
| `name` | str | 0% | Name as in Cricsheet. |
| `is_international` | bool | 0% | True for national teams. |
| `member_status` | str | 70% | Full or Associate (national teams only). Ireland and Afghanistan count as Full for all years. |
| `home_country` | str | 0% | Country of the team or of its league. |
| `canonical_team_id` | int64 | 0% | Current name of the same franchise (Delhi Daredevils → Delhi Capitals). Equals team_id when there is no rename. |
| `main_competition_id` | int64 | 0% | Competition where the team plays most. |

## venues

One row per ground, after we merge spelling variants and renamed grounds.

Rows: **200** · Primary key: `venue_id` · Foreign keys: -

| Column | Type | Empty | Meaning |
|---|---|---|---|
| `venue_id` | int64 | 0% | Surrogate key. |
| `name` | str | 0% | Current name of the ground. |
| `city` | str | 14% | City (cleaned). |
| `country` | str | 1% | Country, from the GeoNames city list, with the competition and teams as hints. |
| `latitude` | float64 | 26% | City-centre latitude (for weather in Phase 2). Not the exact ground. |
| `longitude` | float64 | 26% | City-centre longitude. |
| `geo_source` | str | 26% | Where the coordinates come from. |

## venue_aliases

Every venue string in the source, mapped to one venue. The ETL uses it for new files.

Rows: **315** · Primary key: `alias` · Foreign keys: venue_id → venues

| Column | Type | Empty | Meaning |
|---|---|---|---|
| `alias` | str | 0% | Exact venue text in the Cricsheet file. |
| `venue_id` | int64 | 0% | The ground it means. |

## bowling_styles

Bowling styles from ESPNcricinfo (via cricreadR).

Rows: **28** · Primary key: `style_id` · Foreign keys: -

| Column | Type | Empty | Meaning |
|---|---|---|---|
| `style_id` | int64 | 0% | Surrogate key. |
| `name` | str | 0% | Full style text, e.g. "right-arm fast-medium /legbreak". |
| `primary_style` | str | 0% | First style in the text. |
| `arm` | str | 0% | left or right (from the primary style). |
| `pace_or_spin` | str | 0% | pace or spin (from the primary style). |

## players

One row per player in the Phase 1 matches.

Rows: **4,663** · Primary key: `player_id` · Foreign keys: style_id → bowling_styles

| Column | Type | Empty | Meaning |
|---|---|---|---|
| `player_id` | int64 | 0% | Surrogate key. |
| `scorecard_name` | str | 0% | Name on the Cricsheet scorecard, e.g. "V Kohli". |
| `full_name` | str | 0% | Full name from ESPNcricinfo when known, else the Cricsheet unique name. |
| `unique_name` | str | 0% | Cricsheet unique name. |
| `cricsheet_key` | str | 0% | Cricsheet person id (8 hex characters). |
| `cricinfo_id` | Int64 | 0% | ESPNcricinfo player id (from the Cricsheet register). |
| `batting_hand` | str | 59% | R or L. Known only for players in cricreadR. |
| `style_id` | Int64 | 70% | Bowling style. Known only for players in cricreadR. |

## matches

One row per match.

Rows: **5,282** · Primary key: `match_id` · Foreign keys: competition_id, venue_id, team ids, player_of_match_id

| Column | Type | Empty | Meaning |
|---|---|---|---|
| `match_id` | int64 | 0% | Surrogate key (ordered by date). |
| `competition_id` | int64 | 0% | Competition. |
| `season` | int64 | 0% | Year in which the season starts. |
| `season_label` | str | 0% | Season text from the source, e.g. "2023/24". |
| `match_date` | object | 0% | First day of the match. |
| `venue_id` | int64 | 0% | Ground. |
| `team1_id` | int64 | 0% | First team in the source. |
| `team2_id` | int64 | 0% | Second team. |
| `toss_winner_id` | int64 | 0% | Toss winner. |
| `toss_decision` | str | 0% | bat or field. |
| `result` | str | 0% | win, tie or no result. |
| `winner_id` | Int64 | 3% | Winner (empty for a tie or no result). |
| `win_by_runs` | Int64 | 53% | Margin in runs. |
| `win_by_wickets` | Int64 | 50% | Margin in wickets. |
| `method` | str | 97% | D/L, VJD, Awarded, ... |
| `super_over_winner_id` | Int64 | 99% | Winner of a tied match on a super over. |
| `player_of_match_id` | Int64 | 21% | Player of the match. |
| `event_name` | str | 1% | Series or tournament name. |
| `stage` | str | 92% | Final, Qualifier 1, ... |
| `match_number` | Int64 | 37% | Match number in the event. |
| `t20i_type` | str | 73% | T20Is only: FF (Full vs Full) or FA (Full vs Associate). |
| `overs` | int64 | 0% | Overs per side. |
| `source` | str | 0% | cricsheet. |
| `source_match_id` | str | 0% | Cricsheet file id. |
| `cricinfo_match_id` | Int64 | 0% | ESPNcricinfo match id. It equals the Cricsheet file id (checked on 3,318 matches). |
| `in_cricreadr` | bool | 0% | True when cricreadR has this match. |
| `has_ball_locations` | bool | 0% | True when at least one ball has line, length or wagon data. |

## match_players

The playing XI of each team in each match.

Rows: **116,957** · Primary key: `match_id + player_id` · Foreign keys: match_id, player_id, team_id

| Column | Type | Empty | Meaning |
|---|---|---|---|
| `match_id` | int64 | 0% | Match. |
| `player_id` | Int64 | 0% | Player. |
| `team_id` | int64 | 0% | Team of the player in this match. |
| `list_order` | int64 | 0% | Order in the team list (often the batting order). |

## innings

One row per innings, super overs included.

Rows: **10,585** · Primary key: `innings_id` · Foreign keys: match_id, batting_team_id, bowling_team_id

| Column | Type | Empty | Meaning |
|---|---|---|---|
| `innings_id` | int64 | 0% | Surrogate key. |
| `match_id` | int64 | 0% | Match. |
| `innings_no` | int64 | 0% | 1, 2; 3+ are super overs. |
| `batting_team_id` | int64 | 0% | Batting team. |
| `bowling_team_id` | int64 | 0% | Bowling team. |
| `is_super_over` | bool | 0% | True for a super over. |
| `target_runs` | Int64 | 57% | Target (second innings, from the source; changes after D/L). |
| `target_overs` | float64 | 57% | Overs for the target. |

## deliveries

PRIMARY TABLE. One row per ball bowled, extras included.

Rows: **1,222,887** · Primary key: `delivery_id` · Foreign keys: innings_id, match_id, competition_id, venue_id, batter_id, bowler_id, non_striker_id

| Column | Type | Empty | Meaning |
|---|---|---|---|
| `delivery_id` | int64 | 0% | Surrogate key (in match order). |
| `innings_id` | int64 | 0% | Innings. |
| `match_id` | int64 | 0% | Copied from innings (design decision D1). |
| `competition_id` | int64 | 0% | Copied from matches (D1). |
| `season` | int64 | 0% | Copied from matches (D1). |
| `venue_id` | int64 | 0% | Copied from matches (D1). |
| `over_no` | int64 | 0% | Over, 0-based (as in "19.4"). |
| `ball_in_over` | int64 | 0% | Scorecard ball number 1-6; a wide or no-ball shares the number of the next legal ball. 7 only in 7-ball overs. |
| `ball_seq` | int64 | 0% | Order inside the over, extras included. |
| `phase` | int64 | 0% | 1 powerplay (overs 1-6), 2 middle (7-15), 3 death (16-20). |
| `batter_id` | Int64 | 0% | Striker. |
| `bowler_id` | Int64 | 0% | Bowler. |
| `non_striker_id` | Int64 | 0% | Non-striker. |
| `runs_batter` | int64 | 0% | Runs off the bat. |
| `runs_extras` | int64 | 0% | All extras on this ball. |
| `runs_total` | int64 | 0% | runs_batter + runs_extras. |
| `wides` | int64 | 0% | Wide runs. |
| `noballs` | int64 | 0% | No-ball runs. |
| `byes` | int64 | 0% | Bye runs. |
| `legbyes` | int64 | 0% | Leg-bye runs. |
| `penalty` | int64 | 0% | Penalty runs. |
| `is_legal` | bool | 0% | False for a wide or no-ball. |
| `is_four` | bool | 0% | A boundary four (not run). |
| `is_six` | bool | 0% | A six. |
| `is_wicket` | bool | 0% | At least one wicket on this ball (run-outs and retirements included). |
| `has_review` | bool | 0% | A DRS review on this ball. |

## wickets

One row per dismissal.

Rows: **64,989** · Primary key: `delivery_id + wicket_no` · Foreign keys: delivery_id, player_out_id, fielder_id, fielder2_id

| Column | Type | Empty | Meaning |
|---|---|---|---|
| `delivery_id` | int64 | 0% | Ball. |
| `wicket_no` | int64 | 0% | 1; 2 only when two players are out on one ball. |
| `player_out_id` | Int64 | 0% | Player out. |
| `kind` | str | 0% | caught, bowled, run out, lbw, ... |
| `bowler_credited` | bool | 0% | True when the wicket counts for the bowler. |
| `fielder_id` | Int64 | 29% | First fielder (catcher, run-out fielder, keeper). |
| `fielder2_id` | Int64 | 98% | Second fielder in a run out. |
| `fielder_is_substitute` | object | 29% | True when the fielder was a substitute. |

## ball_locations

Line, length, shot and wagon wheel for a ball. 1:1 with deliveries (design decision D2).

Rows: **665,796** · Primary key: `delivery_id` · Foreign keys: delivery_id

| Column | Type | Empty | Meaning |
|---|---|---|---|
| `delivery_id` | int64 | 0% | Ball. |
| `source` | str | 0% | measured (ESPNcricinfo) or from_text (commentary extractor, later). |
| `pitch_line` | str | 47% | ON_THE_STUMPS, OUTSIDE_OFFSTUMP, ... |
| `pitch_length` | str | 47% | GOOD_LENGTH, FULL, SHORT, ... |
| `shot_type` | str | 2% | COVER_DRIVE, PULL, ... |
| `shot_control` | Int64 | 6% | ESPNcricinfo control code (1 controlled, 2 not controlled). |
| `wagon_x` | Int64 | 12% | Wagon-wheel x (ESPNcricinfo pixels). |
| `wagon_y` | Int64 | 12% | Wagon-wheel y. |
| `wagon_zone` | Int64 | 12% | Field zone 1-8 (empty when there is no shot). |
| `confidence` | float64 | 0% | 1.0 for measured values. |
| `model_version_id` | Int64 | 100% | Extractor version for from_text rows. |
| `source_ball_id` | Int64 | 0% | ESPNcricinfo comment id of the ball. |

## commentary

Ball-by-ball commentary text. Used by RAG in Phase 2.

Rows: **50,063** · Primary key: `delivery_id` · Foreign keys: delivery_id

| Column | Type | Empty | Meaning |
|---|---|---|---|
| `delivery_id` | int64 | 0% | Ball. |
| `title` | str | 0% | "Bowler to Batter". |
| `body` | str | 0% | Commentary text. |
| `source` | str | 0% | Where the text comes from. |
