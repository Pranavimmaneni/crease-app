# Load rules applied: knowledge (s2)

Module: `phase3/pipeline/s2/knowledge.py`. Counts are rows before -> after. No row is dropped by a rule unless it says so.

## playing_conditions_tactical (8 rules)

- LR01, ref_rules_matrix: flag `confirmed` (carried = no, back_cast = no, basis not not_found or format_definition). 3,724 -> 3,724; 144 true.
- LR02, ref_rules_matrix and ref_rule_change_points: map. Empty value_unit -> NULL; flag `value_num_comparable` (value_num and value_unit both present). Matrix 167 true of 3,724; change points 38 of 228. Use-time: do not compare value_num across units.
- LR03, rule_effects_to_test.csv: not applicable (file not loaded; it is a work file, not an app table).
- LR04, ref_rules_matrix and ref_rule_change_points: map. source_url that is not a URL -> NULL; text kept in `source_note` (local file paths become generic labels). Matrix: 804 URLs kept of 3,724.
- LR05: not applicable (the four work/audit files are not loaded).
- LR06, ref_rules_matrix, ref_rule_change_points: map and flag. published_date as DATE (month/year = first day of period), `published_date_precision`, flag `published_date_usable` (day, month, year). Use-time: leakage check only when usable. Matrix 3,724 -> 3,724; change points 228 -> 228 (189 usable). docs_index.csv and coaching_docs_index.csv not loaded.
- LR07, ref_rule_change_points (and ref_rules_matrix): flag `is_secondary_source` (source_url not http, not "none ("). Change points 33 of 228; matrix 167 of 3,724.
- LR08, coaching_docs_index.csv: not applicable (file not loaded).

## coaching_tactics_kb (5 rules)

- LR01 (tactics_principles rows CTK113-CTK115): map. `data_period_start` and `data_period_end` loaded as DATE (3 rows have an end date, 2024-09-25). Use-time: use a row only for a match after data_period_end. The other files named in the rule (rkb051_master_check, template_vs_inferred, template_vs_inferred_sectors, delivery_shot_glossary) are not loaded.
- LR02, ref_field_templates (68) and ref_field_template_positions (612): map and use-time. Columns `ring_rule_key`, `ring_valid_from_date` (earliest start of a real rule in rule_change_points), `ring_valid_from_season_key`, `ring_valid_competitions`, `ring_variant_valid_from_known`. over_rate_penalty -> 2020-03-04 (leagues BBL, CPL, IPL, SA20, SSM, T20I, VB); bbl_power_surge -> 2020-12-10 (BBL, LPL); hundred_powerplay -> start date unknown (season 2021). Use-time: use the variant only for a match on or after the date; join ref_rule_change_points for the exact league date. ref_tactics_principles: flag `is_rule_principle` (source_type laws, 18 rows); use-time check against ref_rule_change_points.
- LR03, ref_tactics_principles: map and flag. CTK061 published_date NULL, `published_date_known` = false (87 known of 124 rows in total are dated; 37 are undated), precision unknown. Use-time: exclude undated rows in a backtest.
- LR04: map in ref_field_templates and ref_field_template_positions: `bowler_kind_group` (rf_pace, lf_pace -> pace; others -> spin). The phase and inferred_kind tables are not loaded.
- LR05, ref_field_templates: flag `over_limit_strict` (n_behind_square_strict_275 > 2). 68 -> 68; 2 true (T003, T065).

## research_kb (9 rules), ref_research_principles 115 -> 115

- LR01: map. `evidence_strength` = capped value (strong 10 -> 3). Original kept in `evidence_strength_original`.
- LR02: null. `crease_test_result` NULL for the 4 TH1 proxy rows (RKB026, RKB027, RKB080, RKB101). Total NULL 72 (68 empty in source + 4).
- LR03: flag. `crease_test_result_usable` = false on all rows (no verdict or fit column exists). Rows with load_as_knowledge = false kept (47 false, 68 true).
- LR04: flag `use_as_tactical_knowledge` (row_kind tactical, read_basis full_text_or_tables, needs_review false): 49 true.
- LR05: not applicable (papers_screened.csv not loaded; no download is done).
- LR06: flag `is_other_format` (22 true) and `use_for_t20_game_plan` (load_as_knowledge and LR04 and not other format): 26 true.
- LR07: flag `licence_is_licence` (licence_type cc, odc-by, public_domain): 61 true.
- LR08: not applicable (contradiction_candidates.csv not loaded).
- LR09: not applicable at load (check for new rows only).
- sources.csv do_not_use (2 MPRA PDFs, c296 and q06): 0 principles depend on them; the stage drops any such row (0 dropped).

## Other changes

- `crease_test_sql` (up to 874 characters) is not loaded. `crease_test_sql_hint` is kept.
- Quote columns, `source_file` paths and local file paths in text are removed or cut to file names.
- Privacy: ref_field_templates, ref_field_template_positions and ref_tactics_principles are private (Sportplan-derived rows). The other four tables are public.
