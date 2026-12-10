"""s2 knowledge stages: playing conditions matrix, coaching tactics KB, research KB (scouts2).

Folders: phase2/out/scouts2/playing_conditions_tactical, coaching_tactics_kb, research_kb.
Load rules are applied in each stage (see the stage descriptions and LOAD_RULES_APPLIED_knowledge.md).
All tables are layer "ref". No foreign keys (these tables hold rules and tactics, not match facts).
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from ..staging import stage
from .common import S2, as_bool, as_date, as_int, clean_public, read_csv, read_parquet, with_src
from .. import config as C

PC = S2 / "playing_conditions_tactical"
CT = S2 / "coaching_tactics_kb"
RK = S2 / "research_kb"

MATRIX = PC / "tactical_rules_matrix.csv"
CHANGES = PC / "rule_change_points.csv"
GEOM = CT / "field_position_geometry.csv"
TEMPL = CT / "field_templates.csv"
TPOS = CT / "field_template_positions.csv"
TPRIN = CT / "tactics_principles.csv"
PRIN = RK / "principles.csv"
RSRC = RK / "sources.csv"
COMPS = C.MASTER / "competitions.parquet"

_PATH = re.compile(r"(?:phase2|master)/[^\s;,)]+")
_URL = re.compile(r"https?://[^\s;,)]+")
_LABELS = [
    ("competitions.parquet", "project master data (competitions)"),
    ("rule_change_timeline", "project rule-change timeline (scout file)"),
    ("substitutions.parquet", "Cricsheet-derived substitutions data"),
    ("stg_context_competitions", "Cricsheet-derived competition context data"),
    ("rules_2027", "project IPL 2027 auction rules note"),
]


def _read(path) -> pd.DataFrame:
    """Read a scout CSV as strings; empty string becomes missing."""
    d = read_csv(path, dtype=str, keep_default_na=False)
    return d.replace("", pd.NA)


def _basename_paths(s: pd.Series) -> pd.Series:
    """Replace project file paths inside text by the file name only (no folder paths in SQL)."""
    return s.astype("string").str.replace(_PATH, lambda m: m.group(0).rsplit("/", 1)[-1], regex=True)


def _src_label(v) -> object:
    if pd.isna(v):
        return pd.NA
    for key, lab in _LABELS:
        if key in v:
            return lab
    return v


def _precision(date_s: pd.Series, prec: pd.Series | None = None) -> pd.Series:
    """published_date_precision: day / month / year / unknown (LR06). Derived from the text length when absent."""
    if prec is not None:
        p = prec.astype("string")
        return p.fillna("unknown")
    n = date_s.astype("string").str.len()
    return n.map({10: "day", 7: "month", 4: "year"}).fillna("unknown").astype("string")


def _to_date(s: pd.Series) -> pd.Series:
    """ISO date string; a month or year value becomes the first day of the period (LR06)."""
    s = s.astype("string")
    s = s.where(~s.str.fullmatch(r"\d{4}"), s + "-01-01")
    s = s.where(~s.str.fullmatch(r"\d{4}-\d{2}"), s + "-01")
    return as_date(s)


def _url_or_null(v) -> object:
    if pd.isna(v):
        return pd.NA
    m = _URL.match(v) if v.startswith("http") else None
    return v if m else pd.NA


def _source_cols(df: pd.DataFrame) -> pd.DataFrame:
    """LR04 / LR07: source_url that is not a URL -> NULL; keep the reason in source_note; flag secondary sources."""
    raw = df["source_url"].astype("string")
    is_url = raw.str.startswith("http").fillna(False)
    none_txt = raw.str.startswith("none (").fillna(False)
    df["is_secondary_source"] = (~is_url & raw.notna() & ~none_txt).astype("boolean")
    note = raw.where(~is_url)
    df["source_note"] = note.map(_src_label).astype("string")
    df["source_url"] = raw.where(is_url)
    return df


def _comp_map() -> dict:
    c = read_parquet(COMPS, columns=["competition_id", "short_name"])
    return dict(zip(c.short_name, c.competition_id.astype("int64")))


# ============================================================ playing conditions
@stage("ref_rules_matrix", [MATRIX, PC / "load_rules.csv", COMPS],
       "one row per competition x season_key x rule_key", ["competition_code", "season_key", "rule_key"],
       "Playing-condition rules by league, season and rule (3,724 cells). Load rules applied: LR01 add boolean "
       "confirmed (carried = no, back_cast = no, basis not not_found or format_definition); other cells are NOT "
       "confirmed values (carried or back-cast cells hold a value from another season). LR02 value_unit NULL when "
       "empty; value_num_comparable = value_num and value_unit both present (never compare value_num across units). "
       "LR04 source_url that is not a URL -> NULL with the reason in source_note. LR06 published_date as DATE with "
       "published_date_precision; published_date_usable only when precision is day, month or year (month/year dates "
       "are the first day of the period; use-time rule: compare with match_date). LR07 is_secondary_source. "
       "competition_id is the master id for T20I, IPL, SMAT, BBL, CPL, VB, MLC, SA20; other leagues keep "
       "competition_code and have competition_id NULL.",
       fks={}, private=False, layer="ref")
def ref_rules_matrix(ctx):
    d = _read(MATRIX)
    cm = _comp_map()
    out = pd.DataFrame({
        "competition_code": d.competition.astype("string"),
        "competition_id": d.competition.map(cm).astype("Int64"),
        "season_key": d.season_key.astype("string"),
        "rule_key": d.rule_key.astype("string"),
        "value_text": d.value_text.astype("string"),
        "value_num": pd.to_numeric(d.value_num, errors="coerce").astype("float64"),
        "value_unit": d.value_unit.astype("string"),
        "basis": d.basis.astype("string"),
        "confidence": d.confidence.astype("string"),
        "carried": as_bool(d.carried),
        "back_cast": as_bool(d.back_cast),
        "evidence_season_key": d.evidence_season_key.astype("string"),
        "source_basis": d.source_basis.astype("string"),
        "effective_from_date": _to_date(d.effective_from_date),
        "published_date": _to_date(d.published_date),
        "published_date_precision": _precision(d.published_date, d.published_date_precision),
        "clause_ref": d.clause_ref.astype("string"),
        "source_url": d.source_url.astype("string"),
        "source_licence": d.licence.astype("string"),
        "note": _basename_paths(d.note),
    })
    out["confirmed"] = ((out.carried == False) & (out.back_cast == False)  # noqa: E712
                        & ~out.basis.isin(["not_found", "format_definition"])).astype("boolean")
    out["value_num_comparable"] = (out.value_num.notna() & out.value_unit.notna()).astype("boolean")
    out["published_date_usable"] = out.published_date_precision.isin(["day", "month", "year"]).astype("boolean")
    out = _source_cols(out)
    out = out[out.competition_code.notna()]
    out = out.drop_duplicates(["competition_code", "season_key", "rule_key"])
    return with_src(clean_public(out), "scouts2/playing_conditions_tactical/tactical_rules_matrix.csv",
                    "own-words facts from public playing conditions and rules pages; see source_licence per row")


@stage("ref_rule_change_points", [CHANGES, PC / "load_rules.csv", COMPS],
       "one row per rule change point (competition, rule_key, first season)", ["change_point_id"],
       "Rule change points by league (228). A value holds until the next change point of the same rule. Load rules "
       "applied: LR02 value_unit NULL when empty and value_num_comparable flag; LR04 source_url not a URL -> NULL "
       "with source_note; LR06 published_date as DATE plus precision, published_date_usable flag (use-time: only "
       "when precision is day, month or year; unknown = unknown, not old); LR07 is_secondary_source = true when "
       "source_url does not start with http. Valid range for use-time joins (coaching LR02): valid_from_date, "
       "valid_to_date (blank = open). competition_id as in ref_rules_matrix.",
       fks={}, private=False, layer="ref")
def ref_rule_change_points(ctx):
    d = _read(CHANGES)
    cm = _comp_map()
    out = pd.DataFrame({
        "change_point_id": ("RCP" + pd.Series(np.arange(1, len(d) + 1)).astype(str).str.zfill(3)).astype("string"),
        "competition_code": d.competition.astype("string"),
        "competition_id": d.competition.map(cm).astype("Int64"),
        "rule_key": d.rule_key.astype("string"),
        "value_text": d.value_text.astype("string"),
        "value_num": pd.to_numeric(d.value_num, errors="coerce").astype("float64"),
        "value_unit": d.value_unit.astype("string"),
        "valid_from_date": _to_date(d.valid_from_date),
        "valid_to_date": _to_date(d.valid_to_date),
        "first_season_key": d.first_season_key.astype("string"),
        "last_season_key": d.last_season_key.astype("string"),
        "clause_ref": d.clause_ref.astype("string"),
        "source_url": d.source_url.astype("string"),
        "basis": d.basis.astype("string"),
        "confidence": d.confidence.astype("string"),
        "published_date": _to_date(d.published_date),
        "published_date_precision": _precision(d.published_date, d.published_date_precision),
        "retrieved_at": _to_date(d.retrieved_at),
        "source_licence": d.licence.astype("string"),
        "note": _basename_paths(d.note),
    })
    out["value_num_comparable"] = (out.value_num.notna() & out.value_unit.notna()).astype("boolean")
    out["published_date_usable"] = out.published_date_precision.isin(["day", "month", "year"]).astype("boolean")
    out = _source_cols(out)
    return with_src(clean_public(out), "scouts2/playing_conditions_tactical/rule_change_points.csv",
                    "own-words facts from public playing conditions and rules pages; see source_licence per row")


# ============================================================ coaching tactics
# ring_variant -> (rule_key, competitions) in rule_change_points (coaching LR02)
_RING = {"over_rate_penalty": "over_rate_in_match_penalty",
         "bbl_power_surge": "power_surge",
         "hundred_powerplay": "hundred_powerplay_balls"}
_NO_RULE = re.compile(r"^(none|not found|not applicable|no )", re.I)


def _ring_validity() -> pd.DataFrame:
    """One row per ring_variant: the earliest start date of the rule in rule_change_points (real rules only)."""
    rc = _read(CHANGES)
    rc = rc[~rc.value_text.fillna("").str.match(_NO_RULE)]
    rows = []
    for variant, rk in _RING.items():
        x = rc[rc.rule_key == rk]
        vd = pd.to_datetime(x.valid_from_date, errors="coerce")
        rows.append({
            "ring_variant": variant, "ring_rule_key": rk,
            "ring_valid_from_date": vd.min().strftime("%Y-%m-%d") if vd.notna().any() else pd.NA,
            "ring_valid_from_season_key": x.first_season_key.dropna().min() if len(x) else pd.NA,
            "ring_valid_competitions": ";".join(sorted(x.competition.dropna().unique())) or pd.NA,
        })
    return pd.DataFrame(rows).astype("string")


def _add_ring(df: pd.DataFrame) -> pd.DataFrame:
    """Coaching LR02: a ring_variant other than standard is valid only from its rule start date (use-time)."""
    v = _ring_validity()
    df = df.merge(v, on="ring_variant", how="left")
    df["ring_variant_valid_from_known"] = (df.ring_valid_from_date.notna() | (df.ring_variant == "standard")
                                           ).astype("boolean")
    return df


_PACE = {"rf_pace", "lf_pace"}


@stage("ref_field_position_geometry", [GEOM, CT / "load_rules.csv"], "one row per fielding position", ["position"],
       "Angle, depth and distance of 44 fielding positions (Crease own composition; 6 rows with an NZC-sourced note "
       "in own words). Angles are in the batter frame for a right-hand batter (angle_deg_lhb for left-hand). "
       "No coaching load rule applies to this file (LR01 covers the measured files, which are not loaded).",
       fks={}, private=False, layer="ref")
def ref_field_position_geometry(ctx):
    d = _read(GEOM)
    out = pd.DataFrame({
        "position": d.position.astype("string"),
        "synonyms": d.synonyms.astype("string"),
        "side_for_rhb": d.side_for_rhb.astype("string"),
        "angle_deg": pd.to_numeric(d.angle_deg, errors="coerce").astype("float64"),
        "angle_deg_lhb": pd.to_numeric(d.angle_deg_lhb, errors="coerce").astype("float64"),
        "depth": d.depth.astype("string"),
        "inside_ring": as_bool(d.inside_ring),
        "approx_distance_m": pd.to_numeric(d.approx_distance_m, errors="coerce").astype("float64"),
        "behind_square_leg_side": as_bool(d.behind_square_leg_side),
        "lhb_mirror_position": d.lhb_mirror_position.astype("string"),
        "rag_tag_v1_field": d.rag_tag_v1_field.astype("string"),
        "is_template_fielder": as_bool(d.is_template_fielder),
        "source_url": d.source_url.astype("string"),
        "basis": d.basis.astype("string"),
        "source_licence": d.licence.astype("string"),
        "note": _basename_paths(d.note),
    })
    return with_src(clean_public(out), "scouts2/coaching_tactics_kb/field_position_geometry.csv",
                    "own work (CC0 intended); some rows summarise an NZC manual in own words")


@stage("ref_field_templates", [TEMPL, CHANGES, CT / "load_rules.csv"], "one row per field template", ["template_id"],
       "68 field templates (bowler kind, batter hand, phase, ring variant). Private: 18 rows adapt Sportplan pages, "
       "so the whole table is private. Load rules applied: coaching LR02 ring_variant other than standard gets "
       "ring_rule_key, ring_valid_from_date (earliest real rule start in rule_change_points), "
       "ring_valid_from_season_key, ring_valid_competitions and ring_variant_valid_from_known; use-time: use the "
       "variant only for a match on or after ring_valid_from_date (join ref_rule_change_points for the league); "
       "LR04 bowler_kind_group pace or spin; LR05 over_limit_strict = n_behind_square_strict_275 > 2 (sensitivity "
       "test only). published_date is a DATE with published_date_precision (empty = unknown).",
       fks={}, private=True, layer="ref")
def ref_field_templates(ctx):
    d = _read(TEMPL)
    out = pd.DataFrame({
        "template_id": d.template_id.astype("string"),
        "plan_name": d.plan_name.astype("string"),
        "bowler_kind": d.bowler_kind.astype("string"),
        "bowler_kind_group": np.where(d.bowler_kind.isin(_PACE), "pace", "spin"),
        "batter_hand": d.batter_hand.astype("string"),
        "phase": d.phase.astype("string"),
        "ring_variant": d.ring_variant.astype("string"),
        "intended_line": d.intended_line.astype("string"),
        "intended_length": d.intended_length.astype("string"),
        "master_pitch_line": d.master_pitch_line.astype("string"),
        "master_pitch_length": d.master_pitch_length.astype("string"),
        "positions": d.positions.astype("string"),
        "n_outside_ring": as_int(d.n_outside_ring),
        "max_outside_ring": as_int(d.max_outside_ring),
        "spare_deep_places": as_int(d.spare_deep_places),
        "spare_reason": d.spare_reason.astype("string"),
        "n_leg_side": as_int(d.n_leg_side),
        "n_behind_square_leg": as_int(d.n_behind_square_leg),
        "n_behind_square_strict_275": as_int(d.n_behind_square_strict_275),
        "behind_square_sensitivity": d.behind_square_sensitivity.astype("string"),
        "source_url": d.source_url.map(_url_or_null).astype("string"),
        "source_publisher": d.source_publisher.astype("string"),
        "basis": d.basis.astype("string"),
        "published_date": _to_date(d.published_date),
        "published_date_precision": _precision(d.published_date),
        "additional_source_url": d.additional_source_url.map(_url_or_null).astype("string"),
        "source_licence": d.licence.astype("string").str.replace(_URL, "[terms url]", regex=True).str.replace("kept in private/", "kept privately", regex=False),
        "notes": _basename_paths(d.notes),
        "created_at": _to_date(d.created_at),
    })
    out["bowler_kind_group"] = out.bowler_kind_group.astype("string")
    out["over_limit_strict"] = (out.n_behind_square_strict_275 > 2).astype("boolean")
    out = _add_ring(out)
    return with_src(clean_public(out), "scouts2/coaching_tactics_kb/field_templates.csv",
                    "template ideas adapted in own words (Sportplan / NZC / own composition); private")


@stage("ref_field_template_positions", [TPOS, TEMPL, CHANGES, CT / "load_rules.csv"],
       "one row per template x fielding position", ["template_id", "position"],
       "612 fielder placements of the 68 templates. Private: parent table has Sportplan-derived rows. Load rules "
       "applied: coaching LR02 ring_variant validity columns (same as ref_field_templates; use-time); LR04 "
       "bowler_kind_group pace or spin. Template and ring_variant are repeated from the template.",
       fks={}, private=True, layer="ref")
def ref_field_template_positions(ctx):
    d = _read(TPOS)
    out = pd.DataFrame({
        "template_id": d.template_id.astype("string"),
        "position": d.position.astype("string"),
        "angle_deg": pd.to_numeric(d.angle_deg, errors="coerce").astype("float64"),
        "angle_batter_frame": pd.to_numeric(d.angle_batter_frame, errors="coerce").astype("float64"),
        "batter_hand": d.batter_hand.astype("string"),
        "depth": d.depth.astype("string"),
        "inside_ring": as_bool(d.inside_ring),
        "leg_side": as_bool(d.leg_side),
        "behind_square_leg_side": as_bool(d.behind_square_leg_side),
        "approx_distance_m": pd.to_numeric(d.approx_distance_m, errors="coerce").astype("float64"),
        "bowler_kind": d.bowler_kind.astype("string"),
        "bowler_kind_group": pd.Series(np.where(d.bowler_kind.isin(_PACE), "pace", "spin"), dtype="string"),
        "phase": d.phase.astype("string"),
        "ring_variant": d.ring_variant.astype("string"),
        "basis": d.basis.astype("string"),
    })
    out = _add_ring(out)
    return with_src(clean_public(out), "scouts2/coaching_tactics_kb/field_template_positions.csv",
                    "own work derived from templates (some adapted from Sportplan / NZC); private")


@stage("ref_tactics_principles", [TPRIN, CHANGES, CT / "load_rules.csv"], "one row per tactics principle",
       ["principle_id"],
       "124 tactics principles for game plans (own words). Private: 52 rows cite Sportplan, so the whole table is "
       "private. Keep source_type, basis-like source_publisher and published_date as weights and filters. Load rules "
       "applied: LR01 data_period_start/end as DATE (rows CTK113-CTK115 hold pooled master numbers: use only for a "
       "match after data_period_end); LR02 is_rule_principle = source_type laws (use-time: a rule principle is valid "
       "only inside the valid range of its rule in ref_rule_change_points); LR03 published_date is NULL when the page "
       "is undated (CTK061), published_date_known = false and published_date_precision unknown (exclude or accept only "
       "on retrieval date 2026-11-23 in a backtest). published_date month/year -> first day of the period. "
       "Local file paths in rule_reference and data_check_hint are cut to file names.",
       fks={}, private=True, layer="ref")
def ref_tactics_principles(ctx):
    d = _read(TPRIN)
    src_url = d.source_url.map(lambda v: pd.NA if pd.isna(v) else (_URL.search(v).group(0) if _URL.search(v) else pd.NA))
    out = pd.DataFrame({
        "principle_id": d.principle_id.astype("string"),
        "area": d.area.astype("string"),
        "phase": d.phase.astype("string"),
        "batter_hand": d.batter_hand.astype("string"),
        "bowler_kind": d.bowler_kind.astype("string"),
        "pitch_type": d.pitch_type.astype("string"),
        "dew": d.dew.astype("string"),
        "boundary_side": d.boundary_side.astype("string"),
        "principle": d.principle.astype("string"),
        "rationale": d.rationale.astype("string"),
        "source_url": src_url.astype("string"),
        "source_publisher": d.source_publisher.astype("string"),
        "source_type": d.source_type.astype("string"),
        "source_type_note": d.source_type_note.astype("string"),
        "published_date": _to_date(d.published_date),
        "published_date_precision": _precision(d.published_date),
        "rule_reference": _basename_paths(d.rule_reference),
        "confidence": d.confidence.astype("string"),
        "data_check_hint": _basename_paths(d.data_check_hint),
        "related_research_kb_ids": d.related_research_kb_ids.astype("string"),
        "conflicts_with": d.conflicts_with.astype("string"),
        "pass_added": as_int(d.pass_added),
        "source_licence": d.licence.astype("string").str.replace(_URL, "[terms url]", regex=True).str.replace("kept in private/", "kept privately", regex=False),
        "created_at": _to_date(d.created_at),
        "data_period_start": _to_date(d.data_period_start),
        "data_period_end": _to_date(d.data_period_end),
        "data_period_note": d.data_period_note.astype("string"),
    })
    out["published_date_known"] = out.published_date.notna().astype("boolean")
    out["is_rule_principle"] = (out.source_type == "laws").astype("boolean")
    return with_src(clean_public(out), "scouts2/coaching_tactics_kb/tactics_principles.csv",
                    "own-words principles citing public sources (Sportplan / NZC / governing bodies); private")


# ============================================================ research KB
_TH1 = "proxy only: share of T20I winners whose home country"


@stage("ref_research_principles", [PRIN, RSRC, RK / "load_rules.csv"], "one row per research principle",
       ["principle_id"],
       "115 evidence-backed principles (own words; papers cited by URL or DOI). Load rules applied: LR01 "
       "evidence_strength holds the capped value (k00 rows capped at moderate); the paper's original grade is in "
       "evidence_strength_original; never use 'strong' directly. LR02 crease_test_result is NULL for the 4 TH1 "
       "home-win proxy rows (RKB026, RKB027, RKB080, RKB101). LR03 crease_test_result_usable = false for all rows "
       "(no verdict/fit columns exist yet); load_as_knowledge = false rows are kept with the flag. LR04 "
       "use_as_tactical_knowledge = row_kind tactical and read_basis full_text_or_tables and needs_review false. "
       "LR06 is_other_format (applies_to has 'other format') and use_for_t20_game_plan = load_as_knowledge and LR04 "
       "and not other format. LR07 licence_is_licence = licence_type in cc, odc-by, public_domain. LR09 not applied "
       "at load (check for new rows only; one-off check done). Rows from sources marked do_not_use (the 2 MPRA PDFs) "
       "are dropped (0 rows). Use-time: use a row in a backtest only for a match after usable_from_date; pooled test "
       "numbers only as priors after data_period_end. crease_test_sql (over 600 characters) is not loaded.",
       fks={}, private=False, layer="ref")
def ref_research_principles(ctx):
    d = _read(PRIN)
    # drop rows that depend on a source marked do_not_use (the MPRA files)
    s = _read(RSRC)
    bad = s[as_bool(s.do_not_use.fillna("")).fillna(False).astype(bool)]
    bad_txt = " ".join(bad.url.dropna().astype(str).tolist() + bad.what.dropna().astype(str).tolist()).lower()
    bad_ids = set(re.findall(r"\b(?:c|q|k|p)\d{2,3}\b", bad_txt))
    dep = d.paper_id.isin(bad_ids) | d.source_url.fillna("").str.contains("mpra.ub.uni-muenchen", case=False)
    d = d[~dep].reset_index(drop=True)

    cap = d.evidence_strength_capped.astype("string")
    th1 = d.crease_test_note.fillna("").str.startswith(_TH1)
    res = d.crease_test_result.astype("string").where(~th1)
    load_k = as_bool(d.load_as_knowledge.fillna("false")).fillna(False).astype(bool)
    needs = as_bool(d.needs_review.fillna("false")).fillna(False).astype(bool)
    tact = ((d.row_kind == "tactical") & (d.read_basis == "full_text_or_tables") & ~needs)
    other = d.applies_to.fillna("").str.contains("other format", case=False)
    out = pd.DataFrame({
        "principle_id": d.principle_id.astype("string"),
        "topic": d.topic.astype("string"),
        "row_kind": d.row_kind.astype("string"),
        "statement": d.statement.astype("string"),
        "direction": d.direction.astype("string"),
        "effect_size_text": d.effect_size_text.astype("string"),
        "effect_number_present": as_bool(d.effect_number_present),
        "number_check": d.number_check.astype("string"),
        "sample": d["sample"].astype("string"),
        "data_period": d.data_period.astype("string"),
        "method": d.method.astype("string"),
        "evidence_strength": cap,
        "evidence_strength_original": d.evidence_strength.astype("string"),
        "evidence_strength_capped": cap,
        "peer_reviewed": d.peer_reviewed.astype("string"),
        "applies_to": d.applies_to.astype("string"),
        "paper_id": d.paper_id.astype("string"),
        "published_year": as_int(d.published_year),
        "published_date": _to_date(d.published_date),
        "published_date_precision": d.date_precision.astype("string"),
        "location": d.location.astype("string"),
        "read_basis": d.read_basis.astype("string"),
        "crease_test_sql_hint": d.crease_test_sql_hint.astype("string"),
        "crease_test_status": d.crease_test_status.astype("string"),
        "crease_test_result": res,
        "crease_test_note": d.crease_test_note.astype("string"),
        "contradicts_principle_ids": d.contradicts_principle_ids.astype("string"),
        "needs_review": as_bool(d.needs_review),
        "source_url": d.source_url.astype("string"),
        "source_licence": d.licence.astype("string"),
        "licence_type": d.licence_type.astype("string"),
        "retrieved_at": _to_date(d.retrieved_at),
        "pass_added": as_int(d.pass_added),
        "note": d.note.astype("string"),
        "data_period_start": _to_date(d.data_period_start),
        "data_period_end": _to_date(d.data_period_end),
        "data_period_end_precision": d.data_period_end_precision.astype("string"),
        "data_period_end_basis": d.data_period_end_basis.astype("string"),
        "usable_from_date": _to_date(d.usable_from_date),
        "test_data_period_end": _to_date(d.test_data_period_end),
        "test_run_date": _to_date(d.test_run_date),
        "load_as_knowledge": pd.Series(load_k, dtype="boolean"),
        "exclude_from_heldout_eval": as_bool(d.exclude_from_heldout_eval.fillna("false")),
    })
    out["crease_test_result_usable"] = pd.Series(False, index=out.index, dtype="boolean")
    out["use_as_tactical_knowledge"] = pd.Series(tact, dtype="boolean")
    out["is_other_format"] = pd.Series(other, dtype="boolean")
    out["use_for_t20_game_plan"] = pd.Series(load_k & tact & ~other, dtype="boolean")
    out["licence_is_licence"] = d.licence_type.isin(["cc", "odc-by", "public_domain"]).astype("boolean")
    return with_src(clean_public(out), "scouts2/research_kb/principles.csv",
                    "own-words principle text; papers cited by URL or DOI; see licence_type and source_licence")
