# Load rules applied: context_leagues

Module: `phase3/pipeline/s2/context_leagues.py`. Source folder: `phase2/out/scouts2/cricsheet_context/` (with `field/`).
Rules: `load_rules.csv` (R01-R10). Checked on 25 Nov 2026 with the stage functions (full mode).

| rule_id | table | how applied | rows before -> after |
|---|---|---|---|
| R01 | stg_ctx_matches, stg_ctx_deliveries, stg_ctx_venues | map. `venue_id` = master venue, from `stg_context_venues.csv` where `new_venue = false` (53 linked texts: 35 exact alias, 8 name+city, 10 renamed grounds confirmed by the main session on 24 Nov), then `VENUE_ID_REMAP` (112 -> 113), then `only_master`. `ctx_venue_id` keeps the raw id. The scout files already had the master ids, so the map changed 0 values (idempotent). | matches 2,289 -> 2,289 (1,980 with a master venue_id, 309 new grounds); deliveries 517,515 -> 517,515 (448,777 with a master venue_id); venues 83 -> 83 (53 with venue_id) |
| R02 | (espn_queue*.csv) | not applicable. The ESPN queue files are work files and are not loaded. | - |
| R03 | stg_ctx_players | map. `batting_hand` = coalesce(master, DBpedia, infobox fill); style = master `style_id` (pace_or_spin and text from master `bowling_styles`), then DBpedia `pace_or_spin`, then infobox fill. `hand_basis` and `style_basis` name the source. No fill overwrites a master value. Master values are read fresh from `master/parquet/players.parquet`. | 2,751 -> 2,751. Hand: master 1,225, DBpedia 332, infobox 4, unknown 1,190. Style: master 595, DBpedia 290, infobox 464, unknown 1,402 |
| R04 | stg_ctx_league_strength | flag. `use_in_pipeline` = file flag AND league not MCT/NPL AND CI present. Rows are kept; the app/agents use only `use_in_pipeline = true` (`is_context = true` for context leagues). | 620 -> 620 rows; 515 true (same as the file), 105 false; 0 MCT/NPL rows true; 259 true context rows |
| R05 | stg_ctx_league_strength | use-time. `data_period_start`, `data_period_end`, `reference_period_end` kept (as dates). Rule in the stage description: for a match on date D use a row only if `data_period_end < D`; no backtest inside the data period. | 620 -> 620 |
| R06 | stg_ctx_inferred_field_settings, stg_ctx_catch_positions | use-time. `data_period_start` and `data_period_end` kept. Rule in the stage descriptions: use a row only if `data_period_end <` the match date; pooled levels (empty season_key) are priors for later dates only. The other field files in R06 are proof/work files and are not loaded. | 111,644 -> 111,644; 69,162 -> 69,162 |
| R07 | all 12 tables | map. Every table has `source` (scouts2/cricsheet_context/<file>), `licence` and `retrieved_at` (2026-11-23). | no row change |
| R08 | stg_ctx_venues | map. `new_venue` of `stg_context_venues.csv` is the truth; `unlinked.csv` is not loaded. Check in the stage: every linked text has a master venue_id, no new text has one. | 83 -> 83 (53 linked, 30 new) |
| R09 | stg_ctx_inferred_field_settings, stg_ctx_catch_positions | flag (table level) + null. Both tables are `private=True` (project use only) and the licence column says so on every row. For the 504 IPL 2025 mirror catches (`is_staged_ipl2025`) the stage sets wagon_x, wagon_y, wagon_zone, angle_deg, angle_batter_frame, radius_px, radius_rel and radius_striker_px to null (they were already blank in the file). | 69,162 -> 69,162; 504 staged rows, 0 filled coordinate values |
| R10 | stg_ctx_matches | cast. `t20i_type` cast to text (all null). | 2,289 -> 2,289 |

Count: applied at load 7 (R01, R03, R04, R07, R08, R09, R10), use-time 2 (R05, R06), not applicable 1 (R02).

Other notes:
- Season keys: no context league is in master. Their season_key is the Cricsheet season with '/' -> '-' (master rule for
  club competitions). The stages check the format `YYYY` or `YYYY-YY`. The master-league rows of the league-strength file
  (BBL, CPL, VB, SMAT, MLC, SA20) and the field files use master season_keys (all checked against master).
- Surrogate ids (10,000,000+) are in `ctx_*` columns with no foreign key. Mixed columns are split: `ctx_<col>` = raw,
  `<col>` = master id only with a foreign key (venue_id, player_of_match_id, batter_id, bowler_id, non_striker_id,
  player_out_id, fielder_id, fielder2_id, player_id).
- Not loaded (work or proof files): cricsheet_inventory, parse_checks, parse_check_mismatches, player_sample_gain,
  player_style_coverage, league_strength_v0_* comparisons, icc_rankings_current (headers only), unlinked, espn_queue*,
  field/origin_estimate, shot_direction_proof, position_angle_bins, wagon_zone_position_map, wagon_sectors_15deg,
  depth_thresholds, inferred_field_level_summary, catch_tag_vs_angle_agreement, validation_deep_share_vs_catches,
  private/ and field/private_no_licence/.
