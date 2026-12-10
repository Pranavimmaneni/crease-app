# Load rules applied: tracking_tags

Module: `phase3/pipeline/s2/tracking_tags.py`. Folders: `phase2/out/scouts2/open_tracking_data/` (12 rules) and
`phase2/out/scouts2/commentary_tag_spec/` (8 rules). Checked on 25 Nov 2026 with the stage functions (full mode).

## open_tracking_data (load_rules.csv, LR01-LR12)

| rule_id | table | how applied | rows before -> after |
|---|---|---|---|
| LR01 | stg_tracking_ball | map: for `shot_control_src`, `value_num` = `value_master_coding` (1 controlled, 2 not controlled); the raw source coding is not loaded. `value_master_coding` column is set only on these rows. 38 IPL 2025 no-value zeros are null, `usable` = false, `nulled_by_rule` = LR01 | 15,243 shot_control rows -> 15,243 (14,124 usable: 10,300 coded 1, 3,824 coded 2) |
| LR02 | stg_tracking_ball | flag + null: IPL 2023-24 `shot_control_src` is null, `usable` = false, `nulled_by_rule` = LR02 | 1,081 rows -> 1,081 rows kept, 0 usable |
| LR03 | stg_tracking_ball | flag: `weak_label` = true on the IPL 2025 rows coded 2 | 3,824 rows flagged |
| LR04 | stg_hawkeye_bowler_pace | flag: `use_in_pace_bands` = not `small_sample` (rows kept, because the row is still useful as a record) | 1,353 -> 1,353 rows; 850 true, 503 false |
| LR05 | stg_hawkeye_bowler_pace | use-time: `data_period_start` / `data_period_end` (first and last master IPL match date of the season_key) added; use only rows with `data_period_end` before the match date. In the stage description | 1,353 rows, 0 without a period |
| LR06 | stg_hawkeye_bowler_pace | map: new column `kind` = `kind_final` (spin for the 10 `speed_conflict` rows); `slower_ball_share` stays null when kind is not pace | 1,353 rows: 811 pace, 542 spin |
| LR07 | stg_tracking_ball | map: numbers only in `value_num`; the text `value` is dropped for numeric fields and kept as `value_text` only for the 6 class fields (length_class_hawkeye, line_class_hawkeye, over_round, pitch_line, pitch_length, shot_type) | 1,969,676 -> 1,969,676 rows; 432,509 rows with value_text |
| LR08 | stg_tracking_ball | null: `stump_z_m` < -0.05 -> null, `usable` = false, `nulled_by_rule` = LR08 | 47 rows nulled |
| LR09 | stg_tracking_ball | null: balls where `release_speed_kph` > 125 and the bowler (master deliveries.bowler_id) has `kind_final` = spin in hawkeye_bowler_pace.csv (same season_key and dataset). All speed fields of the ball (release_speed_kph, release_speed_mph, ball_speed_mps) are nulled | 78 balls, 156 rows nulled |
| LR10 | stg_tracking_ball | null: abs(bounce_y_m) > 1.83 (8), release_z_m outside 1.2-2.8 (6), abs(swing_deg) > 8 (11), abs(deviation_deg) > 15 (10) | 35 rows nulled |
| LR11 | stg_tracking_ball | filter: season_key starting with 'unjoined' dropped. The rule is written for join_reports.csv, which is a work file and is not loaded; the parquet has no such row | 1,969,676 -> 1,969,676 (0 dropped) |
| LR12 | stg_tracking_ball | FK `delivery_id` -> deliveries(delivery_id) (all values in master, only_master guard); a missing ball = no tracking, not 0 (stage description) | 1,969,676 rows, 0 orphans |

Total `usable` = false in stg_tracking_ball: 1,357 rows (1,081 LR02 + 38 LR01 + 47 LR08 + 156 LR09 + 35 LR10).

## commentary_tag_spec (load_rules.csv, LR01-LR08)

| rule_id | table | how applied | rows before -> after |
|---|---|---|---|
| LR01 | stg_tag_bowler_variation, stg_tag_batter_shot | use-time: `data_period_start` / `data_period_end` kept (cast to date); use only rows with `data_period_end` before the target match_date. In the stage descriptions | 49,697 -> 49,697; 24,554 -> 24,554 |
| LR02 | stg_field_move_events | use-time: `match_date` kept; use only events before the target match (or the same match and an earlier ball, live) | 2,567 -> 2,567 (2,561 with match_date) |
| LR03 | stg_field_move_events, stg_six_distance_events, stg_commentary_pitch_facts | map: `over` renamed `over_1based`, `ball` renamed `ball_seq`, so they are not joined as over_no / ball_in_over; FKs on `delivery_id` (field moves, six). pitch_report_facts.csv has no delivery_id column: join on match_id / cricinfo_match_id | 2,567 -> 2,567; 684 -> 684; 1,872 -> 1,872 |
| LR04 | stg_field_move_events | map + flag: `angle_deg_use` = `angle_deg_nominal_batter`, else `angle_deg_nominal_rhb`; `angle_hand_unknown` = true for the fallback | 2,567 rows; 30 flagged |
| LR05 | stg_field_move_events | flag: `is_change` (boolean) kept; count only is_change = true as field changes (stage description) | 2,567 rows; 741 changes, 1,826 states |
| LR06 | ref_tag_ontology_v2 | map: `score_status` (held_out / no_held_out) added; stated_* columns are the main numbers; tuned gold columns renamed `tuned_gold_*_v21` / `tuned_gold_*_v23`; `pass2_scores` (mixes tuned v2.3 numbers) dropped. eval_v1_vs_v2.csv and pass2_eval.csv are work files and are not loaded | 64 -> 64 rows; 62 held_out, 2 no_held_out |
| LR07 | - | not applicable: the private corpus and tags_v2_long.parquet are not loaded (recounts only) | - |
| LR08 | - | not applicable: hawkeye_tag_validation.csv is a check file and is not loaded | - |

## Other decisions
- commentary_tag_spec/pitch_report_facts.csv is NOT the same data as pitch_venue_intel/pitch_report_facts.csv (other
  rules, other fact types, 1,872 vs 2,399 rows, cr and amit sources included). It is loaded as stg_commentary_pitch_facts.
- Dropped columns: text offsets (`span_start`), private or source file paths (`source_file`, `snapshot`), method and
  note boilerplate, venue name/city (venue_id FK covers them), regex columns of the ontology (over 600 characters).
- The scout `source` column (espn / cr / amit) is renamed `text_source`, because with_src writes `source`.
- feat_ball_tags (rules-v1, reference.py) is not changed.
