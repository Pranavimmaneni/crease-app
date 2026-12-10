"""Scouts2 text-derived facts: ESPNcricinfo stories, analyst articles, ESPN ball commentary (pitch reports).

Folders: phase2/out/scouts2/local_text_extract/ (11 load rules), analyst_writing/ (8), pitch_venue_intel/ (12).
Every table here comes from copyrighted text, so every table is private. No quote column and no copied text
goes to SQL: quote columns are dropped, raw-text columns (name_as_written) are dropped, and each hand-written
summary is compared with its own quote; a summary that shares a run of 6 or more words with the quote is set
to null (column *_withheld = true). The private/ folders are not read.
Rule log: phase3/pipeline/s2/LOAD_RULES_APPLIED_text_facts.md.
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from .. import config as C
from ..staging import stage
from .common import S2, as_bool, as_date, as_int, clean_public, master_ids, only_master, read_csv, read_parquet, with_src

LTE = S2 / "local_text_extract"
AW = S2 / "analyst_writing"
PVI = S2 / "pitch_venue_intel"

F_FACTS = LTE / "match_story_facts_espn.csv"
F_CASES = LTE / "case_studies_espn.csv"
F_REP = LTE / "bowler_repertoire_stated.csv"
F_TOSS = LTE / "toss_reasons_reviewed.csv"
LR_LTE = LTE / "load_rules.csv"
F_PCLAIM = AW / "player_scouting_claims.csv"
F_TCLAIM = AW / "team_tactics_claims.csv"
F_ACASE = AW / "case_studies.csv"
LR_AW = AW / "load_rules.csv"
F_PITCH = PVI / "pitch_report_facts.csv"
F_PROF = PVI / "venue_pitch_profile.csv"
LR_PVI = PVI / "load_rules.csv"
M_MATCHES = C.MASTER / "matches.parquet"

LIC_ESPN_STORY = "ESPNcricinfo story text: private use only; rule-built or hand-written own-words summaries, no quotes"
LIC_ANALYST = "own summary of copyrighted analyst articles (CricViz, Wisden and others): private; no quotes"
LIC_ESPN_COMM = "ESPNcricinfo ball commentary: private use only; own-words labels, no quotes"

COPY_RUN = 6  # shared run of this many words with the quote = copied text


# ---------------------------------------------------------------------------------------------- helpers
def _tok(s) -> list[str]:
    if s is None or (not isinstance(s, str) and pd.isna(s)):
        return []
    return re.findall(r"[a-z0-9]+", str(s).lower().replace("-", ""))


def _grams(t: list[str], n: int) -> set:
    return {tuple(t[i:i + n]) for i in range(len(t) - n + 1)}


def _copied(text, *quotes, n: int = COPY_RUN) -> bool:
    """True when the text shares a run of n or more words with any of the quotes."""
    g = _grams(_tok(text), n)
    if not g:
        return False
    return any(g & _grams(_tok(q), n) for q in quotes)


def _withhold(d: pd.DataFrame, col: str, quote_cols: list[str], flag: str, check: pd.Series | None = None
              ) -> pd.DataFrame:
    """Null the column where it copies a run of words from one of the quote columns; add a flag column.
    check: optional text to compare instead of the column (for example a template without its list of names)."""
    qs = [d[q] if q in d.columns else pd.Series(pd.NA, index=d.index) for q in quote_cols]
    src = d[col] if check is None else check
    hit = [(_copied(t, *[q.loc[i] for q in qs]) if pd.notna(t) else False) for i, t in src.items()]
    d[flag] = pd.array(hit, dtype="boolean")
    d.loc[d[flag].fillna(False).to_numpy(), col] = pd.NA
    return d


def _ids(d: pd.DataFrame, cols: dict) -> pd.DataFrame:
    """cols = {column: master table}; keep only master ids (FK tolerance 0)."""
    cache = {}
    for c, t in cols.items():
        if c in d.columns:
            key = {"players": "player_id", "teams": "team_id", "matches": "match_id", "venues": "venue_id"}[t]
            if t not in cache:
                cache[t] = master_ids(t, key)
            d[c] = only_master(d[c], cache[t])
    return d


def _bools(d: pd.DataFrame, cols) -> pd.DataFrame:
    for c in cols:
        if c in d.columns:
            d[c] = as_bool(d[c])
    return d


def _ints(d: pd.DataFrame, cols) -> pd.DataFrame:
    for c in cols:
        if c in d.columns:
            d[c] = as_int(d[c])
    return d


def _host(url: pd.Series) -> pd.Series:
    return url.astype("string").str.extract(r"https?://(?:www\.)?([^/]+)")[0].astype("string")


# =========================================================================== local_text_extract
@stage("stg_espn_story_facts", [F_FACTS, LR_LTE], "one row per fact from an ESPNcricinfo preview or report story",
       ["fact_id"],
       "Rule-built facts from 5,510 ESPNcricinfo stories (likely XIs, team changes, pitch, dew, injuries, matchups, "
       "toss reasons). LR01: the leakage test is usable_pre_match (true only for previews), NOT published_date < "
       "match_date. use_as = exclude rows (field_plan_mentioned, 276, mostly wrong) are DROPPED; hint rows "
       "(team_change, captain_statement, impact_player_choice, key_over_bowler) are search hints only. LR03: "
       "h2h_usable flag (prefer master_*_before). LR04: xi_pick_usable = likely_xi AND xi_list_ok AND option_rank = 1; "
       "use name_clean (name_as_written dropped). LR05: likely_xi player_id is the pre-match pool resolution, not who "
       "played. LR06: player_id_confirmed = player_id_status in (only_player_named, list_name); else player_ids_all "
       "are candidates. LR11: tags of pitch/dew rows are keyword hints, not labels. LR10: quote dropped; fact text "
       "copying 6+ words of the quote is nulled (fact_withheld).",
       {"match_id": "matches(match_id)", "team_id": "teams(team_id)", "player_id": "players(player_id)",
        "matchup_batter_id": "players(player_id)", "matchup_bowler_id": "players(player_id)"}, private=True)
def stg_espn_story_facts(ctx):
    d = read_csv(F_FACTS)
    d = d[d.use_as != "exclude"].copy()                                   # LR (README/H2): exclude rows dropped
    # LR10 + text rule. A rule template ends with a list of player names; names are not copied text, so the
    # check uses the template part only. Hand-written rows (toss_reason) are checked in full.
    chk = d.fact.where(d.text_origin == "hand_written", d.fact.astype("string").str.split("players named").str[0])
    d = _withhold(d, "fact", ["quote_under_15_words"], "fact_withheld", check=chk)
    d = _ints(d, ["batting_position", "option_rank", "n_options", "n_balls", "n_runs", "n_dismissals",
                  "master_balls_before", "master_runs_before", "master_dismissals_before"])
    d = _bools(d, ["usable_pre_match", "is_captain", "is_wk", "impact_candidate", "name_cut", "xi_list_ok",
                   "pitch_reused_hint", "reviewed"])
    d = _ids(d, {"match_id": "matches", "team_id": "teams", "player_id": "players",
                 "matchup_batter_id": "players", "matchup_bowler_id": "players"})
    d["published_date"] = as_date(d.published_date)
    d["match_date"] = as_date(d.match_date)
    # load-rule flags
    d["h2h_usable"] = d.h2h_master_check.isin(["pair_in_master", "roles_swapped_by_master"]).astype("boolean")  # LR03
    d["xi_pick_usable"] = ((d.fact_type == "likely_xi") & d.xi_list_ok.fillna(False)
                           & (d.option_rank == 1).fillna(False)).astype("boolean")                           # LR04
    d["player_id_confirmed"] = (d.player_id.notna()
                                & d.player_id_status.isin(["only_player_named", "list_name"])).astype("boolean")  # LR06
    keep = ["fact_id", "doc_id", "story_kind", "section", "published_date", "match_id", "match_date", "season_key",
            "competition", "usable_pre_match", "use_as", "fact_type", "fact", "fact_withheld", "tags", "notes_flags",
            "team_id", "team_id_source", "player_id", "player_ids_all", "player_id_basis", "player_id_method",
            "player_id_candidates", "player_id_status", "player_id_confirmed",
            "batting_position", "is_captain", "is_wk", "impact_candidate", "name_clean", "name_cut", "option_rank",
            "n_options", "xi_label", "xi_list_flags", "xi_list_ok", "xi_pick_usable",
            "matchup_batter_id", "matchup_bowler_id", "n_balls", "n_runs", "n_dismissals", "h2h_master_check",
            "h2h_usable", "master_balls_before", "master_runs_before", "master_dismissals_before",
            "pitch_reused_hint", "toss_decision_master", "reviewed", "text_origin"]
    out = clean_public(d[keep].reset_index(drop=True))
    return with_src(out, "scouts2/local_text_extract/match_story_facts_espn.csv (ESPNcricinfo stories)", LIC_ESPN_STORY)


@stage("stg_espn_case_studies", [F_CASES, LR_LTE, M_MATCHES],
       "one row per hand-reviewed real game plan in an ESPNcricinfo story", ["case_id"],
       "Game-plan examples (who executed which plan against whom) from ESPNcricinfo stories. LR09: only "
       "review_status = kept_real_plan (93 of 657; read_not_a_plan and not_reviewed rows dropped); for pre-match "
       "plans with outcome 'report text not checked', compute the outcome from verify_sql_hint before scoring. "
       "LR01: pre-match use only with usable_pre_match = true. Ids of preview rows were resolved with the match XI "
       "(check before use as a pre-match feature). LR10: quotes dropped; plan/outcome text copying 6+ words of a "
       "quote is nulled (plan_withheld, outcome_withheld).",
       {"match_id": "matches(match_id)", "team_id": "teams(team_id)", "executor_team_id": "teams(team_id)",
        "target_team_id": "teams(team_id)", "target_player_id": "players(player_id)",
        "executed_by": "players(player_id)"}, private=True)
def stg_espn_case_studies(ctx):
    d = read_csv(F_CASES)
    d = d[d.review_status == "kept_real_plan"].copy()                     # LR09
    q = ["plan_quote_under_15_words", "outcome_quote_under_15_words"]
    d = _withhold(d, "plan_described", q, "plan_withheld")
    d = _withhold(d, "outcome_as_reported", q, "outcome_withheld")
    d = _ids(d, {"match_id": "matches", "team_id": "teams", "executor_team_id": "teams", "target_team_id": "teams",
                 "target_player_id": "players", "executed_by": "players"})
    d = _bools(d, ["usable_pre_match", "reviewed"])
    d["published_date"] = as_date(d.published_date)
    m = read_parquet(M_MATCHES, columns=["match_id", "match_date"])
    d["match_date"] = d.match_id.map(dict(zip(m.match_id.astype("int64"), as_date(m.match_date)))).astype("string")
    keep = ["case_id", "match_id", "match_date", "published_date", "usable_pre_match", "case_type", "team_id",
            "executor_team_id", "executed_by", "executed_by_name", "target_team_id", "target_player_id",
            "plan_described", "plan_withheld", "outcome_as_reported", "outcome_withheld", "verify_sql_hint",
            "doc_id", "source_url", "reviewed", "review_status", "text_origin", "team_id_fill"]
    out = clean_public(d[keep].reset_index(drop=True))
    return with_src(out, "scouts2/local_text_extract/case_studies_espn.csv (ESPNcricinfo stories, hand review)",
                    LIC_ESPN_STORY)


@stage("stg_bowler_repertoire_stated", [F_REP, LR_LTE], "one row per bowler, delivery type and evidence document",
       ["repertoire_id"],
       "Delivery types a bowler is stated to bowl (iplt20.com bios and ESPNcricinfo stories). LR07: use only "
       "use_as_repertoire = usable AND (evidence = stated_in_bio OR n_story_mentions >= 2); usable = evidence "
       "stated_in_bio or confidence medium/high (52 of 180). LR08: rows with date_basis = "
       "retrieval_date_not_page_date have published_date = retrieval date: planning after that date only, never in a "
       "back-test. Story rows used the match XI for ids. Quote dropped.",
       {"player_id": "players(player_id)"}, private=True)
def stg_bowler_repertoire_stated(ctx):
    d = read_csv(F_REP)
    d = _ids(d, {"player_id": "players"})
    d = _bools(d, ["usable"])
    d["n_story_mentions"] = as_int(d.n_story_mentions)
    d["published_date"] = as_date(d.published_date)
    d["use_as_repertoire"] = (d.usable.fillna(False)
                              & ((d.evidence == "stated_in_bio") | (d.n_story_mentions >= 2).fillna(False))
                              ).astype("boolean")                                                    # LR07
    d.insert(0, "repertoire_id", np.arange(1, len(d) + 1, dtype="int64"))
    keep = ["repertoire_id", "player_id", "player_name", "delivery_type", "evidence", "confidence", "usable",
            "n_story_mentions", "use_as_repertoire", "published_date", "date_basis", "doc_id", "source_url", "notes"]
    out = clean_public(d[keep])
    return with_src(out, "scouts2/local_text_extract/bowler_repertoire_stated.csv (iplt20.com bios; ESPNcricinfo)",
                    "iplt20.com bio text / ESPNcricinfo story text: private use only; own-words labels, no quotes")


@stage("stg_toss_reasons", [F_TOSS, LR_LTE], "one row per hand-read toss reason in an ESPNcricinfo story",
       ["toss_reason_id"],
       "Why the toss winner chose to bat or bowl (216 hand-read rows). kind = preview_expectation (usable "
       "pre-match) or report_stated (after the fact). LR01: pre-match use only with usable_pre_match = true. "
       "reason_codes letters, reason_words words; team_id and toss_decision_master from master. LR10: quote "
       "dropped; reason text copying 6+ words of the quote is nulled (fact_withheld; reason_words still hold the "
       "reason).",
       {"match_id": "matches(match_id)", "team_id": "teams(team_id)"}, private=True)
def stg_toss_reasons(ctx):
    d = read_csv(F_TOSS)
    d = _withhold(d, "fact", ["quote_under_15_words"], "fact_withheld")
    d = _ids(d, {"match_id": "matches", "team_id": "teams"})
    d = _bools(d, ["usable_pre_match", "reviewed"])
    d["published_date"] = as_date(d.published_date)
    d["match_date"] = as_date(d.match_date)
    d = d.rename(columns={"fact": "reason_summary"})
    keep = ["toss_reason_id", "doc_id", "story_kind", "kind", "match_id", "match_date", "season_key", "competition",
            "published_date", "usable_pre_match", "team_id", "toss_decision_master", "reason_codes", "reason_words",
            "reason_summary", "fact_withheld", "reviewed", "text_origin"]
    out = clean_public(d[keep].reset_index(drop=True))
    return with_src(out, "scouts2/local_text_extract/toss_reasons_reviewed.csv (ESPNcricinfo stories, hand review)",
                    LIC_ESPN_STORY)


# ============================================================================== analyst_writing
@stage("stg_analyst_claims", [F_PCLAIM, F_TCLAIM, LR_AW],
       "one row per analyst claim about a player or a team", ["claim_id"],
       "Dated, testable claims from analyst articles (CricViz, Wisden, CricInspo, Deep Point and others), own-words "
       "summaries. claim_kind = player or team. Use-time LR002: a claim is usable for a match only when "
       "published_date < match_date (same day not usable) and data_period_end <= published_date (dates_ok). "
       "LR001/LR004: usable_current_form = staleness_flag = current AND published_date >= 2022-01-01; aging and "
       "dated rows are history only. LR005: sql_check_ok = testable_in_master in (yes, partial). LR006: run "
       "verify_sql_hint only when hint_is_sql (starts with SELECT/WITH; strip text after --). LR007: empty team_id "
       "(Afghanistan, All IPL teams) is kept; never map it to another team. LR008: Wisden/CricInspo cite CricViz or "
       "ESPN data; count one source once (source_host). Quotes dropped.",
       {"player_id": "players(player_id)", "team_id": "teams(team_id)"}, private=True)
def stg_analyst_claims(ctx):
    p = read_csv(F_PCLAIM)
    p["claim_kind"] = "player"
    t = read_csv(F_TCLAIM)
    t["claim_kind"] = "team"
    d = pd.concat([p, t], ignore_index=True)
    d = _ids(d, {"player_id": "players", "team_id": "teams"})
    for c in ["published_date", "data_period_end"]:
        d[c] = as_date(d[c])
    d["dates_ok"] = (d.data_period_end <= d.published_date).astype("boolean")                       # LR002
    d["usable_current_form"] = ((d.staleness_flag == "current")
                                & (d.published_date >= "2022-01-01").fillna(False)).astype("boolean")  # LR001, LR004
    d["sql_check_ok"] = d.testable_in_master.isin(["yes", "partial"]).astype("boolean")             # LR005
    d["hint_is_sql"] = d.verify_sql_hint.astype("string").str.match(r"^\s*(SELECT|WITH)\b", case=False) \
        .fillna(False).astype("boolean")                                                              # LR006
    d["source_host"] = _host(d.source_url)                                                            # LR008
    keep = ["claim_id", "claim_kind", "player_id", "player_name", "role", "team_id", "team_name", "competition",
            "competition_ids", "season_key", "aspect", "claim", "numbers_as_stated", "period", "published_date",
            "data_period_end", "dates_ok", "staleness_flag", "staleness_note", "usable_current_form",
            "testable_in_master", "sql_check_ok", "reliability", "verify_sql_hint", "hint_is_sql", "article_id",
            "source_url", "source_host"]
    d["competition_ids"] = d.competition_ids.astype("string")
    out = clean_public(d[keep])
    return with_src(out, "scouts2/analyst_writing/player_scouting_claims.csv; team_tactics_claims.csv", LIC_ANALYST)


@stage("stg_analyst_case_studies", [F_ACASE, LR_AW, M_MATCHES],
       "one row per match-linked game plan in an analyst article", ["case_id"],
       "Match-linked plans from analyst articles (World Cup 2022/2026, IPL 2025/2026, Blast 2016), own-words "
       "summaries. LR003: usable_pre_match_strict = usable_pre_match (yes) AND published_date < master match_date "
       "(CS005, same day, is held back; CS016 is not usable); usable_note gives the reason.",
       {"match_id": "matches(match_id)", "team_id": "teams(team_id)", "target_player_id": "players(player_id)"},
       private=True)
def stg_analyst_case_studies(ctx):
    d = read_csv(F_ACASE)
    d = _ids(d, {"match_id": "matches", "team_id": "teams", "target_player_id": "players"})
    d["usable_pre_match"] = as_bool(d.usable_pre_match)
    d["published_date"] = as_date(d.published_date)
    m = read_parquet(M_MATCHES, columns=["match_id", "match_date"])
    d["match_date"] = d.match_id.map(dict(zip(m.match_id.astype("int64"), as_date(m.match_date)))).astype("string")
    d["usable_pre_match_strict"] = (d.usable_pre_match.fillna(False)
                                    & (d.published_date < d.match_date).fillna(False)).astype("boolean")  # LR003
    keep = ["case_id", "match_id", "match_date", "published_date", "usable_pre_match", "usable_pre_match_strict",
            "usable_note", "team_id", "team_name", "target_player_id", "target_player_name", "plan_described",
            "executed_by", "outcome_as_reported", "verify_sql_hint", "article_id", "source_url"]
    out = clean_public(d[keep])
    return with_src(out, "scouts2/analyst_writing/case_studies.csv", LIC_ANALYST)


# ============================================================================ pitch_venue_intel
@stage("stg_pitch_report_facts", [F_PITCH, LR_PVI], "one row per pitch/conditions fact in ESPNcricinfo ball commentary",
       ["fact_row_id"],
       "Pitch, grass, cracks, dew, boundary, wind and par-score facts from ESPNcricinfo commentary (518 matches), "
       "own-words labels. Reader-comment rows (235) are DROPPED. LR02: for a feature of the same match use only "
       "pre_match_usable = true (pre_text, innings 1, over <= 1); every other row only for later matches "
       "(match_date < target date). LR05: weak signals: use counts of mentions only; value_text of pitch_behaviour, "
       "boundary_size and reporter_role is not a measure. LR11: quote dropped.",
       {"match_id": "matches(match_id)", "venue_id": "venues(venue_id)"}, private=True)
def stg_pitch_report_facts(ctx):
    d = read_csv(F_PITCH)
    reader = as_bool(d.is_reader_comment).fillna(False) | (d.reporter_role == "reader_comment")
    d = d[~reader.to_numpy()].copy()
    d = _ids(d, {"match_id": "matches", "venue_id": "venues"})
    d = _ints(d, ["fact_row_id", "cricinfo_match_id", "inning", "over", "ball", "comment_id"])
    d["pre_match_usable"] = as_bool(d.pre_match_usable)
    d["value_num"] = pd.to_numeric(d.value_num, errors="coerce").astype("float64")
    d["match_date"] = as_date(d.match_date)
    d["published_date"] = as_date(d.published_date)
    keep = ["fact_row_id", "match_id", "venue_id", "cricinfo_match_id", "match_date", "published_date", "fact_type",
            "value_text", "value_num", "unit", "reporter_role", "text_field", "inning", "over", "ball", "comment_id",
            "pre_match_usable"]
    out = clean_public(d[keep].reset_index(drop=True))
    return with_src(out, "scouts2/pitch_venue_intel/pitch_report_facts.csv (ESPNcricinfo ball commentary)",
                    LIC_ESPN_COMM)


_ADMIN = {"capacity", "owner_operator", "ends", "opened_year", "floodlights_since", "ground_broken_year",
          "ground_shape", "renovation_year"}


@stage("stg_venue_pitch_profile", [F_PROF, LR_PVI], "one row per venue, attribute and basis",
       ["venue_id", "attribute", "basis"],
       "Venue and pitch attributes (long form): basis = dbpedia (ground facts), official (ICC / cricket.com.au "
       "pages) or reported (shares of ESPNcricinfo commentary matches). LR01: usable_backtest = false for basis = "
       "reported (pooled roll-ups; never in training or back-tests; use only for fixtures after published_date; "
       "recompute shares from stg_pitch_report_facts as of each match). LR03/LR08b/LR08c: value_num_usable = false "
       "for multi-value or unchecked capacity rows (venues 126, 128, 138), floodlights_since (yes/no only) and "
       "short_side_note with another unit. LR06/LR08a: weak_signal = true for pitch_character_* reported shares "
       "(mentions, not measures; not for pitch_indices) and DBpedia grass_cover_note (playing surface, not pitch "
       "grass). LR07: attribute_group maps ground_broken_year, ground_shape, renovation_year to admin. LR10: "
       "venue_key merges venue 286 into 237 (same ground). LR11: quotes dropped.",
       {"venue_id": "venues(venue_id)"}, private=True)
def stg_venue_pitch_profile(ctx):
    d = read_csv(F_PROF)
    d = _ids(d, {"venue_id": "venues"})
    d = d[d.venue_id.notna()].copy()
    d["venue_key"] = d.venue_id.replace({286: 237}).astype("Int64")                                   # LR10
    d["value_num"] = pd.to_numeric(d.value_num, errors="coerce").astype("float64")
    d = _ints(d, ["n_matches_hit", "n_matches_base"])
    d["low_sample"] = as_bool(d.low_sample)
    d["published_date"] = as_date(d.published_date)
    d["as_of_date"] = d.as_of_date.astype("string")
    d["usable_backtest"] = (d.basis != "reported").astype("boolean")                                   # LR01
    cap = d.attribute == "capacity"
    multi = d.value_text.astype("string").str.split(" (", n=1, regex=False).str[0].str.contains(";", regex=False) \
        .fillna(False)
    cap_ok = (d.basis == "official") | (~multi & ~d.venue_id.isin([126, 128, 138]))
    vnu = d.value_num.notna()
    vnu &= ~(cap & ~cap_ok)                                                                             # LR03
    vnu &= d.attribute != "floodlights_since"                                                           # LR08b
    vnu &= ~((d.attribute == "short_side_note") & ~d.unit.isin(["m", "share of matches"]))             # LR08c
    d["value_num_usable"] = vnu.astype("boolean")
    d["weak_signal"] = ((d.attribute.str.startswith("pitch_character_") & (d.basis == "reported"))
                        | ((d.attribute == "grass_cover_note") & (d.basis == "dbpedia"))).astype("boolean")  # LR06, LR08a
    d["attribute_group"] = np.where(d.attribute.isin(_ADMIN), "admin", "pitch_or_conditions")           # LR07
    # text rule: official value_text that copies 6+ words of its quote is nulled
    d = _withhold(d, "value_text", ["quote_under_15_words"], "value_text_withheld")
    # the roll-up rows name a private snapshot file as source: replace it with a public pointer
    rep = d.basis == "reported"
    d["source_url"] = d.source_url.astype("string")
    d.loc[rep.to_numpy(), "source_url"] = "ESPNcricinfo ball commentary roll-up (see stg_pitch_report_facts)"
    keep = ["venue_id", "venue_key", "attribute", "attribute_group", "basis", "value_text", "value_text_withheld",
            "value_num", "unit", "value_num_usable", "weak_signal", "usable_backtest", "n_matches_hit",
            "n_matches_base", "low_sample", "as_of_date", "published_date", "date_note", "retrieved_at", "source_url",
            "licence"]
    lic = d.licence.astype("string")
    out = clean_public(d[keep].reset_index(drop=True))
    out = with_src(out, "scouts2/pitch_venue_intel/venue_pitch_profile.csv (DBpedia; ICC pages; ESPNcricinfo "
                        "commentary roll-ups)", "")
    out["licence"] = (lic.reset_index(drop=True)
                      .str.replace(r"[;,]?\s*quotes? under 15 words", "", regex=True)
                      .str.replace("facts and short quote only", "facts only (quotes not loaded)", regex=False)
                      .astype("string"))
    return out
