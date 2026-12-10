# Load rules applied: fixtures_news (league_reports_teamnews LR1-LR13; local_fixes has no load_rules.csv)

Module: `phase3/pipeline/s2/fixtures_news.py`. Counts are before -> after.

| Rule | Table | How applied | Rows |
|---|---|---|---|
| LR1 | stg_match_story_facts_official | flag `use_main` (hand-read, or rule-structured of 4 types). Rows kept. | 1,020 -> 1,020; use_main = true on 338 |
| LR2 | stg_match_story_facts_official | flag `pre_match_cut` (any_later_match 28, before_match_day 18, own_match_check_published_at 45) + `published_at` UTC. Final cut against match start is use-time. | 91 usable rows flagged; 1,020 kept |
| LR3 | stg_match_story_facts_official | flag `is_primary_fact` (false on repeat of match_id + fact_type + player_id, rows with match_id only). Flag, not drop. | 1,020 -> 1,020; 60 flagged false |
| LR4 | stg_team_news | filter: rows with dup_primary = false dropped; dup_group kept | 668 -> 647 |
| LR5 | stg_team_news | flag `use_status` = false when multi_status_flag = true and not hand-read; `multi_status_flag` kept | 647 -> 647; 17 flagged |
| LR6 | stg_team_news | flag `team_id_certain` (team_id present and team_player_check = seen or hand-read); team_id is a master id or null | 358 rows with team_id; 306 certain |
| LR7 | stg_team_news | map: `expected_return` not loaded; candidates joined from local_fixes/team_news_return_dates.csv on news_id (derived_return_date, return_phrase_kind, return_confidence) | 41 candidates -> 39 joined (2 sit on dropped duplicate rows); 13 with a derived date kept |
| LR8 | ref_fixtures | flag `row_type` / `is_placeholder` (22 slot rows without teams). Rows kept. | 138 -> 138; 116 match, 22 placeholder |
| LR9 | ref_fixtures | map: `team1_id`/`team2_id` master only; ILT20 context ids in `ctx_team1_ids`/`ctx_team2_ids` (no FK) | 85 rows with master teams; 27 with context ids |
| LR10 | ref_fixtures | map: `venue_id` master only (from local_fixes `master_venue_id`; rejected ids 200, 81, 49 are gone); `venue_name` kept | 138 -> 138; 111 with venue_id |
| LR11 | none | not applicable: upcoming_fixtures_unclear.csv (4 rows) is not loaded | 4 -> 0 |
| LR12 | none | not applicable: reports_index.csv is a work file and is not loaded | - |
| LR13 | stg_match_officials_appointed | filter: one row per (league, match_id) for rows with a match_id; unlinked rows kept | 53 -> 53 (no repeats found); 16 with master match_id |

Totals: applied at load as filter 2 (LR4, LR13), as flag 6 (LR1, LR2, LR3, LR5, LR6, LR8), as map 3 (LR7, LR9, LR10); use-time part inside LR2 (published_at before match start); not applicable 2 (LR11, LR12).

## local_fixes (no load rules)

| Table | Source | Rows | Notes |
|---|---|---|---|
| ref_fixtures | fixtures_linked.csv (+ row_type and 14 missing source_url from upcoming_fixtures.csv) | 138 | Chosen over upcoming_fixtures.csv: same 138 rows, same order; it has the context team ids, venue review and 3 renamed T20I venues. |
| stg_icc_pitch_ratings | icc_pitch_ratings_all.csv | 3,317 | venue_id only for high or medium links (2,267); 266 low links go to `venue_id_guess` (no FK); match_id on 917 men's T20I rows. |
| stg_captain_keeper_fill | captain_keeper_free_fill.csv | 1,368 | all ids master; key = match_id, team_id, role. Inferred values, medium rows only for a fill. |
| ref_style_gap_players | style_gap_current_players.csv | 1,622 | all player_id master. |
