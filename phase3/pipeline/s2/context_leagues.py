"""Scouts2 stages: context T20 leagues from Cricsheet (phase2/out/scouts2/cricsheet_context/).

Thirteen club T20 leagues that are not in master (PSL, BPL, LPL, ILT20, The Hundred, Super Smash, CSA T20 Challenge,
Mzansi Super League, Nepal PL, European T20 PL, Major Clubs T20, Ireland Inter-Provincial, CSA Pro20), the
league-strength factor v0 and the wagon-based field layer.

Id rules:
- The scout gives the context matches, innings, deliveries, competitions, teams and new players and venues surrogate ids
  from 10,000,000. These columns have the prefix ctx_ here and have no foreign key.
- A column that mixes master ids and surrogate ids (venue, player) is split: ctx_<col> keeps the raw value, <col> keeps
  only master ids (only_master) and has a foreign key.
- No context league is in master, so the season_key of a context league is the Cricsheet season text with '/' replaced
  by '-' (the master rule for club competitions, for example '2024-25'). The master-league rows of the league-strength
  file and the field files use the master season_key.

Load rules R01-R10 (load_rules.csv): see phase3/pipeline/s2/LOAD_RULES_APPLIED_context_leagues.md.
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from .. import config as C
from ..staging import stage
from .common import S2, as_bool, as_date, as_int, clean_public, master_ids, only_master, read_csv, read_parquet

D = S2 / "cricsheet_context"
FD = D / "field"
RULES = D / "load_rules.csv"
M = C.MASTER

F_COMP = D / "stg_context_competitions.csv"
F_TEAMS = D / "stg_context_teams.csv"
F_VENUES = D / "stg_context_venues.csv"
F_PLAYERS = D / "stg_context_players.csv"
F_MATCHES = D / "stg_context_matches.parquet"
F_INNINGS = D / "stg_context_innings.parquet"
F_DELIV = D / "stg_context_deliveries.parquet"
F_WKTS = D / "stg_context_wickets.parquet"
F_MP = D / "stg_context_match_players.parquet"
F_LS = D / "league_strength_v0.csv"
F_IFS = FD / "inferred_field_settings.csv"
F_CATCH = FD / "catch_positions.csv"

LIC = C.LICENCE["cricsheet"]
SRC = "scouts2/cricsheet_context/"
EXCLUDED_LEAGUES = ("MCT", "NPL")          # R04: ignore completely in league strength
STAGED_COORDS = ["wagon_x", "wagon_y", "wagon_zone", "angle_deg", "angle_batter_frame", "radius_px", "radius_rel",
                 "radius_striker_px"]       # R09 / P6: blank for the 504 IPL 2025 mirror catches
SEASON_KEY_RE = re.compile(r"^\d{4}(-\d{2})?$")


# ------------------------------------------------------------------ helpers
def _src(df: pd.DataFrame, file: str, licence: str = LIC) -> pd.DataFrame:
    """Set source and licence; keep retrieved_at (R07)."""
    df = df.copy()
    df["source"] = SRC + file
    df["licence"] = licence
    if "retrieved_at" not in df.columns:
        df["retrieved_at"] = "2026-11-23"
    df["retrieved_at"] = df["retrieved_at"].astype("string")
    return df


def _split(df: pd.DataFrame, col: str, ids: set, mapper: dict | None = None) -> pd.DataFrame:
    """Split a mixed master/surrogate id column: ctx_<col> = raw value, <col> = master id only."""
    raw = as_int(df[col])
    df = df.drop(columns=[col])
    df["ctx_" + col] = raw
    m = raw if mapper is None else raw.map(lambda v: mapper.get(int(v), v) if pd.notna(v) else pd.NA)
    df[col] = only_master(m, ids)
    return df


def _venue_master_map() -> dict:
    """R01 + R08: context venue id -> master venue id, from stg_context_venues.csv (new_venue = false is the truth).

    The scout and the main session already wrote the master id into stg_context_matches/deliveries for the 53 linked
    venue texts; this map makes the rule hold also for an older copy (idempotent). VENUE_ID_REMAP (112 -> 113) is
    applied last.
    """
    v = read_csv(F_VENUES)
    v = v[(~v.new_venue.astype(bool)) & v.master_venue_id.notna()]
    out = {int(a): int(C.VENUE_ID_REMAP.get(int(b), int(b))) for a, b in zip(v.venue_id, v.master_venue_id)}
    for a, b in C.VENUE_ID_REMAP.items():
        out.setdefault(int(a), int(b))
    return out


def _check_season_keys(s: pd.Series, what: str):
    bad = s.dropna()
    bad = bad[~bad.astype(str).str.match(SEASON_KEY_RE) & (bad.astype(str) != "ALL")]
    if len(bad):
        raise ValueError(f"{what}: season_key not in master format: {bad.unique()[:5].tolist()}")


# ====================================================================== competitions, teams, venues, players
@stage("stg_ctx_competitions", [F_COMP, RULES], "one row per context competition (13 Cricsheet club T20 leagues)",
       ["ctx_competition_id"],
       "Context leagues not in master (PSL, BPL, LPL, ILT20, The Hundred, Super Smash, CSA T20 and others). "
       "ctx_competition_id is a scout surrogate id (10,000,000+), not a master competition_id. format = T20 or 100-ball.",
       {}, private=False)
def stg_ctx_competitions(ctx):
    d = read_csv(F_COMP)
    out = pd.DataFrame({"ctx_competition_id": as_int(d.competition_id), "competition_code": d.competition_code,
                        "name": d["name"], "format": d["format"], "retrieved_at": d.retrieved_at})
    return clean_public(_src(out, "stg_context_competitions.csv"))


@stage("stg_ctx_teams", [F_TEAMS, M / "teams.parquet", RULES], "one row per context team name", ["ctx_team_id"],
       "Team names of the context leagues. All 142 are new to master (team_id is empty: no master team is the same "
       "franchise). franchise_group_key / canonical_team_candidate group spelling variants and certain renames only; "
       "group_confidence = self, high, medium or low.",
       {"team_id": "teams(team_id)"}, private=False)
def stg_ctx_teams(ctx):
    d = read_csv(F_TEAMS)
    out = pd.DataFrame({"ctx_team_id": as_int(d.team_id), "name": d["name"], "competitions": d.competitions,
                        "n_matches": as_int(d.n_matches),
                        "team_id": only_master(d.master_team_candidate_id, master_ids("teams", "team_id")),
                        "franchise_group_key": d.franchise_group_key, "canonical_team_candidate": d.canonical_team_candidate,
                        "group_confidence": d.group_confidence, "group_basis": d.group_basis, "note": d.note,
                        "retrieved_at": d.retrieved_at})
    return clean_public(_src(out, "stg_context_teams.csv"))


@stage("stg_ctx_venues", [F_VENUES, M / "venues.parquet", RULES], "one row per context venue text", ["ctx_venue_id"],
       "Venue texts of the context leagues. ctx_venue_id is the id used in the context matches/deliveries files "
       "(a master id for exact-alias venues, else a surrogate 10,000,000+). venue_id = master venue for the 53 linked "
       "texts (exact alias 35, name+city 8, renamed ground confirmed by the main session 10); 30 texts are new grounds. "
       "R08: new_venue in this table is the truth (unlinked.csv is not used). Eden Park Outer Oval stays new.",
       {"venue_id": "venues(venue_id)"}, private=False)
def stg_ctx_venues(ctx):
    d = read_csv(F_VENUES)
    vmap = _venue_master_map()
    mv = master_ids("venues", "venue_id")
    raw = as_int(d.venue_id)
    out = pd.DataFrame({"ctx_venue_id": raw,
                        "venue_id": only_master(raw.map(lambda v: vmap.get(int(v), v)), mv),
                        "name_raw": d.name_raw, "city": d.city, "competitions": d.competitions,
                        "n_matches": as_int(d.n_matches), "new_venue": d.new_venue.astype("boolean"),
                        "master_venue_candidate_id": only_master(
                            d.master_venue_candidate_id.map(lambda v: C.VENUE_ID_REMAP.get(int(v), v)
                                                            if pd.notna(v) else v), mv),
                        "candidate_name": d.candidate_name, "match_method": d.match_method,
                        "candidate_confidence": d.candidate_confidence, "link_basis": d.link_basis,
                        "retrieved_at": d.retrieved_at})
    # a linked text must have a master id; a new text must not
    assert out.loc[~out.new_venue, "venue_id"].notna().all() and out.loc[out.new_venue, "venue_id"].isna().all()
    return clean_public(_src(out, "stg_context_venues.csv"))


@stage("stg_ctx_players", [F_PLAYERS, M / "players.parquet", M / "bowling_styles.parquet", RULES],
       "one row per player who played in a context league", ["ctx_player_id"],
       "Context-league players. ctx_player_id = master player_id for the 1,388 linked players, else a surrogate "
       "(10,000,000+; new_player = true). player_id = master id only. R03: batting_hand = coalesce(master, DBpedia, "
       "infobox fill); style = master style_id first, then DBpedia pace_or_spin, then infobox fill (hand_basis, "
       "style_basis say which). A DBpedia or infobox value never overwrites a master value. DBpedia/infobox labels are "
       "CC BY-SA 3.0 (hand_style_licence).",
       {"player_id": "players(player_id)"}, private=False)
def stg_ctx_players(ctx):
    d = read_csv(F_PLAYERS)
    mp = read_parquet(M / "players.parquet", columns=["player_id", "batting_hand", "style_id", "full_name"])
    bs = read_parquet(M / "bowling_styles.parquet", columns=["style_id", "name", "pace_or_spin"])
    mp = mp.merge(bs, on="style_id", how="left").set_index("player_id")
    raw = as_int(d.player_id)
    pid = only_master(raw, set(mp.index.astype("int64")))
    linked = pid.notna()
    # master values: fresh from master/parquet (fall back to the scout's copy of them)
    m_hand = pid.map(mp.batting_hand).astype("string").where(linked)
    m_hand = m_hand.fillna(d.master_batting_hand.astype("string").where(linked))
    m_style = as_int(pid.map(mp.style_id)).where(linked)
    m_style = m_style.fillna(as_int(d.master_style_id).where(linked)).astype("Int64")
    m_pos = m_style.map(bs.set_index("style_id").pace_or_spin).astype("string")
    m_text = m_style.map(bs.set_index("style_id")["name"]).astype("string")

    def coalesce(*parts):
        vals = [p.astype("string") for p, _ in parts]
        out_v = vals[0].copy()
        basis = pd.Series(pd.NA, index=out_v.index, dtype="string")
        basis = basis.mask(vals[0].notna(), parts[0][1])
        for v, (_, name) in zip(vals[1:], parts[1:]):
            take = out_v.isna() & v.notna()
            out_v = out_v.mask(take, v)
            basis = basis.mask(take, name)
        return out_v, basis

    # DBpedia values exist only for new players; the infobox fill only for linked players (R03)
    hand, hand_basis = coalesce((m_hand, "master"), (d.batting_hand, "dbpedia"), (d.infobox_fill_batting, "infobox"))
    pos, style_basis = coalesce((m_pos, "master"), (d.pace_or_spin, "dbpedia"), (d.infobox_fill_pace_or_spin, "infobox"))
    text = m_text.copy()
    text = text.mask(text.isna() & (style_basis == "dbpedia"), d.bowling_style_text.astype("string"))
    text = text.mask(text.isna() & (style_basis == "infobox"), d.infobox_fill_bowling.astype("string"))
    used_cc = hand_basis.isin(["dbpedia", "infobox"]) | style_basis.isin(["dbpedia", "infobox"])
    out = pd.DataFrame({"ctx_player_id": raw, "player_id": pid, "new_player": d.new_player.astype("boolean"),
                        "cricsheet_key": d.cricsheet_key, "cricinfo_id": as_int(d.cricinfo_id),
                        "scorecard_name": d.scorecard_name, "unique_name": d.unique_name,
                        "full_name": pid.map(mp.full_name).astype("string").fillna(d.master_full_name.astype("string")),
                        "competitions": d.competitions, "n_matches": as_int(d.n_matches),
                        "batting_hand": hand, "hand_basis": hand_basis,
                        "style_id": m_style, "pace_or_spin": pos, "bowling_style_text": text, "style_basis": style_basis,
                        "dbpedia_uri": d.dbpedia_uri.where(d.dbp_match_check.eq("surname_ok")),
                        "hand_style_licence": pd.Series(np.where(used_cc, C.LICENCE["dbpedia"], None),
                                                        index=d.index, dtype="string"),
                        "retrieved_at": d.retrieved_at})
    return clean_public(_src(out, "stg_context_players.csv"))


# ====================================================================== matches, innings, deliveries, wickets, XIs
@stage("stg_ctx_matches", [F_MATCHES, F_VENUES, M / "venues.parquet", M / "players.parquet", RULES],
       "one row per context-league match", ["ctx_match_id"],
       "Context-league matches in the master matches layout. ctx_* ids are scout surrogates (10,000,000+; not stable "
       "across a re-parse: source_match_id is the stable Cricsheet id). venue_id = master venue (R01: 1,980 of 2,289 "
       "matches; ctx_venue_id keeps the raw id). player_of_match_id = master player only. season_key = Cricsheet "
       "season with '/' -> '-' (master rule). R10: t20i_type cast to text. format = T20 or 100-ball (The Hundred: "
       "balls_per_over 5, balls_per_innings 100).",
       {"venue_id": "venues(venue_id)", "player_of_match_id": "players(player_id)"}, private=False)
def stg_ctx_matches(ctx):
    d = read_parquet(F_MATCHES)
    mv, mp = master_ids("venues", "venue_id"), master_ids("players", "player_id")
    _check_season_keys(d.season_key, "stg_ctx_matches")
    d = d.drop(columns=["source", "licence"], errors="ignore")
    d["match_date"] = as_date(d.match_date)
    d["t20i_type"] = d.t20i_type.astype("string")                                     # R10
    d = d.rename(columns={"match_id": "ctx_match_id", "competition_id": "ctx_competition_id",
                          "team1_id": "ctx_team1_id", "team2_id": "ctx_team2_id",
                          "toss_winner_id": "ctx_toss_winner_id", "winner_id": "ctx_winner_id",
                          "super_over_winner_id": "ctx_super_over_winner_id"})
    d = _split(d, "venue_id", mv, _venue_master_map())                                # R01
    d = _split(d, "player_of_match_id", mp)
    for c in ("ctx_match_id", "ctx_competition_id", "season", "ctx_team1_id", "ctx_team2_id", "ctx_toss_winner_id",
              "ctx_winner_id", "win_by_runs", "win_by_wickets", "ctx_super_over_winner_id", "match_number", "overs",
              "cricinfo_match_id", "balls_per_over", "balls_per_innings"):
        d[c] = as_int(d[c])
    for c in ("in_cricreadr", "has_ball_locations"):
        d[c] = d[c].astype("boolean")
    first = ["ctx_match_id", "source_match_id", "competition_code", "ctx_competition_id", "season", "season_label",
             "season_key", "match_date", "venue_id", "ctx_venue_id"]
    d = d[first + [c for c in d.columns if c not in first]]
    return clean_public(_src(d, "stg_context_matches.parquet"))


@stage("stg_ctx_innings", [F_INNINGS, RULES], "one row per context-league innings (super overs included)",
       ["ctx_innings_id"],
       "Context-league innings in the master innings layout plus the Cricsheet powerplays text and raw_total_runs. "
       "All ids are scout surrogates (no foreign key).", {}, private=False)
def stg_ctx_innings(ctx):
    d = read_parquet(F_INNINGS).drop(columns=["source", "licence"], errors="ignore")
    d = d.rename(columns={"innings_id": "ctx_innings_id", "match_id": "ctx_match_id",
                          "batting_team_id": "ctx_batting_team_id", "bowling_team_id": "ctx_bowling_team_id"})
    for c in ("ctx_innings_id", "ctx_match_id", "innings_no", "ctx_batting_team_id", "ctx_bowling_team_id",
              "target_runs", "raw_total_runs"):
        d[c] = as_int(d[c])
    d["is_super_over"] = d.is_super_over.astype("boolean")
    return clean_public(_src(d, "stg_context_innings.parquet"))


@stage("stg_ctx_deliveries", [F_DELIV, F_VENUES, M / "venues.parquet", M / "players.parquet", RULES],
       "one row per context-league ball", ["ctx_delivery_id"],
       "Context-league balls in the master deliveries layout. batter_id, bowler_id, non_striker_id = master player "
       "only (ctx_* keep the raw id; new players have only the ctx id). venue_id = master venue (R01). Phase: T20 by "
       "over (master rule); The Hundred by legal ball (ball_no_in_innings 1-25 / 26-75 / 76-100).",
       {"venue_id": "venues(venue_id)", "batter_id": "players(player_id)", "bowler_id": "players(player_id)",
        "non_striker_id": "players(player_id)"}, private=False)
def stg_ctx_deliveries(ctx):
    d = read_parquet(F_DELIV).drop(columns=["source_file", "licence"], errors="ignore")
    mv, mp = master_ids("venues", "venue_id"), master_ids("players", "player_id")
    d = d.rename(columns={"delivery_id": "ctx_delivery_id", "innings_id": "ctx_innings_id", "match_id": "ctx_match_id",
                          "competition_id": "ctx_competition_id"})
    d = _split(d, "venue_id", mv, _venue_master_map())                                # R01
    for c in ("batter_id", "bowler_id", "non_striker_id"):
        d = _split(d, c, mp)
    first = ["ctx_delivery_id", "ctx_innings_id", "ctx_match_id", "ctx_competition_id", "competition_code", "season",
             "venue_id", "ctx_venue_id", "over_no", "ball_in_over", "ball_seq", "ball_no_in_innings", "phase",
             "batter_id", "ctx_batter_id", "bowler_id", "ctx_bowler_id", "non_striker_id", "ctx_non_striker_id"]
    d = d[first + [c for c in d.columns if c not in first]]
    return clean_public(_src(d, "stg_context_deliveries.parquet"))


@stage("stg_ctx_wickets", [F_WKTS, M / "players.parquet", RULES], "one row per context-league dismissal",
       ["ctx_delivery_id", "wicket_no"],
       "Context-league wickets in the master wickets layout. player_out_id, fielder_id, fielder2_id = master player "
       "only (ctx_* keep the raw id).",
       {"player_out_id": "players(player_id)", "fielder_id": "players(player_id)",
        "fielder2_id": "players(player_id)"}, private=False)
def stg_ctx_wickets(ctx):
    d = read_parquet(F_WKTS).drop(columns=["source", "licence"], errors="ignore")
    mp = master_ids("players", "player_id")
    d = d.rename(columns={"delivery_id": "ctx_delivery_id"})
    d["ctx_delivery_id"] = as_int(d.ctx_delivery_id)
    d["wicket_no"] = as_int(d.wicket_no)
    for c in ("player_out_id", "fielder_id", "fielder2_id"):
        d = _split(d, c, mp)
    d["bowler_credited"] = d.bowler_credited.astype("boolean")
    d["fielder_is_substitute"] = as_bool(d.fielder_is_substitute)
    return clean_public(_src(d, "stg_context_wickets.parquet"))


@stage("stg_ctx_match_players", [F_MP, M / "players.parquet", RULES], "one row per player per context-league match (XI)",
       ["ctx_match_id", "ctx_player_id"],
       "Context-league playing XIs. player_id = master player only (ctx_player_id keeps the raw id).",
       {"player_id": "players(player_id)"}, private=False)
def stg_ctx_match_players(ctx):
    d = read_parquet(F_MP).drop(columns=["source", "licence"], errors="ignore")
    d = d.rename(columns={"match_id": "ctx_match_id", "team_id": "ctx_team_id"})
    d = _split(d, "player_id", master_ids("players", "player_id"))
    for c in ("ctx_match_id", "ctx_team_id", "list_order"):
        d[c] = as_int(d[c])
    d = d[["ctx_match_id", "ctx_player_id", "player_id", "ctx_team_id", "list_order", "competition_code", "retrieved_at"]]
    return clean_public(_src(d, "stg_context_match_players.parquet"))


# ====================================================================== league strength
@stage("stg_ctx_league_strength", [F_LS, F_COMP, M / "competitions.parquet", RULES],
       "competition x season_key x role x metric (season_key ALL = all seasons pooled)",
       ["competition_code", "season_key", "role", "metric"],
       "League-strength factor v0: ratio of bridge-player rates in a league to the reference (IPL + full-member "
       "T20I, season years y-1..y+1). A conversion factor, not a quality ranking. R04: use only rows with "
       "use_in_pipeline = true (false below 10 bridge players, no CI, and for all MCT and NPL rows); is_context = true "
       "for context leagues (ctx_competition_id), false for master leagues (competition_id). R05 (use-time, enforced "
       "by the app/agents): for a match on date D use a row only if data_period_end < D; never in a backtest of a "
       "date inside its data period. Economy is per 6 legal balls (Hundred too).",
       {}, private=False)
def stg_ctx_league_strength(ctx):
    d = read_csv(F_LS)
    _check_season_keys(d.season_key, "stg_ctx_league_strength")
    comp_ctx = read_csv(F_COMP).set_index("competition_code").competition_id
    comp_m = read_parquet(M / "competitions.parquet", columns=["competition_id", "short_name"]) \
        .set_index("short_name").competition_id
    is_ctx = d.is_context.astype(bool)
    use = (d.use_in_pipeline.astype(bool) & ~d.competition_code.isin(EXCLUDED_LEAGUES)
           & d.ci_low.notna() & d.ci_high.notna())                                   # R04
    reason = d.ignore_reason.astype("string")
    reason = reason.mask(~use & reason.isna() & d.competition_code.isin(EXCLUDED_LEAGUES), "league excluded (R04)")
    out = pd.DataFrame({
        "competition_code": d.competition_code, "season_key": d.season_key.astype("string"),
        "role": d.role, "metric": d.metric, "is_context": is_ctx.astype("boolean"),
        "ctx_competition_id": as_int(d.competition_code.map(comp_ctx).where(is_ctx)),
        "competition_id": as_int(d.competition_code.map(comp_m).where(~is_ctx)),
        "season_year": as_int(d.season_year), "unit": d["unit"],
        "ratio_weighted_median": d.ratio_weighted_median.astype("float64"),
        "ci_low": d.ci_low.astype("float64"), "ci_high": d.ci_high.astype("float64"),
        "pooled_ratio": d.pooled_ratio.astype("float64"),
        "n_bridge_players": as_int(d.n_bridge_players), "n_bridge_players_all": as_int(d.n_bridge_players_all),
        "n_excluded_zero_reference": as_int(d.n_excluded_zero_reference),
        "n_balls": as_int(d.n_balls), "n_ref_balls": as_int(d.n_ref_balls),
        "low_n": d.low_n.astype("boolean"), "use_in_pipeline": use.astype("boolean"), "ignore_reason": reason,
        "data_period_start": as_date(d.data_period_start), "data_period_end": as_date(d.data_period_end),
        "reference_period_end": as_date(d.reference_period_end),
        "method": d["method"], "retrieved_at": d.retrieved_at})
    assert out.competition_id.notna().sum() == (~is_ctx).sum() and out.ctx_competition_id.notna().sum() == is_ctx.sum()
    return clean_public(_src(out, "league_strength_v0.csv", "derived from Cricsheet (ODC-By 1.0) by the scout"))


# ====================================================================== field layer (project use only, R09)
FIELD_LIC = ("project use only (R09): derived from ESPNcricinfo-sourced ball locations (cricreadR), no open licence; "
             "Cricsheet ODC-By 1.0 for delivery rows")


@stage("stg_ctx_inferred_field_settings", [F_IFS, M / "teams.parquet", M / "players.parquet", RULES],
       "level x bowling team x captain x season_key x bowler kind x phase x hand x angle sector",
       ["field_setting_id"],
       "Inferred field (deep / ring share by angle sector) from master wagon points, 16 levels in 3 geometries "
       "(sector15_physical, zone8_physical, zone8_batter_frame). field_setting_id is a surrogate over the natural "
       "key (level, bowling_team_id, captain_id, season_key, bowler_kind, phase, batting_hand, angle_from_deg). "
       "implied_fielder = deep if share_deep >= 0.35, ring if share_ring >= 0.80, else unclear (always unclear below "
       "n = 30; v0 heuristics). Best levels: team_all_seasons_zone8_bf, team_last2_seasons_zone8_bf, "
       "team_captain_all_seasons_zone8_bf, league_wide_zone8_bf. Wagon data end in 2024 (+ IPL 2025 counts). "
       "PRIVATE (R09: project use only). R06 (use-time): use a row only if data_period_end < the match date; pooled "
       "levels (season_key empty) are priors for dates after data_period_end only; no backtest of earlier seasons.",
       {"bowling_team_id": "teams(team_id)", "captain_id": "players(player_id)"}, private=True)
def stg_ctx_inferred_field_settings(ctx):
    d = read_csv(F_IFS)
    _check_season_keys(d.season_key, "stg_ctx_inferred_field_settings")
    out = pd.DataFrame({
        "level": d.level, "geometry": d.geometry, "frame": d.frame,
        "bowling_team_id": only_master(d.bowling_team_id, master_ids("teams", "team_id")),
        "bowling_team": d.bowling_team,
        "captain_id": only_master(d.captain_id, master_ids("players", "player_id")),
        "season_key": d.season_key.astype("string"), "bowler_kind": d.bowler_kind, "phase": as_int(d.phase),
        "batting_hand": d.batting_hand, "angle_from_deg": d.angle_from_deg.astype("float64"),
        "angle_to_deg": d.angle_to_deg.astype("float64"), "positions_in_sector": d.positions_in_sector,
        "n_nonboundary_balls": as_int(d.n_nonboundary_balls),
        "n_balls_from_ipl2025_staged": as_int(d.n_balls_from_ipl2025_staged),
        "n_boundary_balls": as_int(d.n_boundary_balls), "n_deep": as_int(d.n_deep), "n_ring": as_int(d.n_ring)})
    for c in ("share_deep", "share_ring", "share_clear_deep", "share_clear_ring", "boundary_share_of_sector_balls",
              "median_radius_px", "league_share_deep", "share_deep_minus_league", "cut_px"):
        out[c] = d[c].astype("float64")
    out["implied_fielder"] = d.implied_fielder
    out["implied_reason"] = d.implied_reason
    out["min_n"] = as_int(d.min_n)
    out["data_period_start"] = as_date(d.data_period_start)
    out["data_period_end"] = as_date(d.data_period_end)
    out["retrieved_at"] = d.retrieved_at
    assert (out.bowling_team_id.isna() == d.bowling_team_id.isna()).all()          # every team id is master
    assert (out.captain_id.isna() == d.captain_id.isna()).all()                    # every captain id is master
    nat = ["level", "bowling_team_id", "captain_id", "season_key", "bowler_kind", "phase", "batting_hand",
           "angle_from_deg"]
    assert not out.duplicated(nat).any()
    out = out.sort_values(nat, na_position="first", kind="mergesort").reset_index(drop=True)
    out.insert(0, "field_setting_id", np.arange(1, len(out) + 1, dtype="int64"))
    lic = np.where(out.n_balls_from_ipl2025_staged.fillna(0) > 0,
                   FIELD_LIC + "; IPL 2025 counts from the t20bbb mirror (no licence, decision F2)", FIELD_LIC)
    out = _src(out, "field/inferred_field_settings.csv")
    out["licence"] = pd.Series(lic, dtype="string")
    return clean_public(out)


@stage("stg_ctx_catch_positions", [F_CATCH, M / "deliveries.parquet", M / "matches.parquet", M / "teams.parquet",
                                   M / "players.parquet", RULES],
       "one row per caught dismissal in master (caught, caught and bowled)", ["delivery_id"],
       "Caught wickets of master matches with fielder, phase, bowler kind, hand; wagon point, angle and depth where "
       "a wagon point exists; the position named in the rules-v1 commentary tag (label only) and its agreement with "
       "the angle bin. delivery_id is a master delivery id (all 69,162 checked against master deliveries). "
       "PRIVATE (R09: project use only). R09/P6: for the 504 IPL 2025 mirror catches (is_staged_ipl2025) the wagon, "
       "angle and radius columns are blank. R06 (use-time): data_period_end = match date; use only before the "
       "prediction date.",
       {"match_id": "matches(match_id)", "bowling_team_id": "teams(team_id)", "bowler_id": "players(player_id)",
        "batter_id": "players(player_id)", "fielder_id": "players(player_id)"}, private=True)
def stg_ctx_catch_positions(ctx):
    d = read_csv(F_CATCH)
    md = read_parquet(M / "deliveries.parquet", columns=["delivery_id", "match_id"])
    chk = d[["delivery_id", "match_id"]].merge(md, on="delivery_id", how="left", suffixes=("", "_m"))
    assert chk.match_id_m.notna().all() and (chk.match_id == chk.match_id_m).all(), "catch rows not in master"
    mp, mt = master_ids("players", "player_id"), master_ids("teams", "team_id")
    staged = d.is_staged_ipl2025.astype(bool)
    for c in STAGED_COORDS:                                                         # R09 / P6
        d[c] = d[c].astype("float64").mask(staged)
    out = pd.DataFrame({
        "delivery_id": as_int(d.delivery_id), "match_id": only_master(d.match_id, master_ids("matches", "match_id")),
        "kind": d.kind, "bowling_team_id": only_master(d.bowling_team_id, mt),
        "season_key": d.season_key.astype("string"), "phase": as_int(d.phase), "bowler_kind": d.bowler_kind,
        "batting_hand": d.batting_hand, "bowler_id": only_master(d.bowler_id, mp),
        "batter_id": only_master(d.batter_id, mp), "fielder_id": only_master(d.fielder_id, mp),
        "fielder_name": d.fielder_name, "fielder_is_keeper": as_bool(d.fielder_is_keeper),
        "fielder_is_bowler": as_bool(d.fielder_is_bowler), "has_wagon": d.has_wagon.astype("boolean"),
        "shot_type": d.shot_type})
    for c in STAGED_COORDS:
        out[c] = d[c]
    out["wagon_zone"] = as_int(out.wagon_zone)
    for c in ("position_from_angle", "depth_class_from_radius", "position_from_commentary", "commentary_source"):
        out[c] = d[c]
    out["agree_tag_vs_angle_bin"] = as_bool(d.agree_tag_vs_angle_bin)
    out["agree_tag_vs_angle_bin_within_1"] = as_bool(d.agree_tag_vs_angle_bin_within_1)
    out["is_staged_ipl2025"] = staged.astype("boolean")
    out["data_period_start"] = as_date(d.data_period_start)
    out["data_period_end"] = as_date(d.data_period_end)
    out["retrieved_at"] = d.retrieved_at
    _check_season_keys(out.season_key, "stg_ctx_catch_positions")
    assert out[STAGED_COORDS].loc[staged.values].isna().all().all()
    for c in ("match_id", "bowling_team_id", "bowler_id", "batter_id"):
        assert out[c].notna().all(), c
    out = _src(out, "field/catch_positions.csv")
    # per-row licence of the scout file, prefixed with the project-only rule
    out["licence"] = pd.Series("project use only (R09); " + d.licence.astype(str).values, dtype="string")
    return clean_public(out)
