"""s2 stages: upcoming fixtures, official team news and story facts, appointed officials, ICC pitch ratings,
captain/keeper inferred fill, style-gap player list.

Folders: phase2/out/scouts2/league_reports_teamnews/ (load rules LR1-LR13) and phase2/out/scouts2/local_fixes/.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..staging import stage
from .common import (S2, as_bool, as_date, as_int, clean_public, master_ids, only_master, read_csv, with_src)

LR = S2 / "league_reports_teamnews"
LF = S2 / "local_fixes"
LR_RULES = LR / "load_rules.csv"

F_FIX = LF / "fixtures_linked.csv"
F_FIX_SRC = LR / "upcoming_fixtures.csv"
F_FIX_VENUE = S2.parent / "ref" / "ref_fixture_venue_fix_20261205.csv"   # W-58: reviewed venue links (add-only)
F_NEWS = LR / "team_news.csv"
F_RET = LF / "team_news_return_dates.csv"
F_FACTS = LR / "match_story_facts.csv"
F_OFF = LR / "match_officials_appointed.csv"
F_ICC = LF / "icc_pitch_ratings_all.csv"
F_CAP = LF / "captain_keeper_free_fill.csv"
F_STYLE = LF / "style_gap_current_players.csv"

LIC_LEAGUE = ("Official league/franchise sites (iplt20.com, franchise, SA20, ILT20, PSL, ICC, cricket.com.au): "
              "private use, facts in own words only, no page text redistributed")
LIC_FIX = "public fixture facts from official league sites; no licence stated; schedule facts only"
LIC_ICC = "ICC match-referee ratings (icc-cricket.com, no licence): private use, ratings only"
LIC_OWN = "Own derived numbers from master (Cricsheet, ODC-By) and scout rules"

COMP = {"T20I": 1, "SMAT": 3, "BBL": 4, "SA20": 9}   # ILT20 has no master competition


def _s(s):
    return s.astype("string").replace("", pd.NA)


def _ts(s):
    return pd.to_datetime(s, errors="coerce", utc=True, format="mixed").dt.strftime("%Y-%m-%dT%H:%M:%SZ").astype("string")


# ------------------------------------------------------------------ fixtures
@stage("ref_fixtures", [F_FIX, F_FIX_SRC, LR_RULES, F_FIX_VENUE],
       "one row per upcoming men's fixture or placeholder slot (23 Nov 2026 to 31 Mar 2027)", ["fixture_id"],
       "Upcoming fixtures from local_fixes/fixtures_linked.csv (better links than upcoming_fixtures.csv: it adds 27 "
       "ILT20 context team ids, venue review and 3 renamed T20I venues; the two files hold the same 138 rows in the "
       "same order, so row_type and the 14 missing source_url come from upcoming_fixtures.csv). LR8 flag: "
       "row_type = placeholder marks 22 slot rows with no teams (is_placeholder); filter row_type = match for real "
       "fixtures. LR9: ILT20 clubs are in ctx_team1_ids / ctx_team2_ids (context team ids, no FK); team1_id and "
       "team2_id are master ids only. LR10: venue_id is a master id or null (rejected source ids 200, 81, 49 "
       "removed); venue_name keeps the source name for new-venue work. LR11: the 4 Super Smash rows of unknown "
       "gender are not loaded. ILT20 has no master competition (competition_id null; league holds the name).",
       {"competition_id": "competitions(competition_id)", "team1_id": "teams(team_id)", "team2_id": "teams(team_id)",
        "venue_id": "venues(venue_id)"}, private=False, layer="ref")
def ref_fixtures(ctx):
    f = read_csv(F_FIX)
    s = read_csv(F_FIX_SRC)
    assert len(f) == len(s) and (f["date"].values == s["date"].values).all() \
        and (f["team1_name"].fillna("").values == s["team1_name"].fillna("").values).all()
    tids, vids = master_ids("teams", "team_id"), master_ids("venues", "venue_id")
    ph = s["row_type"].fillna("").str.startswith("placeholder")
    fu, su = f["source_url"].fillna(""), s["source_url"].fillna("")
    url = fu.where(fu != "", su)
    out = pd.DataFrame({
        "fixture_id": np.arange(1, len(f) + 1, dtype="int64"),
        "league": _s(f["league"]),
        "competition_id": as_int(f["league"].map(COMP)),
        "season_key": _s(f["season_key"]),
        "match_date": as_date(f["date"]),
        "local_start_time": _s(f["local_start_time"]),
        "match_no": _s(f["match_no"]),
        "stage": _s(f["stage"]),
        "row_type": pd.Series(np.where(ph, "placeholder", "match"), index=f.index).astype("string"),
        "is_placeholder": ph.astype("boolean"),
        "team1_name": _s(f["team1_name"]),
        "team2_name": _s(f["team2_name"]),
        "team1_id": only_master(f["master_team1_id"], tids),
        "team2_id": only_master(f["master_team2_id"], tids),
        "ctx_team1_ids": _s(f["ctx_team1_ids"]),
        "ctx_team2_ids": _s(f["ctx_team2_ids"]),
        "ctx_team1_group": _s(f["ctx_team1_group"]),
        "ctx_team2_group": _s(f["ctx_team2_group"]),
        "team_link_confidence": _s(f["team_link_confidence"]),
        "match_confidence": _s(f["match_confidence"]),
        "venue_name": _s(f["venue_name"]),
        "venue_id": only_master(f["master_venue_id"], vids),
        "venue_link_confidence": _s(f["venue_link_confidence"]),
        "venue_link_note": _s(f["venue_link_note"]),
        "source_url": _s(url),
    })
    if F_FIX_VENUE.exists():   # W-58: a reviewed link wins for that one fixture (league, date, both teams)
        fx = read_csv(F_FIX_VENUE)
        for r in fx.itertuples(index=False):
            hit = ((out["league"] == r.league) & (out["match_date"].astype(str).str[:10] == str(r.match_date))
                   & (out["team1_name"] == r.team1_name) & (out["team2_name"] == r.team2_name))
            assert int(hit.sum()) == 1 and int(r.venue_id) in vids, f"W-58 fix row matches {int(hit.sum())} fixtures"
            out.loc[hit, "venue_id"] = int(r.venue_id)
            out.loc[hit, "venue_link_confidence"] = r.venue_link_confidence
            out.loc[hit, "venue_link_note"] = r.venue_link_note
    return with_src(clean_public(out),
                    "scouts2/local_fixes/fixtures_linked.csv + league_reports_teamnews/upcoming_fixtures.csv", LIC_FIX)


# ------------------------------------------------------------------ team news
@stage("stg_team_news", [F_NEWS, F_RET, LR_RULES], "one row per player status item on an official page", ["news_id"],
       "Player status items (injured, ruled_out, rested, dropped, replacement_in/out, available, captain_change) from "
       "league and franchise pages, own-word detail, no quotes. LR4 filter: rows with dup_primary = false dropped "
       "(same news from two sources); dup_group kept. LR5 flag: use_status = false when multi_status_flag is true and "
       "the row is not hand-read (use player, status and date only). LR6 flag: team_id_certain = true only when "
       "team_player_check = seen or hand-read; team_id is a master id or null. LR7: expected_return dropped (empty); "
       "candidate return dates joined from local_fixes/team_news_return_dates.csv as derived_return_date, "
       "return_phrase_kind, return_confidence (low confidence, mostly). Use-time: published_at is a UTC timestamp; "
       "use a row for a match only when it is published before the match start.",
       {"player_id": "players(player_id)", "team_id": "teams(team_id)"}, private=True)
def stg_team_news(ctx):
    n = read_csv(F_NEWS)
    n = n[n["dup_primary"].astype("string").fillna("").str.lower() != "false"].copy()
    r = read_csv(F_RET).rename(columns={"phrase_kind": "return_phrase_kind", "confidence": "return_confidence"})
    r = r[["news_id", "derived_return_date", "return_phrase_kind", "return_confidence"]]
    n = n.merge(r, on="news_id", how="left")
    hand = n["extraction"].fillna("") == "hand-read"
    tids, pids = master_ids("teams", "team_id"), master_ids("players", "player_id")
    tid = only_master(n["team_id"], tids)
    multi = n["multi_status_flag"].astype("string").fillna("").str.lower().eq("true")
    out = pd.DataFrame({
        "news_id": as_int(n["news_id"]),
        "published_date": as_date(n["published_date"]),
        "published_at": _ts(n["published_at"]),
        "league": _s(n["league"]),
        "format": _s(n["format"]),
        "player_id": only_master(n["player_id"], pids),
        "player_name": _s(n["player_name"]),
        "team_id": tid,
        "team_player_check": _s(n["team_player_check"]),
        "team_id_certain": (tid.notna() & ((n["team_player_check"].fillna("") == "seen") | hand)).astype("boolean"),
        "team_note": _s(n["team_note"]),
        "status": _s(n["status"]),
        "detail": _s(n["detail"]),
        "multi_status_flag": multi.astype("boolean"),
        "use_status": (~multi | hand).astype("boolean"),
        "is_hand_read": hand.astype("boolean"),
        "dup_group": _s(n["dup_group"]),
        "dup_primary": as_bool(n["dup_primary"].astype("string")),
        "derived_return_date": as_date(n["derived_return_date"]),
        "return_phrase_kind": _s(n["return_phrase_kind"]),
        "return_confidence": _s(n["return_confidence"]),
        "source_url": _s(n["source_url"]),
    })
    return with_src(clean_public(out),
                    "scouts2/league_reports_teamnews/team_news.csv + local_fixes/team_news_return_dates.csv", LIC_LEAGUE)


# ------------------------------------------------------------------ match story facts
LR1_TYPES = {"impact_player_choice", "key_over_bowler", "player_of_match_reason", "toss_reason"}


@stage("stg_match_story_facts_official", [F_FACTS, LR_RULES],
       "one row per own-word fact from an official league or franchise report or preview", ["fact_id"],
       "Facts (toss reasons, pitch and dew remarks, team changes, Impact Player, ...) in own words; quote column "
       "dropped. LR1 flag: use_main = true for review = hand-read, or rule-structured rows of type "
       "impact_player_choice, key_over_bowler, player_of_match_reason, toss_reason; other rule rows are weak labels. "
       "LR2 flag: pre_match_cut = any_later_match (no match_id: use published_at as the cut), before_match_day "
       "(published before the match day), own_match_check_published_at (match day: pre-match only for its own "
       "match_id and only if published_at is before the match start; use-time check); null when usable_pre_match is "
       "false. LR3 flag: is_primary_fact = false for the repeat fact from a second report of one match (match_id, "
       "fact_type, player_id; only rows with match_id). match_id is a master id or null; player_ids and team_ids keep "
       "the full ; lists, player_id and team_id hold the single value when there is one master id.",
       {"match_id": "matches(match_id)", "player_id": "players(player_id)", "team_id": "teams(team_id)"}, private=True)
def stg_match_story_facts_official(ctx):
    d = read_csv(F_FACTS)
    mids, tids, pids = master_ids("matches", "match_id"), master_ids("teams", "team_id"), master_ids("players", "player_id")

    def single(c):
        return d[c].where(~d[c].fillna("").str.contains(";"))

    review = d["review"].fillna("")
    ft = d["fact_type"].fillna("")
    use_main = (review == "hand-read") | ((review == "rule-structured") & ft.isin(LR1_TYPES))
    usable = as_bool(d["usable_pre_match"]).fillna(False).astype(bool)
    basis = d["pre_basis"].fillna("")
    mid_blank = d["match_id"].isna() | (d["match_id"].astype("string").fillna("") == "")
    cut = pd.Series(pd.NA, index=d.index, dtype="string")
    cut[usable & mid_blank] = "any_later_match"
    cut[usable & ~mid_blank & basis.str.startswith("published before")] = "before_match_day"
    cut[usable & ~mid_blank & basis.str.startswith("published on the match day")] = "own_match_check_published_at"
    k = (as_int(d["match_id"]).astype("string").fillna("") + "|" + ft + "|"
         + d["player_id"].astype("string").fillna(""))
    order = pd.to_numeric(d["fact_id"]).argsort(kind="stable")
    dup = pd.Series(False, index=d.index)
    dup.iloc[order] = k.iloc[order].duplicated().values
    prim = ~(dup & ~mid_blank)
    out = pd.DataFrame({
        "fact_id": as_int(d["fact_id"]),
        "doc_id": _s(d["doc_id"]),
        "published_date": as_date(d["published_date"]),
        "published_at": _ts(d["published_at"]),
        "match_id": only_master(d["match_id"], mids),
        "fact_type": _s(d["fact_type"]),
        "fact": _s(d["fact"]),
        "team_id": only_master(single("team_id"), tids),
        "team_ids": _s(d["team_id"]),
        "player_id": only_master(single("player_id"), pids),
        "player_ids": _s(d["player_id"]),
        "format": _s(d["format"]),
        "review": _s(d["review"]),
        "use_main": use_main.astype("boolean"),
        "usable_pre_match": usable.astype("boolean"),
        "pre_basis": _s(d["pre_basis"]),
        "pre_match_cut": cut,
        "is_primary_fact": prim.astype("boolean"),
        "source_url": _s(d["source_url"]),
    })
    return with_src(clean_public(out), "scouts2/league_reports_teamnews/match_story_facts.csv", LIC_LEAGUE)


# ------------------------------------------------------------------ officials
@stage("stg_match_officials_appointed", [F_OFF, LR_RULES], "one row per league match with appointed officials",
       ["official_id"],
       "Appointed umpires and referee from league releases and previews (ILT20, SA20, PSL). LR13 filter: one row "
       "per (league, match_id) for rows with a match_id (latest published_date wins); unlinked rows (blank match_id) "
       "are kept. match_id is a master id or null (PSL and ILT20 are not in master).",
       {"match_id": "matches(match_id)"}, private=True)
def stg_match_officials_appointed(ctx):
    d = read_csv(F_OFF)
    d = d.sort_values("published_date", ascending=False, kind="stable")
    has = d["match_id"].notna() & (d["match_id"].astype("string").fillna("") != "")
    d = d[~(has & d.duplicated(["league", "match_id"]))].sort_index().reset_index(drop=True)
    mids = master_ids("matches", "match_id")
    out = pd.DataFrame({
        "official_id": np.arange(1, len(d) + 1, dtype="int64"),
        "league": _s(d["league"]),
        "match_date": as_date(d["date"]),
        "teams": _s(d["teams"]),
        "venue": _s(d["venue"]),
        "match_id": only_master(d["match_id"], mids),
        "on_field_umpires": _s(d["on_field_umpires"]),
        "tv_umpire": _s(d["tv_umpire"]),
        "fourth_umpire": _s(d["fourth_umpire"]),
        "reserve_umpire": _s(d["reserve_umpire"]),
        "referee": _s(d["referee"]),
        "format": _s(d["format"]),
        "published_date": as_date(d["published_date"]),
        "link_note": _s(d["link_note"]),
        "source_url": _s(d["source_url"]),
    })
    return with_src(clean_public(out), "scouts2/league_reports_teamnews/match_officials_appointed.csv", LIC_LEAGUE)


# ------------------------------------------------------------------ ICC pitch ratings
@stage("stg_icc_pitch_ratings", [F_ICC], "one row per ICC-rated international match (2019-2026, deduplicated)",
       ["rating_id"],
       "ICC match-referee pitch and outfield ratings (men and women; T20I, ODI, Test, U19). venue_id only for high or "
       "medium venue links (low links are name-overlap guesses, kept in venue_id_guess without FK); match_id only for "
       "high or medium match links (men's T20I; Test, ODI and women's rows have no master match). is_women marks "
       "women's rows.",
       {"match_id": "matches(match_id)", "venue_id": "venues(venue_id)"}, private=True)
def stg_icc_pitch_ratings(ctx):
    d = read_csv(F_ICC)
    mids, vids = master_ids("matches", "match_id"), master_ids("venues", "venue_id")
    vok = d["venue_link_confidence"].isin(["high", "medium"])
    mok = d["match_link_confidence"].isin(["high", "medium"])
    vid = only_master(d["master_venue_id"], vids)
    out = pd.DataFrame({
        "rating_id": np.arange(1, len(d) + 1, dtype="int64"),
        "match_date": as_date(d["date"]),
        "format": _s(d["format"]),
        "is_women": as_bool(d["is_women"]),
        "series": _s(d["series"]),
        "match_name": _s(d["match_name"]),
        "team1_code": _s(d["code1"]),
        "team2_code": _s(d["code2"]),
        "venue_name": _s(d["venue"]),
        "pitch_rating": _s(d["pitch_rating"]),
        "outfield_rating": _s(d["outfield_rating"]),
        "venue_id": vid.where(vok).astype("Int64"),
        "venue_id_guess": vid.where(~vok).astype("Int64"),
        "venue_link_confidence": _s(d["venue_link_confidence"]),
        "match_id": only_master(d["master_match_id"], mids).where(mok).astype("Int64"),
        "match_link_confidence": _s(d["match_link_confidence"]),
        "rating_conflict": as_bool(d["rating_conflict"]),
    })
    return with_src(clean_public(out), "scouts2/local_fixes/icc_pitch_ratings_all.csv", LIC_ICC)


# ------------------------------------------------------------------ captain / keeper fill
@stage("stg_captain_keeper_fill", [F_CAP], "one row per match, team side and role (captain or keeper) inferred",
       ["match_id", "team_id", "role"],
       "Inferred captain or keeper for team sides that master has no captain for (nearest known match of the same "
       "team and competition, season captain tables, team_news captain_change). NOT ground truth: merge medium rows "
       "only and mark them inferred; low rows are weaker; conflict = true has another candidate in alt_player_ids.",
       {"match_id": "matches(match_id)", "team_id": "teams(team_id)", "player_id": "players(player_id)",
        "competition_id": "competitions(competition_id)"}, private=True)
def stg_captain_keeper_fill(ctx):
    d = read_csv(F_CAP)
    out = pd.DataFrame({
        "match_id": only_master(d["match_id"], master_ids("matches", "match_id")),
        "team_id": only_master(d["team_id"], master_ids("teams", "team_id")),
        "role": _s(d["role"]),
        "player_id": only_master(d["player_id"], master_ids("players", "player_id")),
        "confidence": _s(d["confidence"]),
        "n_sources": as_int(d["n_sources"]),
        "sources": _s(d["sources"]),
        "evidence": _s(d["evidence"]),
        "alt_player_ids": _s(d["alt_player_ids"]),
        "conflict": as_bool(d["conflict"]),
        "match_date": as_date(d["match_date"]),
        "competition_id": only_master(d["competition_id"], master_ids("competitions", "competition_id")),
        "season_key": _s(d["season_key"]),
    })
    return with_src(clean_public(out), "scouts2/local_fixes/captain_keeper_free_fill.csv", LIC_OWN)


# ------------------------------------------------------------------ style gap
@stage("ref_style_gap_players", [F_STYLE], "one row per current player missing batting hand or bowling style",
       ["player_id"],
       "Players with legal balls in 2025-26 and no known batting hand or bowling style (profile queue for the admin "
       "data-health page). balls_needed = balls faced if hand missing + balls bowled if style missing; f25, f26, b25, "
       "b26 are balls faced and bowled by year.",
       {"player_id": "players(player_id)"}, private=False, layer="ref")
def ref_style_gap_players(ctx):
    d = read_csv(F_STYLE)
    out = pd.DataFrame({
        "player_id": only_master(d["player_id"], master_ids("players", "player_id")),
        "priority": as_int(d["priority"]),
        "cricinfo_id": as_int(d["cricinfo_id"]),
        "full_name": _s(d["full_name"]),
        "fields_needed": _s(d["fields_needed"]),
        "need_hand": as_bool(d["need_hand"]),
        "need_style": as_bool(d["need_style"]),
        "balls_needed": as_int(d["balls_needed"]),
        "balls_total_2025_26": as_int(d["balls_total_2025_26"]),
        "balls_faced": as_int(d["balls_faced"]),
        "balls_bowled": as_int(d["balls_bowled"]),
        "f25": as_int(d["f25"]), "f26": as_int(d["f26"]), "b25": as_int(d["b25"]), "b26": as_int(d["b26"]),
        "espn_player_queue_status": _s(d["espn_player_queue_status"]),
    })
    return with_src(clean_public(out), "scouts2/local_fixes/style_gap_current_players.csv", LIC_OWN)
