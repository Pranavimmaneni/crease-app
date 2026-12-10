# Load rules applied: text_facts

Module: `phase3/pipeline/s2/text_facts.py`. Date: 2026-11-25. This file uses ASD-STE100 Simplified Technical English.

All 8 tables are private (ESPNcricinfo stories and commentary, iplt20.com bios, analyst articles, DBpedia / ICC pages).
The stages do not read any `private/` folder.

## Text rule (all tables)

- All quote columns are dropped (`quote_under_15_words`, `plan_quote_under_15_words`, `outcome_quote_under_15_words`).
- `name_as_written` (raw list text, can be junk) is dropped. `name_clean` stays (player name only).
- Copy check: a hand-written text is compared with its own quote. If the text and the quote share a run of 6 or more
  words, the text is set to null and the `*_withheld` flag is true. Rule templates are checked without their list of
  player names (names are not copied text).
  - stg_espn_story_facts.fact: 30 of 58,223 (all toss_reason rows; `reason_words` in stg_toss_reasons still hold the reason).
  - stg_espn_case_studies: plan_described 19 of 93, outcome_as_reported 4 of 93.
  - stg_toss_reasons.reason_summary (was `fact`): 30 of 216.
  - stg_venue_pitch_profile.value_text: 2 of 500 (venues 49 and 61, wind note).
- `source_url` of the 148 commentary roll-up rows named a private snapshot file. It is replaced with a public pointer.
- Max string length: 495 characters (stg_analyst_claims.verify_sql_hint).

## local_text_extract (11 rules)

| rule_id | table | how applied | rows before -> after |
|---|---|---|---|
| (README / H2) use_as = exclude | stg_espn_story_facts | filter: 276 field_plan_mentioned rows dropped (13 of 15 sample rows were wrong) | 58,499 -> 58,223 |
| LR01 | stg_espn_story_facts, stg_toss_reasons, stg_espn_case_studies | use-time: `usable_pre_match` kept; it is the leakage test, not the date (stage description) | 47,138 of 58,223; 73 of 216; 56 of 93 are true |
| LR02 | candidates/*.csv | not applicable: claims candidates not loaded (see below) | 0 |
| LR03 | stg_espn_story_facts | flag `h2h_usable` = h2h_master_check in (pair_in_master, roles_swapped_by_master); master_*_before kept | 76 of 81 head-to-head rows |
| LR04 | stg_espn_story_facts | flag `xi_pick_usable` = likely_xi AND xi_list_ok AND option_rank = 1; map: name_clean kept, name_as_written dropped | 35,531 of 38,842 likely_xi rows |
| LR05 | stg_espn_story_facts | use-time: likely_xi player_id is the pre-match pool id, not who played (stage description) | 58,223 -> 58,223 |
| LR06 | stg_espn_story_facts | flag `player_id_confirmed` = player_id_status in (only_player_named, list_name); player_ids_all kept as candidates | 45,591 true; 8,417 first_of_N rows false |
| LR07 | stg_bowler_repertoire_stated | flag `use_as_repertoire` = usable AND (evidence = stated_in_bio OR n_story_mentions >= 2) | 180 -> 180 (39 true; usable 52) |
| LR07 | batter_shot_stated, bowler_slower_ball_unspecified | not applicable: files not loaded | 0 |
| LR08 | stg_bowler_repertoire_stated | use-time: date_basis kept; retrieval-date rows not for back-tests (stage description) | 25 of 180 rows have retrieval_date_not_page_date |
| LR09 | stg_espn_case_studies | filter: review_status = kept_real_plan | 657 -> 93 (56 with outcome "not checked": use-time, compute from verify_sql_hint) |
| LR10 | all 4 tables | filter (columns): quote columns dropped; copy check above | 0 quote columns |
| LR11 | stg_espn_story_facts | use-time: tags of pitch_remark, dew_remark, pitch_section are hints only (stage description) | 4,731 rows |

Not loaded from this folder:
- `candidates/player_scouting_claims_espn.csv` stat_stated rows (286, load_as_knowledge = true) and
  `candidates/team_tactics_claims_espn.csv` (0 rows with load_as_knowledge = true): SKIPPED. Without the quote,
  `numbers_as_stated` is a bare number ("20 matches", "15 wickets") with no stat context; `period` is empty in 205 of
  286 rows; the sample has parse errors. Master has the IPL and T20I deliveries, so the app can compute these numbers.
- `batter_shot_stated.csv` (2 usable rows), `bowler_slower_ball_unspecified.csv`, `player_role_notes.csv`,
  `press_text_facts_ipl.csv`, `priority_players.csv`, `story_read_log.csv`, `unlinked*.csv`: work files or too few
  usable rows.

## analyst_writing (8 rules)

| rule_id | table | how applied | rows before -> after |
|---|---|---|---|
| LR001 | stg_analyst_claims | flag `usable_current_form` = staleness_flag = current (with LR004); all rows kept as history | 258 -> 258 (140 true) |
| LR002 | stg_analyst_claims | use-time: published_date < match_date (stage description); flag `dates_ok` = data_period_end <= published_date | 258 of 258 dates_ok |
| LR003 | stg_analyst_case_studies | flag `usable_pre_match_strict` = usable_pre_match AND published_date < master match_date | 25 -> 25 (3 yes -> 2 strict; CS005 held back) |
| LR004 | stg_analyst_claims | flag: part of `usable_current_form` (published_date >= 2022-01-01) | 35 rows before 2022 are history only |
| LR004 | player_repertoire_web.csv | not applicable: file not loaded | 0 |
| LR005 | stg_analyst_claims | flag `sql_check_ok` = testable_in_master in (yes, partial) | 237 of 258 |
| LR006 | stg_analyst_claims | flag `hint_is_sql` = verify_sql_hint starts with SELECT or WITH | 161 of 258 |
| LR007 | stg_analyst_claims | map: empty team_id kept as null (FK not broken; no other team) | 7 team rows with null team_id |
| LR008 | stg_analyst_claims | map: `source_host` from source_url, to count one source once (use-time) | cricviz 108, wisden 88, cricinspo 59, deeppoint 3 |

Not loaded: articles_index.csv, media_inventory.csv, player_repertoire_web.csv (thin, roles mostly), unlinked.csv.

## pitch_venue_intel (12 rules)

| rule_id | table | how applied | rows before -> after |
|---|---|---|---|
| (README) reader comments | stg_pitch_report_facts | filter: is_reader_comment rows dropped (never used in the profile) | 2,399 -> 2,164 |
| LR01 | stg_venue_pitch_profile | flag `usable_backtest` = basis <> reported; use-time: reported rows only for fixtures after published_date | 500 -> 500 (148 false) |
| LR02 | stg_pitch_report_facts | use-time: `pre_match_usable` kept for the same match; other rows only for later matches | 1,217 of 2,164 true |
| LR03 | stg_venue_pitch_profile | flag `value_num_usable` = false for capacity with several values or venue 126, 128, 138 (official rows stay true) | 14 capacity rows false |
| LR04 | icc_pitch_ratings.csv | not applicable: not loaded (ratings come from local_fixes/icc_pitch_ratings_all.csv, another module) | 0 |
| LR05 | stg_pitch_report_facts | use-time: weak signals, mention counts only (stage description) | 2,164 rows |
| LR06 | stg_venue_pitch_profile | flag `weak_signal` = pitch_character_* with basis reported | 51 rows |
| LR07 | stg_venue_pitch_profile | map: `attribute_group` = admin for ground_broken_year, ground_shape, renovation_year (and ground facts) | 15 rows of the 3 names; 319 admin rows |
| LR08 | stg_venue_pitch_profile | flag: (a) `weak_signal` for DBpedia grass_cover_note (16); (b) value_num_usable = false for floodlights_since (16); (c) short_side_note unit filter (0 rows fail) | 500 -> 500 |
| LR09 | wind_pitch_alignment.csv | not applicable: file not loaded | 0 |
| LR10 | stg_venue_pitch_profile | map: `venue_key` = 237 for venue 286 (same ground); venue_id stays the master id | 3 rows |
| LR11 | stg_pitch_report_facts, stg_venue_pitch_profile | filter (columns): quote column dropped | 0 quote columns |
| LR12 | venue_claims_to_test.csv | not applicable: file not loaded | 0 |

Not loaded: icc_pitch_ratings.csv and icc_pitch_rating_aggregates.csv (superseded, LR04), wind_pitch_alignment.csv,
venue_claims_to_test.csv, pitch_research_findings.csv, venue_priority.csv and the other audit files.

## Count

- 31 rules in total.
- Applied at load (filter, flag or map): 21. local_text_extract 6 (LR03, LR04, LR06, LR07, LR09, LR10);
  analyst_writing 8 (LR001 to LR008; LR002 is also use-time); pitch_venue_intel 7 (LR01, LR03, LR06, LR07, LR08,
  LR10, LR11).
- Use-time only (column kept, rule in the stage description): 6. local_text_extract LR01, LR05, LR08, LR11;
  pitch_venue_intel LR02, LR05.
- Not applicable (file not loaded): 4. local_text_extract LR02; pitch_venue_intel LR04, LR09, LR12.
  (Parts of LTE LR07 and AW LR004 are also for files that are not loaded.)
