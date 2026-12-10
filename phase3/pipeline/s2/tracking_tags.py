"""s2 stages: open_tracking_data (Hawk-Eye / mirror per-ball fields, bowler pace) and commentary_tag_spec
(tag ontology v2, per-player tag counts, field-move events, six distances, pitch facts).

These tables are the v2 layer beside feat_ball_tags (rules-v1, built in reference.py; not changed here).
Load rules: phase2/out/scouts2/open_tracking_data/load_rules.csv (LR01-LR12) and
phase2/out/scouts2/commentary_tag_spec/load_rules.csv (LR01-LR08). What was done per rule:
phase3/pipeline/s2/LOAD_RULES_APPLIED_tracking_tags.md.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .. import config as C
from ..staging import stage
from .common import S2, as_bool, as_date, as_int, clean_public, master_ids, only_master, read_csv, read_parquet, with_src

OT = S2 / "open_tracking_data"
CT = S2 / "commentary_tag_spec"
TRACK = OT / "staged_fields_v2.parquet"
PACE = OT / "hawkeye_bowler_pace.csv"
OT_RULES = OT / "load_rules.csv"
CT_RULES = CT / "load_rules.csv"
M_DELIV = C.MASTER / "deliveries.parquet"
M_MATCH = C.MASTER / "matches.parquet"
M_PLAYERS = C.MASTER / "players.parquet"
M_TEAMS = C.MASTER / "teams.parquet"
M_VENUES = C.MASTER / "venues.parquet"

LIC_TRACK = ("no licence (community files: Aran203/cricanalytics, T20-BBB-Simulator t20_bbb mirror of Cricinfo, "
             "alittlefitness/HawkeyeStats from ICC pulselive JSON); decision F2/D5: project use only, never publish")
LIC_TEXT = ("counts and facts derived from ESPNcricinfo / cricreadR / amit commentary text (no text stored); "
            "ESPNcricinfo terms: project use only; master ids Cricsheet-based (ODC-By 1.0)")
LIC_OWN = "own definitions and patterns (no third-party text); unit counts are own derived numbers"

SPEED_FIELDS = ("release_speed_kph", "release_speed_mph", "ball_speed_mps")


def _ipl_season_periods() -> pd.DataFrame:
    """First and last IPL match date per master season_key (for the LR05 as-of rule)."""
    m = read_parquet(M_MATCH, columns=["competition_id", "season_key", "match_date"])
    m = m[m.competition_id == 2]
    d = pd.to_datetime(m.match_date.astype(str), errors="coerce")
    g = pd.DataFrame({"season_key": m.season_key.astype(str), "d": d}).groupby("season_key").d
    out = pd.DataFrame({"data_period_start": g.min(), "data_period_end": g.max()}).reset_index()
    for c in ("data_period_start", "data_period_end"):
        out[c] = out[c].dt.strftime("%Y-%m-%d").astype("string")
    out["season_key"] = out.season_key.astype("string")
    return out


def _read_pace() -> pd.DataFrame:
    return read_csv(PACE)


# ====================================================================== open_tracking_data
@stage("stg_tracking_ball", [TRACK, PACE, OT_RULES, M_DELIV, M_MATCH],
       "one row per ball and tracking field (long format; IPL 2012-21, 2023-24 Hawk-Eye; IPL 2023-25 Cricinfo mirror)",
       ["delivery_id", "field"],
       "Hawk-Eye and mirror tracking per ball, long format: use value_num for numbers and value_text for class "
       "fields (length_class_hawkeye, line_class_hawkeye, over_round, pitch_line, pitch_length, shot_type). Units "
       "are in the field name (_kph, _m, _deg, _mps); y is + toward the leg side of a right-hander. Load rules "
       "(open_tracking_data LR01-LR12): shot_control_src value_num = value_master_coding (1 controlled, 2 not "
       "controlled), null and usable=false for 2023-24 (LR01-LR02); weak_label=true for the 2025 rows coded 2 "
       "(LR03); value_num only, text values dropped for numeric fields (LR07); nulled outliers with usable=false "
       "and nulled_by_rule: stump_z_m < -0.05 (LR08), speed fields of a spin bowler (kind_final) above 125 kph "
       "(LR09), abs(bounce_y_m) > 1.83, release_z_m outside 1.2-2.8, abs(swing_deg) > 8, abs(deviation_deg) > 15 "
       "(LR10); season 'unjoined' dropped (LR11, 0 rows); join to master only on delivery_id, and a missing ball "
       "means no tracking, not 0 (LR12). No tracking for IPL 2022, 2025 (Hawk-Eye) or 2026; mirror 2025 is "
       "scraped_unverified (basis).",
       {"delivery_id": "deliveries(delivery_id)", "match_id": "matches(match_id)"}, private=True)
def stg_tracking_ball(ctx):
    s = read_parquet(TRACK)
    n0 = len(s)
    # LR11: drop unjoined season rows (the parquet has none; the rule is for join_reports.csv)
    s = s[~s.season_key.astype(str).str.startswith("unjoined")].copy()
    fld = s.field.astype(str)
    vnum = s.value_num.astype("float64").copy()
    rule = pd.Series(pd.NA, index=s.index, dtype="string")

    # LR01 / LR02: shot_control_src uses value_master_coding only (null for 2023-24 and no-value zeros)
    sc = fld.eq("shot_control_src")
    vnum[sc] = s.value_master_coding[sc].astype("float64")
    old = s.season_key.astype(str).isin(["2023", "2024"])
    rule[sc & vnum.isna() & old] = "LR02"
    rule[sc & vnum.isna() & ~old] = "LR01"          # 2025 source 0 with no staged shot_type: no value
    weak = sc & s.use_note.astype(str).str.startswith("coded 2")      # LR03

    # LR08: stump_z_m below ground
    m = fld.eq("stump_z_m") & (vnum < -0.05)
    vnum[m] = np.nan
    rule[m] = "LR08"
    # LR10: other outliers
    for f, bad in (("bounce_y_m", lambda v: v.abs() > 1.83),
                   ("release_z_m", lambda v: (v < 1.2) | (v > 2.8)),
                   ("swing_deg", lambda v: v.abs() > 8),
                   ("deviation_deg", lambda v: v.abs() > 15)):
        m = fld.eq(f) & bad(vnum)
        vnum[m] = np.nan
        rule[m] = "LR10"
    # LR09: spin bowler (kind_final) speed above 125 kph -> null all speed fields of that ball
    d = read_parquet(M_DELIV, columns=["delivery_id", "bowler_id"])
    p = _read_pace()[["bowler_id", "season_key", "dataset", "kind_final"]]
    kph = s.loc[fld.eq("release_speed_kph"), ["delivery_id", "season_key", "dataset"]].assign(
        kph=vnum[fld.eq("release_speed_kph")])
    kph = kph.merge(d, on="delivery_id", how="left").merge(p, on=["bowler_id", "season_key", "dataset"], how="left")
    bad_balls = set(kph.loc[(kph.kind_final == "spin") & (kph.kph > 125), "delivery_id"])
    m = fld.isin(SPEED_FIELDS) & s.delivery_id.isin(bad_balls)
    vnum[m] = np.nan
    rule[m] = "LR09"

    is_text = s.value_num.isna() & ~sc                  # class fields: text value, no number
    vtext = s.value.astype("string").where(is_text, pd.NA)
    out = pd.DataFrame({
        "delivery_id": only_master(s.delivery_id, set(d.delivery_id.astype("int64"))),
        "match_id": only_master(s.match_id, master_ids("matches", "match_id")),
        "season_key": s.season_key.astype("string"),
        "dataset": s.dataset.astype("string"),
        "basis": s.basis.astype("string"),
        "field": s.field.astype("string"),
        "value_num": vnum.astype("float64"),
        "value_text": vtext,
        "value_master_coding": vnum.where(sc).astype("float64"),
        "usable": (vnum.notna() | vtext.notna()).astype("boolean"),
        "weak_label": weak.astype("boolean"),
        "nulled_by_rule": rule,
    })
    out = out[out.delivery_id.notna()]
    assert len(out) == n0, "every staged ball must be a master delivery"
    return with_src(clean_public(out), "scouts2/open_tracking_data/staged_fields_v2.parquet", LIC_TRACK)


@stage("stg_hawkeye_bowler_pace", [PACE, OT_RULES, M_MATCH, M_PLAYERS],
       "one row per bowler and IPL season with Hawk-Eye tracking", ["bowler_id", "season_key"],
       "Hawk-Eye pace, slower-ball, over/round, length and line class shares per bowler and IPL season "
       "(2012-21 HawkeyeStats, 2023-24 Aran203). Load rules (open_tracking_data): use kind (= kind_final; spin for "
       "the 10 speed_conflict rows) for pace bands; slower_ball_share is null when kind is not pace (LR06); "
       "use_in_pace_bands = not small_sample (n_balls < 60, 503 rows): exclude those rows from pace bands, "
       "slower-ball and class shares (LR04, flag); use-time LR05: a row is a full-season aggregate, so for a "
       "pre-match feature use only rows with data_period_end before the match date (earlier seasons); class "
       "agreement numbers are in-sample.",
       {"bowler_id": "players(player_id)"}, private=True)
def stg_hawkeye_bowler_pace(ctx):
    h = _read_pace()
    h["bowler_id"] = only_master(h.bowler_id, master_ids("players", "player_id"))
    h = h[h.bowler_id.notna()].copy()
    h["season_key"] = h.season_key.astype(str)
    h = h.drop(columns=["source_url", "licence", "retrieved_at", "competition"])
    h.insert(h.columns.get_loc("kind_final"), "kind", h.kind_final)
    h["use_in_pace_bands"] = ~h.small_sample.astype(bool)
    for c in ("file_style_conflict", "speed_conflict", "small_sample", "use_in_pace_bands"):
        h[c] = h[c].astype("boolean")
    for c in ("cricinfo_id", "n_line_balls", "n_balls"):
        h[c] = as_int(h[c])
    h = h.merge(_ipl_season_periods(), on="season_key", how="left")
    h["season_key"] = h.season_key.astype("string")
    return with_src(clean_public(h), "scouts2/open_tracking_data/hawkeye_bowler_pace.csv", LIC_TRACK)


# ====================================================================== commentary_tag_spec
ONT = CT / "tag_ontology_v2.csv"
BOWL = CT / "per_bowler_variation_counts.csv"
BAT = CT / "per_batter_shot_text_counts.csv"
FMOVE = CT / "field_move_events.csv"
SIX = CT / "six_distance_events.csv"
PITCH = CT / "pitch_report_facts.csv"

# gold scores of v2.1 and v2.3 are tuned on the gold labels (score_status tuned_optimistic; LR06)
_TUNED = {"gold_precision_v21": "tuned_gold_precision_v21", "gold_recall_v21": "tuned_gold_recall_v21",
          "gold_precision_current": "tuned_gold_precision_v23", "gold_recall_current": "tuned_gold_recall_v23"}


@stage("ref_tag_ontology_v2", [ONT, CT_RULES], "one row per commentary tag or roll-up (rules-v2.3)", ["tag"],
       "Commentary tag ontology v2 (53 tags + 11 roll-ups): parent, kind, own-words definition, countable, unit "
       "counts by source and field, and scores. Load rule LR06: the main numbers are stated_precision, "
       "stated_recall, stated_support (held out: rules-v2.3 on 131 holdout texts, or rules-v2.2 on the pass-2 set); "
       "score_status = held_out or no_held_out. Gold scores of v2.1/v2.3 are tuned on the gold labels and are "
       "renamed tuned_gold_* (never state them as measured); the pass2_scores text (mixes tuned v2.3 numbers) and "
       "the regex columns (over 600 characters; they live in the rules script) are dropped. One labeller, small "
       "support: show stated_support with each number.",
       {}, private=False, layer="ref")
def ref_tag_ontology_v2(ctx):
    o = read_csv(ONT)
    o = o.drop(columns=["positive_patterns", "negative_patterns_and_traps", "pass2_scores", "source", "licence"])
    o = o.rename(columns=_TUNED)
    held = o.stated_basis.astype(str).str.startswith("held out")
    o.insert(o.columns.get_loc("stated_precision"), "score_status",
             pd.Series(np.where(held, "held_out", "no_held_out"), index=o.index))
    for c in [c for c in o.columns if c.startswith(("example_count_", "units_")) or c.endswith("_support")
              or c == "stated_n_predicted"]:
        o[c] = as_int(o[c])
    return with_src(clean_public(o), "scouts2/commentary_tag_spec/tag_ontology_v2.csv", LIC_OWN)


def _style_source(s: pd.Series) -> pd.Series:
    t = s.astype(str)
    return pd.Series(np.select([t.str.startswith("master/"), t.str.contains("player_styles.csv"),
                                t.str.startswith("DBpedia"), t.str.startswith("unknown")],
                               ["master_bowling_styles", "player_styles", "dbpedia_infobox", "unknown"], "other"),
                     index=s.index).astype("string")


def _player_counts(path, id_col, extra_cols):
    d = read_csv(path)
    d[id_col] = only_master(d[id_col], master_ids("players", "player_id"))
    d = d[d[id_col].notna()].copy()
    for c in ("data_period_start", "data_period_end"):
        d[c] = as_date(d[c])
    keep = [id_col, "scorecard_name", "season_key", "data_period_start", "data_period_end", *extra_cols,
            "tag", "n_mentions", "n_balls_with_text", "rate", "small_sample", "sources", "competitions"]
    if "warning" in d.columns:
        keep.append("warning")
    out = d[keep].copy()
    out["season_key"] = out.season_key.astype(str)
    for c in ("n_mentions", "n_balls_with_text"):
        out[c] = as_int(out[c])
    out["small_sample"] = out.small_sample.astype("boolean")
    return out


@stage("stg_tag_bowler_variation", [BOWL, CT_RULES, M_PLAYERS],
       "one row per bowler, season_key and variation tag", ["bowler_id", "season_key", "tag"],
       "Mention rates of commentary variation tags (rules-v2.3) per bowler and season: n_mentions of counted balls "
       "whose ball text has the tag, over n_balls_with_text (a mention rate, not a bowled rate). small_sample = "
       "under 120 counted balls. Use-time rule LR01: for a plan or test on a target match use only rows with "
       "data_period_end before the target match_date. pace_or_spin_source is a short code (master_bowling_styles, "
       "player_styles, dbpedia_infobox, unknown).",
       {"bowler_id": "players(player_id)"}, private=True)
def stg_tag_bowler_variation(ctx):
    d = read_csv(BOWL)
    out = _player_counts(BOWL, "bowler_id", ["bowling_style", "pace_or_spin"])
    out.insert(out.columns.get_loc("pace_or_spin") + 1, "pace_or_spin_source",
               _style_source(d.loc[out.index, "pace_or_spin_source"]))
    return with_src(clean_public(out), "scouts2/commentary_tag_spec/per_bowler_variation_counts.csv", LIC_TEXT)


@stage("stg_tag_batter_shot", [BAT, CT_RULES, M_PLAYERS],
       "one row per batter, season_key and footwork/shot tag", ["batter_id", "season_key", "tag"],
       "Mention rates of footwork and shot tags (rules-v2.3, with six_distance) per batter and season, with the "
       "master shot_type balls on the same balls (master_shot_codes, master_shot_balls, master_shot_known). "
       "Mention rate, not a played rate. Use-time rule LR01: use only rows with data_period_end before the "
       "target match_date.",
       {"batter_id": "players(player_id)"}, private=True)
def stg_tag_batter_shot(ctx):
    out = _player_counts(BAT, "batter_id", ["batting_hand"])
    d = read_csv(BAT).loc[out.index]
    out.insert(out.columns.get_loc("small_sample") + 1, "master_shot_codes", d.master_shot_codes)
    out.insert(out.columns.get_loc("master_shot_codes") + 1, "master_shot_balls", as_int(d.master_shot_balls))
    out.insert(out.columns.get_loc("master_shot_balls") + 1, "master_shot_known", as_int(d.master_shot_known))
    return with_src(clean_public(out), "scouts2/commentary_tag_spec/per_batter_shot_text_counts.csv", LIC_TEXT)


def _ball_cols(d: pd.DataFrame) -> pd.DataFrame:
    """LR03: over is 1-based and ball is master ball_seq; rename so nobody joins them as over_no / ball_in_over."""
    return d.rename(columns={"over": "over_1based", "ball": "ball_seq", "source": "text_source",
                             "innings": "innings_no"})


@stage("stg_field_move_events", [FMOVE, CT_RULES, M_DELIV, M_MATCH, M_PLAYERS, M_TEAMS],
       "one row per field-setting event read from commentary (move, add, remove or state)", ["event_id"],
       "Field-setting events from commentary (rules-v2.3): position, direction, event_kind, depth change, zone, "
       "nominal angle. Held-out score (rules-v2.2, pass-2 set): change events P 1.00 / R 0.56. Load rules: join "
       "to master on delivery_id or applies_to_delivery_id, never on (match, over, ball); over_1based = master "
       "over_no + 1 and ball_seq = master ball_seq (LR03); angle_deg_use = angle_deg_nominal_batter, else "
       "angle_deg_nominal_rhb with angle_hand_unknown = true (LR04); count only is_change = true as field changes, "
       "state rows tell where a fielder is (LR05, flag); use-time LR02: in a held-out test use only events with "
       "match_date before the target match (or the same match and an earlier ball, live). gap gives why an id is "
       "empty.",
       {"match_id": "matches(match_id)", "delivery_id": "deliveries(delivery_id)",
        "applies_to_delivery_id": "deliveries(delivery_id)", "fielding_team_id": "teams(team_id)",
        "bowler_id": "players(player_id)", "batter_id": "players(player_id)",
        "applies_to_batter_id": "players(player_id)"}, private=True)
def stg_field_move_events(ctx):
    f = _ball_cols(read_csv(FMOVE))
    dl = set(read_parquet(M_DELIV, columns=["delivery_id"]).delivery_id.astype("int64"))
    pl = master_ids("players", "player_id")
    f["match_id"] = only_master(f.match_id, master_ids("matches", "match_id"))
    for c in ("delivery_id", "applies_to_delivery_id"):
        f[c] = only_master(f[c], dl)
    for c in ("bowler_id", "batter_id", "applies_to_batter_id"):
        f[c] = only_master(f[c], pl)
    f["fielding_team_id"] = only_master(f.fielding_team_id, master_ids("teams", "team_id"))
    for c in ("cricinfo_match_id", "innings_no", "over_1based", "ball_seq", "depth_change"):
        f[c] = as_int(f[c])
    f = f.rename(columns={"count": "fielder_count"})
    f["fielder_count"] = as_int(f.fielder_count)
    f["match_date"] = as_date(f.match_date)
    f["angle_deg_nominal_rhb"] = pd.to_numeric(f.angle_deg_nominal_rhb, errors="coerce").astype("float64")
    f["angle_deg_nominal_batter"] = pd.to_numeric(f.angle_deg_nominal_batter, errors="coerce").astype("float64")
    f["angle_hand_unknown"] = f.angle_deg_nominal_batter.isna().astype("boolean")
    f["angle_deg_use"] = f.angle_deg_nominal_batter.fillna(f.angle_deg_nominal_rhb).astype("float64")
    for c in ("is_change", "in_quote"):
        f[c] = as_bool(f[c])
    f = f.drop(columns=["source_file", "licence", "method"])
    f.insert(0, "event_id", np.arange(1, len(f) + 1, dtype="int64"))
    return with_src(clean_public(f), "scouts2/commentary_tag_spec/field_move_events.csv", LIC_TEXT)


@stage("stg_six_distance_events", [SIX, CT_RULES, M_DELIV, M_MATCH, M_PLAYERS, M_VENUES],
       "one row per master six with a stated distance in the ball text", ["delivery_id"],
       "Six distances (metres) stated in the commentary ball text, master sixes only (54-121 m). Held-out score "
       "(rules-v2.2, pass-2 set): P 0.88 / R 0.83. Load rules: join on delivery_id; over_1based and ball_seq are "
       "not master over_no / ball_in_over (LR03). Use-time: match_date (use only before the target match).",
       {"delivery_id": "deliveries(delivery_id)", "match_id": "matches(match_id)",
        "batter_id": "players(player_id)", "bowler_id": "players(player_id)", "venue_id": "venues(venue_id)"},
       private=True)
def stg_six_distance_events(ctx):
    x = _ball_cols(read_csv(SIX))
    dl = set(read_parquet(M_DELIV, columns=["delivery_id"]).delivery_id.astype("int64"))
    x["delivery_id"] = only_master(x.delivery_id, dl)
    x = x[x.delivery_id.notna()].copy()
    x["match_id"] = only_master(x.match_id, master_ids("matches", "match_id"))
    pl = master_ids("players", "player_id")
    x["batter_id"] = only_master(x.batter_id, pl)
    x["bowler_id"] = only_master(x.bowler_id, pl)
    x["venue_id"] = only_master(x.venue_id, master_ids("venues", "venue_id"))
    for c in ("cricinfo_match_id", "innings_no", "over_1based", "ball_seq", "n_metre_values", "metres_all"):
        x[c] = as_int(x[c])
    x["metres"] = x.metres.astype("float64")
    x["match_date"] = as_date(x.match_date)
    x["master_is_six"] = as_bool(x.master_is_six)
    x["gap"] = x.gap.astype("string")
    x = x.drop(columns=["name", "city", "source_file", "licence", "method"])
    return with_src(clean_public(x), "scouts2/commentary_tag_spec/six_distance_events.csv", LIC_TEXT)


@stage("stg_commentary_pitch_facts", [PITCH, CT_RULES, M_MATCH, M_VENUES],
       "one row per pitch or ground fact statement in commentary (rules-v2.3)", ["fact_id"],
       "Pitch and ground facts from commentary (commentary_tag_spec, rules-v2.3): boundary metres and side word, "
       "dew level, grass, surface (negated, question), used or fresh; in_quote and quote_kind flags; words = single "
       "tag words. Not the same as stg_pitch_report_facts (pitch_venue_intel: other rules and fact types). A fact "
       "can describe a previous game on the ground: check field and innings_no / over_1based (pre_text of the first "
       "ball = pre-match). Load rule LR03: no delivery_id in this file; join on match_id (or cricinfo_match_id), "
       "never on (match, over, ball). Use-time: use a fact for a later match only when match_date is before it. "
       "Text offsets (span_start) are dropped.",
       {"match_id": "matches(match_id)", "venue_id": "venues(venue_id)"}, private=True)
def stg_commentary_pitch_facts(ctx):
    q = _ball_cols(read_csv(PITCH))
    q["match_id"] = only_master(q.match_id, master_ids("matches", "match_id"))
    q["venue_id"] = only_master(q.venue_id, master_ids("venues", "venue_id"))
    for c in ("cricinfo_match_id", "innings_no", "over_1based", "ball_seq", "n_mentions"):
        q[c] = as_int(q[c])
    q["metres"] = pd.to_numeric(q.metres, errors="coerce").astype("float64")
    q["match_date"] = as_date(q.match_date)
    for c in ("negated", "question", "in_quote"):
        q[c] = as_bool(q[c])
    q = q.drop(columns=["span_start", "name", "city", "source_file", "licence", "method", "note"])
    q.insert(0, "fact_id", np.arange(1, len(q) + 1, dtype="int64"))
    return with_src(clean_public(q), "scouts2/commentary_tag_spec/pitch_report_facts.csv", LIC_TEXT)
