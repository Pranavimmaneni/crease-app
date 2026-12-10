# Crease data dictionary

Warehouse v3, built on 6 Dec 2026 by the load pipeline (`phase3/pipeline/`). One DuckDB file, 179 MiB, 126 tables. Data: 8,887 men's T20 matches, 2,033,648 balls, 9 competitions, 2005-02-17 to 2026-12-04. Every row count below comes from the warehouse catalog table `etl_table_catalog`.

The live app reads this file for all cricket data. The app tables (users, sessions, quotas, saved answers) are in Postgres; see the last section.

## Layers

| Layer | Tables | What it holds |
| --- | ---: | --- |
| core | 23 | 11 `core_*` tables (balls, innings, matches, players, venues) and 12 base tables from Cricsheet |
| feat | 1 | `feat_ball_tags`: tags for each ball |
| mart | 29 | Pre-computed summaries that the pages read |
| meta | 1 | `etl_table_catalog`: this catalog |
| ref | 12 | Aliases, glossary, rules, fixtures |
| staging | 60 | Typed copies of each source, with source and licence columns |

## Main tables and their columns

### `core_ball`

Deliveries with innings number, teams, season_key, first wicket on the ball, bowler-credited wickets, batter hand and bowler style. A view in SQLite/Postgres, materialised in parquet. Grain: one row per ball (deliveries enriched). Key: `delivery_id`. Rows: 2,033,648.

| Column | Type |
| --- | --- |
| `delivery_id` | BIGINT |
| `match_id` | BIGINT |
| `innings_id` | BIGINT |
| `innings_no` | BIGINT |
| `is_super_over` | BOOLEAN |
| `competition_id` | BIGINT |
| `season_key` | VARCHAR |
| `match_date` | VARCHAR |
| `venue_id` | BIGINT |
| `batting_team_id` | BIGINT |
| `bowling_team_id` | BIGINT |
| `over_no` | BIGINT |
| `ball_in_over` | BIGINT |
| `ball_seq` | BIGINT |
| `phase` | BIGINT |
| `is_power_surge` | BOOLEAN |
| `batter_id` | BIGINT |
| `non_striker_id` | BIGINT |
| `bowler_id` | BIGINT |
| `runs_batter` | BIGINT |
| `runs_extras` | BIGINT |
| `runs_total` | BIGINT |
| `wides` | BIGINT |
| `noballs` | BIGINT |
| `byes` | BIGINT |
| `legbyes` | BIGINT |
| `is_legal` | BOOLEAN |
| `is_ball_faced` | BOOLEAN |
| `bowler_runs` | BIGINT |
| `is_four` | BOOLEAN |
| `is_six` | BOOLEAN |
| `is_batter_dot` | BOOLEAN |
| `is_bowler_dot` | BOOLEAN |
| `is_wicket` | BOOLEAN |
| `player_out_id` | BIGINT |
| `wicket_kind` | VARCHAR |
| `bowler_wickets` | BIGINT |
| `batter_hand` | VARCHAR |
| `bowler_arm` | VARCHAR |
| `bowler_pace_or_spin` | VARCHAR |
| `bowler_spin_type` | VARCHAR |
| `bowl_kind` | VARCHAR |

### `deliveries`

Master deliveries (primary table). Grain: one row per ball. Key: `delivery_id`. Rows: 2,033,648.

| Column | Type |
| --- | --- |
| `delivery_id` | BIGINT |
| `innings_id` | BIGINT |
| `match_id` | BIGINT |
| `competition_id` | BIGINT |
| `season` | BIGINT |
| `venue_id` | BIGINT |
| `over_no` | BIGINT |
| `ball_in_over` | BIGINT |
| `ball_seq` | BIGINT |
| `phase` | BIGINT |
| `batter_id` | BIGINT |
| `bowler_id` | BIGINT |
| `non_striker_id` | BIGINT |
| `runs_batter` | BIGINT |
| `runs_extras` | BIGINT |
| `runs_total` | BIGINT |
| `wides` | BIGINT |
| `noballs` | BIGINT |
| `byes` | BIGINT |
| `legbyes` | BIGINT |
| `penalty` | BIGINT |
| `is_legal` | BOOLEAN |
| `is_four` | BOOLEAN |
| `is_six` | BOOLEAN |
| `is_wicket` | BOOLEAN |
| `has_review` | BOOLEAN |

### `innings`

Master innings. Grain: one row per innings (super overs included). Key: `innings_id`. Rows: 17,779.

| Column | Type |
| --- | --- |
| `innings_id` | BIGINT |
| `match_id` | BIGINT |
| `innings_no` | BIGINT |
| `batting_team_id` | BIGINT |
| `bowling_team_id` | BIGINT |
| `is_super_over` | BOOLEAN |
| `target_runs` | BIGINT |
| `target_overs` | DOUBLE |

### `matches`

Master matches (season_key = grouping key). Grain: one row per match. Key: `match_id`. Rows: 8,887.

| Column | Type |
| --- | --- |
| `match_id` | BIGINT |
| `competition_id` | BIGINT |
| `season` | BIGINT |
| `season_label` | VARCHAR |
| `season_key` | VARCHAR |
| `match_date` | DATE |
| `venue_id` | BIGINT |
| `team1_id` | BIGINT |
| `team2_id` | BIGINT |
| `toss_winner_id` | BIGINT |
| `toss_decision` | VARCHAR |
| `result` | VARCHAR |
| `winner_id` | BIGINT |
| `win_by_runs` | BIGINT |
| `win_by_wickets` | BIGINT |
| `method` | VARCHAR |
| `super_over_winner_id` | BIGINT |
| `player_of_match_id` | BIGINT |
| `event_name` | VARCHAR |
| `stage` | VARCHAR |
| `match_number` | BIGINT |
| `t20i_type` | VARCHAR |
| `overs` | BIGINT |
| `source` | VARCHAR |
| `source_match_id` | VARCHAR |
| `cricinfo_match_id` | BIGINT |
| `in_cricreadr` | BOOLEAN |
| `has_ball_locations` | BOOLEAN |

### `match_players`

Master playing XIs. Grain: one row per player per match (playing XI). Key: `match_id, player_id`. Rows: 196,272.

| Column | Type |
| --- | --- |
| `match_id` | BIGINT |
| `player_id` | BIGINT |
| `team_id` | BIGINT |
| `list_order` | BIGINT |

### `players`

Master players. Grain: one row per player. Key: `player_id`. Rows: 8,992.

| Column | Type |
| --- | --- |
| `player_id` | BIGINT |
| `scorecard_name` | VARCHAR |
| `full_name` | VARCHAR |
| `unique_name` | VARCHAR |
| `cricsheet_key` | VARCHAR |
| `cricinfo_id` | BIGINT |
| `batting_hand` | VARCHAR |
| `batting_hand_source` | VARCHAR |
| `style_id` | BIGINT |

### `wickets`

Master wickets. Grain: one row per dismissal. Key: `delivery_id, wicket_no`. Rows: 111,615.

| Column | Type |
| --- | --- |
| `delivery_id` | BIGINT |
| `wicket_no` | BIGINT |
| `player_out_id` | BIGINT |
| `kind` | VARCHAR |
| `bowler_credited` | BOOLEAN |
| `fielder_id` | BIGINT |
| `fielder2_id` | BIGINT |
| `fielder_is_substitute` | BOOLEAN |

### `ball_locations`

Master ball locations (cricreadR measured). Grain: one row per ball with line/length/wagon. Key: `delivery_id`. Rows: 1,112,479.

| Column | Type |
| --- | --- |
| `delivery_id` | BIGINT |
| `source` | VARCHAR |
| `pitch_line` | VARCHAR |
| `pitch_length` | VARCHAR |
| `shot_type` | VARCHAR |
| `shot_control` | BIGINT |
| `wagon_x` | BIGINT |
| `wagon_y` | BIGINT |
| `wagon_zone` | BIGINT |
| `confidence` | DOUBLE |
| `model_version_id` | BIGINT |
| `source_ball_id` | BIGINT |

### `teams`

Master teams (renamed franchises keep old rows). Grain: one row per team name. Key: `team_id`. Rows: 221.

| Column | Type |
| --- | --- |
| `team_id` | BIGINT |
| `name` | VARCHAR |
| `is_international` | BOOLEAN |
| `member_status` | VARCHAR |
| `home_country` | VARCHAR |
| `canonical_team_id` | BIGINT |
| `main_competition_id` | BIGINT |

### `venues`

Master venues. Grain: one row per ground. Key: `venue_id`. Rows: 339.

| Column | Type |
| --- | --- |
| `venue_id` | BIGINT |
| `name` | VARCHAR |
| `city` | VARCHAR |
| `country` | VARCHAR |
| `latitude` | DOUBLE |
| `longitude` | DOUBLE |
| `geo_source` | VARCHAR |

### `competitions`

Master competitions. Grain: one row per competition. Key: `competition_id`. Rows: 9.

| Column | Type |
| --- | --- |
| `competition_id` | BIGINT |
| `short_name` | VARCHAR |
| `name` | VARCHAR |
| `grp` | VARCHAR |
| `home_country` | VARCHAR |
| `governing_body` | VARCHAR |
| `is_international` | BOOLEAN |

### `bowling_styles`

Master bowling styles. Grain: one row per bowling style. Key: `style_id`. Rows: 27.

| Column | Type |
| --- | --- |
| `style_id` | BIGINT |
| `name` | VARCHAR |
| `primary_style` | VARCHAR |
| `arm` | VARCHAR |
| `pace_or_spin` | VARCHAR |

### `mart_batter_vs_bowler`

Head-to-head: balls, runs, dismissals (bowler-credited), dots, 4s, 6s, first and last meeting. Grain: batter x bowler (all competitions and seasons). Key: `batter_id, bowler_id`. Rows: 280,178.

| Column | Type |
| --- | --- |
| `batter_id` | BIGINT |
| `bowler_id` | BIGINT |
| `balls` | BIGINT |
| `runs` | BIGINT |
| `dots` | BIGINT |
| `fours` | BIGINT |
| `sixes` | BIGINT |
| `matches` | BIGINT |
| `first_date` | VARCHAR |
| `last_date` | VARCHAR |
| `outs` | BIGINT |
| `strike_rate` | DOUBLE |
| `average` | DOUBLE |
| `boundary_pct` | DOUBLE |
| `dot_pct` | DOUBLE |
| `balls_per_boundary` | DOUBLE |

### `mart_matchup_style_phase`

Batter against bowler types (right/left-arm pace, off-spin, leg-spin, left-arm orthodox, left-arm wrist-spin) by phase; pace_or_spin and arm columns allow roll-ups. Grain: batter x competition x season_key x phase x bowl_kind. Key: `batter_id, competition_id, season_key, phase, bowl_kind`. Rows: 277,726.

| Column | Type |
| --- | --- |
| `batter_id` | BIGINT |
| `competition_id` | BIGINT |
| `season_key` | VARCHAR |
| `bowl_kind` | VARCHAR |
| `balls` | BIGINT |
| `runs` | BIGINT |
| `dots` | BIGINT |
| `fours` | BIGINT |
| `sixes` | BIGINT |
| `phase` | BIGINT |
| `outs` | BIGINT |
| `pace_or_spin` | VARCHAR |
| `arm` | VARCHAR |
| `strike_rate` | DOUBLE |
| `average` | DOUBLE |
| `boundary_pct` | DOUBLE |
| `dot_pct` | DOUBLE |
| `balls_per_boundary` | DOUBLE |

## All 126 tables

| Table | Layer | Grain | Key | Rows | Columns |
| --- | --- | --- | --- | ---: | ---: |
| `ball_locations` | core | one row per ball with line/length/wagon | delivery_id | 1,112,479 | 12 |
| `bowling_styles` | core | one row per bowling style | style_id | 27 | 5 |
| `competitions` | core | one row per competition | competition_id | 9 | 7 |
| `core_ball` | core | one row per ball (deliveries enriched) | delivery_id | 2,033,648 | 42 |
| `core_innings_summary` | core | one row per innings | innings_id | 17,779 | 26 |
| `core_match_context` | core | one row per match | match_id | 8,887 | 46 |
| `core_match_officials` | core | one row per match, role and official | match_id, role, person_key | 32,682 | 6 |
| `core_match_weather` | core | one row per match with hourly weather | match_id | 8,497 | 24 |
| `core_player` | core | one row per player | player_id | 8,992 | 32 |
| `core_player_match` | core | one row per player per match (XI) | match_id, player_id | 196,272 | 22 |
| `core_player_team_season` | core | one row per player, competition, season_key and team | player_id, competition_id, season_key, team_id | 31,942 | 12 |
| `core_reviews` | core | one row per DRS review | review_id | 3,533 | 16 |
| `core_season` | core | one row per competition and season_key | competition_id, season_key | 109 | 7 |
| `core_venue` | core | one row per venue | venue_id | 339 | 27 |
| `deliveries` | core | one row per ball | delivery_id | 2,033,648 | 26 |
| `innings` | core | one row per innings (super overs included) | innings_id | 17,779 | 8 |
| `match_players` | core | one row per player per match (playing XI) | match_id, player_id | 196,272 | 4 |
| `matches` | core | one row per match | match_id | 8,887 | 28 |
| `players` | core | one row per player | player_id | 8,992 | 9 |
| `teams` | core | one row per team name | team_id | 221 | 7 |
| `venue_aliases` | core | one row per venue string | alias | 493 | 2 |
| `venues` | core | one row per ground | venue_id | 339 | 7 |
| `wickets` | core | one row per dismissal | delivery_id, wicket_no | 111,615 | 8 |
| `ref_aliases` | ref | one row per entity and normalised alias | entity_type, entity_id, alias_norm | 18,184 | 8 |
| `ref_field_position_geometry` | ref | one row per fielding position | position | 44 | 18 |
| `ref_field_template_positions` | ref | one row per template x fielding position | template_id, position | 612 | 22 |
| `ref_field_templates` | ref | one row per field template | template_id | 68 | 37 |
| `ref_fixtures` | ref | one row per upcoming men's fixture or placeholder slot (23 Nov 2026 to 31 Mar 2027) | fixture_id | 138 | 27 |
| `ref_glossary` | ref | one row per glossary term | term | 84 | 15 |
| `ref_research_principles` | ref | one row per research principle | principle_id | 115 | 50 |
| `ref_rule_change_points` | ref | one row per rule change point (competition, rule_key, first season) | change_point_id | 228 | 26 |
| `ref_rules_matrix` | ref | one row per competition x season_key x rule_key | competition_code, season_key, rule_key | 3,724 | 27 |
| `ref_style_gap_players` | ref | one row per current player missing batting hand or bowling style | player_id | 1,622 | 18 |
| `ref_tactics_principles` | ref | one row per tactics principle | principle_id | 124 | 31 |
| `ref_tag_ontology_v2` | ref | one row per commentary tag or roll-up (rules-v2.3) | tag | 64 | 36 |
| `mart_auction_player_2027` | mart | player relevant to the IPL 2027 auction | player_id | 1,783 | 63 |
| `mart_auction_team_2027` | mart | IPL team (2027) | team | 10 | 32 |
| `mart_ball_tag_rates` | mart | player x role x competition x season_key x phase x tag | player_id, role, competition_id, season_key, phase, tag | 490,934 | 9 |
| `mart_ball_tags_wide` | mart | one row per ball with commentary text | delivery_id | 896,823 | 17 |
| `mart_batter_line_length` | mart | batter x competition x season_key x pitch_line x pitch_length | batter_id, competition_id, season_key, pitch_line, pitch_length | 99,883 | 19 |
| `mart_batter_phase` | mart | batter x competition x season_key x phase (0 = all) | player_id, competition_id, season_key, phase | 87,171 | 21 |
| `mart_batter_vs_bowler` | mart | batter x bowler (all competitions and seasons) | batter_id, bowler_id | 280,178 | 16 |
| `mart_bowler_length_mix` | mart | bowler x competition x season_key x phase x pitch_length | bowler_id, competition_id, season_key, phase, pitch_length | 94,865 | 10 |
| `mart_bowler_phase` | mart | bowler x competition x season_key x phase (0 = all) | player_id, competition_id, season_key, phase | 69,252 | 23 |
| `mart_bowler_vs_hand` | mart | bowler x competition x season_key x phase x batter_hand | bowler_id, competition_id, season_key, phase, batter_hand | 132,845 | 16 |
| `mart_coverage` | mart | competition x season_key x layer | competition_id, season_key, layer | 2,071 | 8 |
| `mart_dew_match` | mart | match | match_id | 8,497 | 23 |
| `mart_ipl_price_history` | mart | player x IPL season x kind | player_id, season, kind, team_id | 3,882 | 5 |
| `mart_matchup_style_phase` | mart | batter x competition x season_key x phase x bowl_kind | batter_id, competition_id, season_key, phase, bowl_kind | 277,726 | 18 |
| `mart_matchup_style_venue` | mart | batter x venue x bowler pace_or_spin | batter_id, venue_id, pace_or_spin | 91,005 | 15 |
| `mart_pitch_map` | mart | bowler x season_key x pitch_line x pitch_length | bowler_id, competition_id, season_key, pitch_line, pitch_length | 84,277 | 9 |
| `mart_player_career` | mart | player x competition x season_key | player_id, competition_id, season_key | 31,875 | 28 |
| `mart_player_dismissals` | mart | player x competition x season_key x role x kind | player_id, competition_id, season_key, role, kind | 89,553 | 7 |
| `mart_player_form` | mart | player x match (XI) | player_id, match_id | 196,272 | 35 |
| `mart_player_form_current` | mart | player | player_id | 8,051 | 30 |
| `mart_team_likely_xi` | mart | team (canonical) x competition x player (latest season_key) | team_id, competition_id, player_id | 4,030 | 17 |
| `mart_team_phase` | mart | team (canonical) x competition x season_key x phase x side | team_id, competition_id, season_key, phase, side | 14,927 | 16 |
| `mart_team_season` | mart | team (canonical) x competition x season_key | team_id, competition_id, season_key | 1,870 | 37 |
| `mart_toss_chase_venue` | mart | venue x competition x season_key x day_night | venue_id, competition_id, season_key, day_night | 2,455 | 12 |
| `mart_venue_par_phase` | mart | venue x competition x season_key x innings_no x phase | venue_id, competition_id, season_key, innings_no, phase | 10,376 | 10 |
| `mart_venue_profile` | mart | venue (all competitions; all-time and since 2023) | venue_id | 339 | 62 |
| `mart_venue_summary` | mart | venue x competition x season_key | venue_id, competition_id, season_key | 1,778 | 37 |
| `mart_wagon` | mart | batter x season_key x wagon_zone | batter_id, competition_id, season_key, wagon_zone | 88,861 | 9 |
| `mart_wagon_by_kind` | mart | batter x bowl_kind x wagon_zone (all seasons) | batter_id, bowl_kind, wagon_zone | 68,312 | 8 |
| `etl_table_catalog` | meta | one row per warehouse table | table_name | 126 | 15 |
| `feat_ball_tags` | feat | one row per ball, tag group and tag | delivery_id, tag_group, tag, source, text_source, extractor_version | 1,304,643 | 10 |
| `stg_analyst_case_studies` | staging | one row per match-linked game plan in an analyst article | case_id | 25 | 19 |
| `stg_analyst_claims` | staging | one row per analyst claim about a player or a team | claim_id | 258 | 30 |
| `stg_auction2027_purse` | staging | one row per IPL team | team | 10 | 11 |
| `stg_auction2027_released` | staging | one row per player released before IPL 2027 | team, player | 89 | 10 |
| `stg_auction2027_retained` | staging | one row per player retained for IPL 2027 | team, player | 184 | 10 |
| `stg_auction_pool_2027` | staging | one row per candidate | candidate_id | 312 | 17 |
| `stg_bbl_power_surge` | staging | one row per BBL innings since 2020-21 | match_id, innings_no | 614 | 7 |
| `stg_bowler_repertoire_stated` | staging | one row per bowler, delivery type and evidence document | repertoire_id | 180 | 16 |
| `stg_captain_keeper_fill` | staging | one row per match, team side and role (captain or keeper) inferred | match_id, team_id, role | 1,368 | 15 |
| `stg_commentary_pitch_facts` | staging | one row per pitch or ground fact statement in commentary (rules-v2.3) | fact_id | 1,872 | 23 |
| `stg_context_player_form` | staging | one row per player and context league | cricsheet_key, league | 2,217 | 15 |
| `stg_ctx_catch_positions` | staging | one row per caught dismissal in master (caught, caught and bowled) | delivery_id | 69,162 | 36 |
| `stg_ctx_competitions` | staging | one row per context competition (13 Cricsheet club T20 leagues) | ctx_competition_id | 13 | 7 |
| `stg_ctx_deliveries` | staging | one row per context-league ball | ctx_delivery_id | 517,515 | 36 |
| `stg_ctx_inferred_field_settings` | staging | level x bowling team x captain x season_key x bowler kind x phase x hand x angle sector | field_setting_id | 111,644 | 36 |
| `stg_ctx_innings` | staging | one row per context-league innings (super overs included) | ctx_innings_id | 4,564 | 14 |
| `stg_ctx_league_strength` | staging | competition x season_key x role x metric (season_key ALL = all seasons pooled) | competition_code, season_key, role, metric | 620 | 28 |
| `stg_ctx_match_players` | staging | one row per player per context-league match (XI) | ctx_match_id, ctx_player_id | 50,614 | 9 |
| `stg_ctx_matches` | staging | one row per context-league match | ctx_match_id | 2,289 | 39 |
| `stg_ctx_players` | staging | one row per player who played in a context league | ctx_player_id | 2,751 | 21 |
| `stg_ctx_teams` | staging | one row per context team name | ctx_team_id | 142 | 13 |
| `stg_ctx_venues` | staging | one row per context venue text | ctx_venue_id | 83 | 15 |
| `stg_ctx_wickets` | staging | one row per context-league dismissal | ctx_delivery_id, wicket_no | 28,581 | 15 |
| `stg_espn_case_studies` | staging | one row per hand-reviewed real game plan in an ESPNcricinfo story | case_id | 93 | 25 |
| `stg_espn_match_facts` | staging | one row per match scraped from ESPNcricinfo | match_id | 8,739 | 15 |
| `stg_espn_story_facts` | staging | one row per fact from an ESPNcricinfo preview or report story | fact_id | 58,223 | 53 |
| `stg_field_move_events` | staging | one row per field-setting event read from commentary (move, add, remove or state) | event_id | 2,567 | 35 |
| `stg_hawkeye_bowler_pace` | staging | one row per bowler and IPL season with Hawk-Eye tracking | bowler_id, season_key | 1,353 | 50 |
| `stg_icc_pitch_ratings` | staging | one row per ICC-rated international match (2019-2026, deduplicated) | rating_id | 3,317 | 19 |
| `stg_ipl_auction_sales` | staging | one row per IPL auction sale (2008-2026) | sale_id | 1,649 | 19 |
| `stg_ipl_capped_status_2027` | staging | one row per player | player_id | 4,169 | 10 |
| `stg_ipl_retentions` | staging | one row per retention/icon/draft record | retention_id | 2,353 | 13 |
| `stg_ipl_salary_by_season` | staging | one row per player, team and season | season, player_id, team_id | 4,020 | 11 |
| `stg_ipl_squads` | staging | one row per squad member per IPL season | season, team_id, player_key | 4,181 | 15 |
| `stg_match_captain_keeper` | staging | one row per match and team | match_id, team_id | 18,066 | 7 |
| `stg_match_home` | staging | one row per match with a home/neutral decision | match_id | 2,889 | 6 |
| `stg_match_officials_appointed` | staging | one row per league match with appointed officials | official_id | 53 | 17 |
| `stg_match_story_facts_official` | staging | one row per own-word fact from an official league or franchise report or preview | fact_id | 1,020 | 21 |
| `stg_official_matches` | staging | one row per IPL match on iplt20.com linked to master | match_id | 1,242 | 6 |
| `stg_pitch_report_facts` | staging | one row per pitch/conditions fact in ESPNcricinfo ball commentary | fact_row_id | 2,164 | 19 |
| `stg_player_bio` | staging | one row per master player | player_id | 8,992 | 11 |
| `stg_player_caps` | staging | one row per player with any international cap record | player_id | 2,647 | 9 |
| `stg_player_styles` | staging | one row per master player | player_id | 8,992 | 12 |
| `stg_player_teams_history` | staging | one row per player and club listed in the infobox | player_id, club | 10,723 | 7 |
| `stg_player_workload_12m` | staging | one row per IPL-relevant player | player_id | 872 | 10 |
| `stg_six_distance_events` | staging | one row per master six with a stated distance in the ball text | delivery_id | 684 | 21 |
| `stg_start_times` | staging | one row per master match (pre-D3 set) with a merged start time | match_id | 5,765 | 10 |
| `stg_substitutions` | staging | one row per substitution event | sub_id | 1,124 | 11 |
| `stg_tag_batter_shot` | staging | one row per batter, season_key and footwork/shot tag | batter_id, season_key, tag | 24,554 | 18 |
| `stg_tag_bowler_variation` | staging | one row per bowler, season_key and variation tag | bowler_id, season_key, tag | 49,697 | 18 |
| `stg_team_needs_2027` | staging | one row per IPL team | team | 10 | 30 |
| `stg_team_news` | staging | one row per player status item on an official page | news_id | 647 | 24 |
| `stg_toss_reasons` | staging | one row per hand-read toss reason in an ESPNcricinfo story | toss_reason_id | 216 | 20 |
| `stg_tracking_ball` | staging | one row per ball and tracking field (long format; IPL 2012-21, 2023-24 Hawk-Eye; IPL 2023-25 Cricinfo mirror) | delivery_id, field | 1,969,676 | 14 |
| `stg_venue_attributes` | staging | one row per venue with any attribute | venue_id | 77 | 6 |
| `stg_venue_boundaries` | staging | one row per linked ground | venue_id | 93 | 9 |
| `stg_venue_boundary_osm` | staging | one row per ground with an OSM cricket field polygon | venue_id | 112 | 7 |
| `stg_venue_geo` | staging | one row per master venue | venue_id | 339 | 9 |
| `stg_venue_pitch_profile` | staging | one row per venue, attribute and basis | venue_id, attribute, basis | 500 | 22 |
| `stg_weather_hourly` | staging | one row per match and local hour (10:00-23:00) | match_id, local_hour | 118,958 | 14 |

## App tables (Postgres)

These tables hold what users write. They are created by `db/phase3_app.sql`, `db/phase3_invites.sql` and the API migrations.

| Table | What it holds |
| --- | --- |
| `users` | Email, password hash (Argon2id), role |
| `sessions` | Sha256 of each session token, user, expiry |
| `invite_codes` | Invite codes (sign-up does not need one now) |
| `query_log`, `question_texts` | One row for each Ask request; the question text |
| `ask_cache` | Saved, checked answers that are reused |
| `nl_sql_examples` | Question and SQL pairs that an admin approved |
| `app_agent_runs` | One row for each model run, with its cost |
| `app_eval_results` | Stored eval results |
| `app_settings` | Quotas, the daily spend cap, agent switches |
| `auction_pools`, `auction_team_plans`, `auction_runs`, `auction_plan_versions`, `auction_plan_chat` | Mock auction data and saved plans |
| `pipeline_runs` | Data refresh runs started from the admin page |

The cricket tables of the midterm load (5,282 matches) are still in this Postgres database. No page reads them.
