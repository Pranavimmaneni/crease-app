"""Mart layer: feature tables for the app use cases. Numbers and flags only (no ESPN text).

Conventions
- Super overs are excluded from every mart.
- phase: 0 = whole innings, 1 = powerplay (overs 1-6), 2 = middle (7-15), 3 = death (16-20).
- Formulas (glossary_ontology.csv): balls faced = wides == 0; bowler runs = runs_batter + wides + noballs;
  legal balls = is_legal; strike rate = 100 * runs / balls faced; economy = 6 * bowler runs / legal balls;
  bowler wickets = wickets.bowler_credited. Batting outs exclude 'retired hurt' and 'retired not out'.
- Group seasons by season_key.
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from . import config as C
from .util import Context, log, safe_div, spec

NOT_OUT_KINDS = ["retired hurt", "retired not out"]

spec("mart_batter_phase", "mart", "batter x competition x season_key x phase (0 = all)",
     ["player_id", "competition_id", "season_key", "phase"], "core_ball; wickets; core_player_match",
     "Batting by competition-season and phase: innings, runs, balls, outs, 4s, 6s, dots, strike rate, average, "
     "boundary %, dot %; phase 0 adds not-outs, 50s, 100s, ducks and high score.",
     {"player_id": "players(player_id)", "competition_id": "competitions(competition_id)"})
spec("mart_bowler_phase", "mart", "bowler x competition x season_key x phase (0 = all)",
     ["player_id", "competition_id", "season_key", "phase"], "core_ball",
     "Bowling by competition-season and phase: legal balls, runs, wickets, dots, 4s/6s conceded, wides, "
     "no-balls, economy, average, strike rate, dot %, boundary % conceded; phase 0 adds 3w/4w hauls and best.",
     {"player_id": "players(player_id)", "competition_id": "competitions(competition_id)"})
spec("mart_player_career", "mart", "player x competition x season_key", ["player_id", "competition_id", "season_key"],
     "mart_batter_phase; mart_bowler_phase; core_player_match",
     "One line per player-season (phase 0 batting and bowling side by side, matches and teams).",
     {"player_id": "players(player_id)", "competition_id": "competitions(competition_id)"})
spec("mart_player_dismissals", "mart", "player x competition x season_key x role x kind",
     ["player_id", "competition_id", "season_key", "role", "kind"], "wickets; core_ball",
     "Dismissal types: how a batter got out (role batter) and how a bowler took wickets (role bowler, credited only).",
     {"player_id": "players(player_id)", "competition_id": "competitions(competition_id)"})
spec("mart_player_form", "mart", "player x match (XI)", ["player_id", "match_id"], "core_player_match",
     "Pre-match form windows across all master T20 competitions, using only matches on earlier dates (no "
     "leakage): last 5/10 batting innings, last 10 bowling matches, last 365 days.",
     {"player_id": "players(player_id)", "match_id": "matches(match_id)"})
spec("mart_player_form_current", "mart", "player", ["player_id"], "core_player_match",
     "Current form as of the last match in the data (same windows as mart_player_form, all matches included).",
     {"player_id": "players(player_id)"})
spec("mart_matchup_style_phase", "mart", "batter x competition x season_key x phase x bowl_kind",
     ["batter_id", "competition_id", "season_key", "phase", "bowl_kind"], "core_ball",
     "Batter against bowler types (right/left-arm pace, off-spin, leg-spin, left-arm orthodox, left-arm "
     "wrist-spin) by phase; pace_or_spin and arm columns allow roll-ups.",
     {"batter_id": "players(player_id)", "competition_id": "competitions(competition_id)"})
spec("mart_matchup_style_venue", "mart", "batter x venue x bowler pace_or_spin",
     ["batter_id", "venue_id", "pace_or_spin"], "core_ball", "Batter against pace and spin at each venue (all seasons).",
     {"batter_id": "players(player_id)", "venue_id": "venues(venue_id)"})
spec("mart_bowler_vs_hand", "mart", "bowler x competition x season_key x phase x batter_hand",
     ["bowler_id", "competition_id", "season_key", "phase", "batter_hand"], "core_ball",
     "Bowler against right- and left-hand batters by phase.",
     {"bowler_id": "players(player_id)", "competition_id": "competitions(competition_id)"})
spec("mart_batter_vs_bowler", "mart", "batter x bowler (all competitions and seasons)", ["batter_id", "bowler_id"],
     "core_ball", "Head-to-head: balls, runs, dismissals (bowler-credited), dots, 4s, 6s, first and last meeting.",
     {"batter_id": "players(player_id)", "bowler_id": "players(player_id)"})
spec("mart_wagon", "mart", "batter x season_key x wagon_zone", ["batter_id", "competition_id", "season_key", "wagon_zone"],
     "ball_locations; core_ball", "Runs and balls per wagon-wheel zone (measured balls only).",
     {"batter_id": "players(player_id)"})
spec("mart_pitch_map", "mart", "bowler x season_key x pitch_line x pitch_length",
     ["bowler_id", "competition_id", "season_key", "pitch_line", "pitch_length"], "ball_locations; core_ball",
     "Balls, runs and wickets per line and length (measured balls only).", {"bowler_id": "players(player_id)"})
spec("mart_venue_summary", "mart", "venue x competition x season_key", ["venue_id", "competition_id", "season_key"],
     "core_match_context; core_match_weather; core_innings_summary; core_ball",
     "Venue-season profile: par first-innings score (median, full non-DLS innings), phase pars, toss and chase "
     "win %, pace vs spin wickets and economy, sixes per match, dew effect.",
     {"venue_id": "venues(venue_id)", "competition_id": "competitions(competition_id)"})
spec("mart_venue_profile", "mart", "venue (all competitions; all-time and since 2023)", ["venue_id"],
     "mart_venue_summary inputs; core_venue",
     "All-time and recent venue profile with boundary size, coordinates, night share and dew effect.",
     {"venue_id": "venues(venue_id)"})
spec("mart_venue_par_phase", "mart", "venue x competition x season_key x innings_no x phase",
     ["venue_id", "competition_id", "season_key", "innings_no", "phase"], "core_innings_summary; core_match_context",
     "Runs and wickets per phase and innings at a venue (non-DLS matches with a result).",
     {"venue_id": "venues(venue_id)", "competition_id": "competitions(competition_id)"})
spec("mart_toss_chase_venue", "mart", "venue x competition x season_key x day_night",
     ["venue_id", "competition_id", "season_key", "day_night"], "core_match_context",
     "Toss decisions and toss/chase win rates split by day, day/night and night matches.",
     {"venue_id": "venues(venue_id)", "competition_id": "competitions(competition_id)"})
spec("mart_dew_match", "mart", "match", ["match_id"], "core_match_context; core_match_weather; core_innings_summary",
     "Per-match dew feature: dew gap at the start and over the 2nd innings, dew-likely flag, day/night and the "
     "chase result and run rates.", {"match_id": "matches(match_id)"})
spec("mart_team_season", "mart", "team (canonical) x competition x season_key",
     ["team_id", "competition_id", "season_key"],
     "core_player_match; core_player; core_match_context; core_ball; stg_ipl_squads",
     "Team strategy per season: results, toss, players used, overseas use, left-handers, spin/pace share, "
     "Impact Player use, captains and keepers used, average XI age, squad size (IPL).",
     {"team_id": "teams(team_id)", "competition_id": "competitions(competition_id)"})
spec("mart_team_phase", "mart", "team (canonical) x competition x season_key x phase x side",
     ["team_id", "competition_id", "season_key", "phase", "side"], "core_ball; wickets",
     "Team batting and bowling by phase: run rate, wickets, boundary %, dot %.",
     {"team_id": "teams(team_id)", "competition_id": "competitions(competition_id)"})
spec("mart_auction_player_2027", "mart", "player relevant to the IPL 2027 auction", ["player_id"],
     "stg_ipl_capped_status_2027; stg_auction2027_*; stg_auction_pool_2027; stg_ipl_auction_sales; "
     "stg_ipl_salary_by_season; mart_player_form_current; stg_context_player_form; stg_player_workload_12m; core_player",
     "Auction features: 2027 status (retained/released/pool), age at the auction, role, styles, overseas and "
     "capped status, price history, recent T20 form in master leagues and in context leagues, workload.",
     {"player_id": "players(player_id)"}, private=True)
spec("mart_auction_team_2027", "mart", "IPL team (2027)", ["team"], "stg_auction2027_purse; stg_team_needs_2027",
     "Purse left, slots, overseas slots and squad needs per IPL team for 2027.", private=True)
spec("mart_ipl_price_history", "mart", "player x IPL season x kind", ["player_id", "season", "kind", "team_id"],
     "stg_ipl_auction_sales; stg_ipl_retentions", "IPL auction prices and retention salaries in crore per season.",
     {"player_id": "players(player_id)", "team_id": "teams(team_id)"}, private=True)
spec("mart_coverage", "mart", "competition x season_key x layer", ["competition_id", "season_key", "layer"],
     "all layers", "Data health: coverage per competition-season for each data layer (numerator, denominator, %).",
     {"competition_id": "competitions(competition_id)"})


# ============================================================================= helpers
def _dt(df, col="match_date"):
    """Copy with a datetime64 column '_dt' (string min/max in groupby is very slow)."""
    return df.assign(_dt=pd.to_datetime(df[col]))


def _ds(s):
    return pd.to_datetime(s).dt.strftime("%Y-%m-%d").astype("string")


def _b(s) -> np.ndarray:
    """Nullable boolean Series -> numpy bool (NA = False)."""
    return pd.Series(s).astype("boolean").fillna(False).to_numpy(dtype=bool)


def _balls(ctx):
    b = ctx.get("core_ball")
    return b[~b.is_super_over]


def _outs(ctx, b):
    w = ctx.get("wickets")
    w = w[~w.kind.isin(NOT_OUT_KINDS)]
    return w.merge(b[["delivery_id", "match_id", "innings_id", "competition_id", "season_key", "phase", "venue_id",
                      "bowler_id", "batter_id", "bowl_kind", "bowler_pace_or_spin", "batter_hand",
                      "batting_team_id"]],
                   on="delivery_id")


def _with_phase0(df, keys, aggs, extra=None):
    """Group by keys + phase and by keys only (phase 0)."""
    a = df.groupby(keys + ["phase"], observed=True).agg(**aggs).reset_index()
    z = df.groupby(keys, observed=True).agg(**aggs).reset_index()
    z["phase"] = 0
    return pd.concat([z, a], ignore_index=True)


def _bat_rates(d):
    d["strike_rate"] = safe_div(d.runs, d.balls, 100).round(2)
    d["average"] = safe_div(d.runs, d.outs).round(2)
    d["boundary_pct"] = safe_div(d.fours + d.sixes, d.balls, 100).round(2)
    d["dot_pct"] = safe_div(d.dots, d.balls, 100).round(2)
    d["balls_per_boundary"] = safe_div(d.balls, d.fours + d.sixes).round(2)
    return d


def _bowl_rates(d):
    d["economy"] = safe_div(d.runs, d.balls, 6).round(2)
    d["average"] = safe_div(d.runs, d.wickets).round(2)
    d["strike_rate"] = safe_div(d.balls, d.wickets).round(2)
    d["dot_pct"] = safe_div(d.dots, d.balls, 100).round(2)
    d["boundary_pct"] = safe_div(d.fours + d.sixes, d.balls, 100).round(2)
    return d


# ============================================================================= player marts
def build_mart_batter_phase(ctx):
    b = _balls(ctx)
    o = _outs(ctx, b)
    keys = ["batter_id", "competition_id", "season_key"]
    aggs = dict(innings=("innings_id", "nunique"), runs=("runs_batter", "sum"), balls=("is_ball_faced", "sum"),
                fours=("is_four", "sum"), sixes=("is_six", "sum"), dots=("is_batter_dot", "sum"))
    d = _with_phase0(b, keys, aggs)
    ok = ["player_out_id", "competition_id", "season_key"]
    outs = pd.concat([o.groupby(ok).size().rename("outs").reset_index().assign(phase=0),
                      o.groupby(ok + ["phase"]).size().rename("outs").reset_index()])
    outs = outs.rename(columns={"player_out_id": "batter_id"})
    d = d.merge(outs, on=keys + ["phase"], how="outer")
    for c in ["innings", "runs", "balls", "fours", "sixes", "dots", "outs"]:
        d[c] = d[c].fillna(0).astype("int64")
    # phase 0 innings and milestones from player-match lines (includes run out without facing)
    pm = ctx.get("core_player_match")
    pmb = pm[pm.batted].copy()
    pmb["_no"] = pmb.bat_out == 0
    pmb["_50"] = (pmb.bat_runs >= 50) & (pmb.bat_runs < 100)
    pmb["_100"] = pmb.bat_runs >= 100
    g = pmb.groupby(["player_id", "competition_id", "season_key"]).agg(
        inn0=("match_id", "count"), not_outs=("_no", "sum"), fifties=("_50", "sum"), hundreds=("_100", "sum"),
        high_score=("bat_runs", "max")).reset_index()
    ducks = pmb[(pmb.bat_runs == 0) & (pmb.bat_out == 1)].groupby(["player_id", "competition_id", "season_key"]).size() \
        .rename("ducks").reset_index()
    g = g.merge(ducks, on=["player_id", "competition_id", "season_key"], how="left").rename(columns={"player_id": "batter_id"})
    g["phase"] = 0
    d = d.merge(g, on=keys + ["phase"], how="left")
    d.loc[d.phase == 0, "innings"] = d.loc[d.phase == 0, "inn0"].fillna(d.loc[d.phase == 0, "innings"])
    d = d.drop(columns=["inn0"]).rename(columns={"batter_id": "player_id"})
    for c in ["not_outs", "fifties", "hundreds", "high_score", "ducks"]:
        d[c] = d[c].astype("Int64")
    d.loc[d.phase == 0, "ducks"] = d.loc[d.phase == 0, "ducks"].fillna(0)
    d["innings"] = d.innings.astype("int64")
    d = _bat_rates(d)
    ctx.put("mart_batter_phase", d.sort_values(["player_id", "competition_id", "season_key", "phase"]))


def build_mart_bowler_phase(ctx):
    b = _balls(ctx)
    keys = ["bowler_id", "competition_id", "season_key"]
    b = b.assign(is_wide=b.wides > 0, is_noball=b.noballs > 0)
    aggs = dict(innings=("innings_id", "nunique"), balls=("is_legal", "sum"), runs=("bowler_runs", "sum"),
                wickets=("bowler_wickets", "sum"), dots=("is_bowler_dot", "sum"), fours=("is_four", "sum"),
                sixes=("is_six", "sum"), wides=("is_wide", "sum"), noballs=("is_noball", "sum"))
    d = _with_phase0(b, keys, aggs)
    pm = ctx.get("core_player_match")
    pmb = pm[pm.bowled].copy()
    pmb["fig"] = pmb.bowl_wkts * 1000 - pmb.bowl_runs
    best = pmb.sort_values("fig", ascending=False).drop_duplicates(["player_id", "competition_id", "season_key"])
    best = best[["player_id", "competition_id", "season_key", "bowl_wkts", "bowl_runs"]] \
        .rename(columns={"bowl_wkts": "best_wickets", "bowl_runs": "best_runs"})
    pmb["_3w"] = pmb.bowl_wkts == 3
    pmb["_4w"] = pmb.bowl_wkts >= 4
    hauls = pmb.groupby(["player_id", "competition_id", "season_key"]).agg(
        three_w=("_3w", "sum"), four_w_plus=("_4w", "sum")) \
        .reset_index().merge(best, on=["player_id", "competition_id", "season_key"]).rename(columns={"player_id": "bowler_id"})
    hauls["phase"] = 0
    d = d.merge(hauls, on=keys + ["phase"], how="left").rename(columns={"bowler_id": "player_id"})
    for c in ["three_w", "four_w_plus", "best_wickets", "best_runs"]:
        d[c] = d[c].astype("Int64")
    d["overs"] = (d.balls // 6) + (d.balls % 6) / 10.0
    d = _bowl_rates(d)
    ctx.put("mart_bowler_phase", d.sort_values(["player_id", "competition_id", "season_key", "phase"]))


def build_mart_player_career(ctx):
    bat = ctx.get("mart_batter_phase")
    bowl = ctx.get("mart_bowler_phase")
    pm = ctx.get("core_player_match")
    keys = ["player_id", "competition_id", "season_key"]
    base = _dt(pm).groupby(keys).agg(matches=("match_id", "count"), teams=("team_id", "nunique"),
                                     first_match_date=("_dt", "min"), last_match_date=("_dt", "max")).reset_index()
    base["first_match_date"] = _ds(base.first_match_date)
    base["last_match_date"] = _ds(base.last_match_date)
    b0 = bat[bat.phase == 0][keys + ["innings", "runs", "balls", "outs", "not_outs", "fours", "sixes", "fifties",
                                     "hundreds", "high_score", "strike_rate", "average"]]
    b0 = b0.rename(columns={c: f"bat_{c}" for c in b0.columns if c not in keys})
    w0 = bowl[bowl.phase == 0][keys + ["innings", "balls", "runs", "wickets", "economy", "average", "strike_rate",
                                       "best_wickets", "best_runs"]]
    w0 = w0.rename(columns={c: f"bowl_{c}" for c in w0.columns if c not in keys})
    d = base.merge(b0, on=keys, how="left").merge(w0, on=keys, how="left")
    ctx.put("mart_player_career", d)


def build_mart_player_dismissals(ctx):
    b = _balls(ctx)
    o = _outs(ctx, b)
    a = o.groupby(["player_out_id", "competition_id", "season_key", "kind"]).size().rename("n").reset_index() \
        .rename(columns={"player_out_id": "player_id"}).assign(role="batter")
    c = o[o.bowler_credited].groupby(["bowler_id", "competition_id", "season_key", "kind"]).size().rename("n") \
        .reset_index().rename(columns={"bowler_id": "player_id"}).assign(role="bowler")
    d = pd.concat([a, c], ignore_index=True)
    d["share_pct"] = (d.n / d.groupby(["player_id", "competition_id", "season_key", "role"]).n.transform("sum") * 100).round(2)
    ctx.put("mart_player_dismissals", d[["player_id", "competition_id", "season_key", "role", "kind", "n", "share_pct"]])


# ----------------------------------------------------------------------------- form windows
FORM_COLS = ["bat_runs", "bat_balls", "bat_out", "bowl_balls", "bowl_runs", "bowl_wkts"]


def _form_features(hist: pd.DataFrame, query: pd.DataFrame) -> pd.DataFrame:
    """For each query row (player_id, day) aggregate history rows of that player with day < query day.

    hist: player_id, day, batted, bowled, FORM_COLS, sorted by player_id, day.
    """
    BIG = 1_000_000
    h = hist.sort_values(["player_id", "day", "match_id"]).reset_index(drop=True)
    hk = h.player_id.to_numpy(np.int64) * BIG + h.day.to_numpy(np.int64)
    qp = query.player_id.to_numpy(np.int64)
    qk = qp * BIG + query.day.to_numpy(np.int64)
    out = pd.DataFrame(index=query.index)

    def window_sums(mask, cols, n_last=None, days=None, prefix=""):
        hh = h[mask].reset_index(drop=True)
        keys = hh.player_id.to_numpy(np.int64) * BIG + hh.day.to_numpy(np.int64)
        end = np.searchsorted(keys, qk, side="left")             # rows with same player and earlier day end here
        pstart = np.searchsorted(keys, qp * BIG, side="left")
        if n_last is not None:
            start = np.maximum(end - n_last, pstart)
        else:
            start = np.maximum(np.searchsorted(keys, qk - days, side="left"), pstart)
        out[f"{prefix}n"] = end - start
        for c in cols:
            cs = np.concatenate([[0], np.cumsum(hh[c].to_numpy(np.int64))])
            out[f"{prefix}{c}"] = cs[end] - cs[start]
        last = np.where(end > start, end - 1, -1)
        return last, hh

    for n in C.FORM_INNINGS_WINDOWS:
        window_sums(h.batted.to_numpy(), ["bat_runs", "bat_balls", "bat_out"], n_last=n, prefix=f"bat_last{n}_")
    window_sums(h.bowled.to_numpy(), ["bowl_balls", "bowl_runs", "bowl_wkts"], n_last=10, prefix="bowl_last10_")
    last, hh = window_sums(np.ones(len(h), bool), FORM_COLS, days=C.FORM_DAYS_WINDOW, prefix="d365_")
    # last prior match date (any window)
    allk = hk
    end = np.searchsorted(allk, qk, side="left")
    pstart = np.searchsorted(allk, qp * BIG, side="left")
    has = end > pstart
    lastday = np.where(has, h.day.to_numpy()[np.maximum(end - 1, 0)], -1)
    out["prior_matches"] = end - pstart
    out["window_end_day"] = lastday
    return out


def _finish_form(f: pd.DataFrame) -> pd.DataFrame:
    for n in C.FORM_INNINGS_WINDOWS:
        p = f"bat_last{n}_"
        f = f.rename(columns={f"{p}n": f"{p}innings", f"{p}bat_runs": f"{p}runs", f"{p}bat_balls": f"{p}balls",
                              f"{p}bat_out": f"{p}outs"})
        f[f"{p}sr"] = safe_div(f[f"{p}runs"], f[f"{p}balls"], 100).round(2)
        f[f"{p}avg"] = safe_div(f[f"{p}runs"], f[f"{p}outs"]).round(2)
    p = "bowl_last10_"
    f = f.rename(columns={f"{p}n": f"{p}matches", f"{p}bowl_balls": f"{p}balls", f"{p}bowl_runs": f"{p}runs",
                          f"{p}bowl_wkts": f"{p}wkts"})
    f[f"{p}econ"] = safe_div(f[f"{p}runs"], f[f"{p}balls"], 6).round(2)
    f = f.rename(columns={"d365_n": "d365_matches"})
    f["d365_bat_sr"] = safe_div(f.d365_bat_runs, f.d365_bat_balls, 100).round(2)
    f["d365_bowl_econ"] = safe_div(f.d365_bowl_runs, f.d365_bowl_balls, 6).round(2)
    epoch = pd.Timestamp("1970-01-01")
    f["window_end_date"] = pd.Series(
        np.where(f.window_end_day >= 0, (epoch + pd.to_timedelta(f.window_end_day.clip(lower=0), unit="D")).dt.strftime("%Y-%m-%d"), None),
        index=f.index).astype("string")
    return f.drop(columns=["window_end_day"])


def _day(s):
    return (pd.to_datetime(s) - pd.Timestamp("1970-01-01")).dt.days.astype("int64")


def build_mart_player_form(ctx):
    pm = ctx.get("core_player_match")
    h = pm[["player_id", "match_id", "match_date", "batted", "bowled"] + FORM_COLS].copy()
    h["day"] = _day(h.match_date)
    q = pm[["player_id", "match_id", "match_date", "competition_id", "season_key", "team_id"]].copy()
    q["day"] = _day(q.match_date)
    f = _form_features(h, q)
    d = pd.concat([q.drop(columns=["day"]), f], axis=1)
    d = _finish_form(d)
    d["days_since_last_match"] = (pd.to_datetime(d.match_date) - pd.to_datetime(d.window_end_date)).dt.days.astype("Int64")
    ctx.put("mart_player_form", d)
    # current snapshot: query day = day after the last match in the data
    asof = h.day.max() + 1
    q2 = pd.DataFrame({"player_id": np.sort(h.player_id.unique())})
    q2["day"] = asof
    f2 = _finish_form(pd.concat([q2, _form_features(h, q2)], axis=1)).drop(columns=["day"])
    f2["as_of_date"] = (pd.Timestamp("1970-01-01") + pd.Timedelta(days=int(asof))).strftime("%Y-%m-%d")
    f2 = f2.rename(columns={"window_end_date": "last_match_date"})
    ctx.put("mart_player_form_current", f2)


# ----------------------------------------------------------------------------- matchups
def _matchup_aggs():
    return dict(balls=("is_ball_faced", "sum"), runs=("runs_batter", "sum"), dots=("is_batter_dot", "sum"),
                fours=("is_four", "sum"), sixes=("is_six", "sum"))


def _credited_outs(b, o, keys_b, keys_o):
    oc = o[o.bowler_credited & (o.player_out_id == o.batter_id)]
    return oc.groupby(keys_o, observed=True).size().rename("outs")


def build_mart_matchups(ctx):
    b = _balls(ctx)
    o = _outs(ctx, b)
    oc = o[o.bowler_credited & (o.player_out_id == o.batter_id)]
    # batter x bowl_kind x phase
    keys = ["batter_id", "competition_id", "season_key", "bowl_kind"]
    d = _with_phase0(b, keys, _matchup_aggs())
    outs = pd.concat([oc.groupby(keys).size().rename("outs").reset_index().assign(phase=0),
                      oc.groupby(keys + ["phase"]).size().rename("outs").reset_index()])
    d = d.merge(outs, on=keys + ["phase"], how="left")
    d["outs"] = d.outs.fillna(0).astype("int64")
    kind_attr = {"right-arm pace": ("pace", "right"), "left-arm pace": ("pace", "left"),
                 "off-spin": ("spin", "right"), "leg-spin": ("spin", "right"),
                 "left-arm orthodox": ("spin", "left"), "left-arm wrist-spin": ("spin", "left")}
    d["pace_or_spin"] = d.bowl_kind.map(lambda k: kind_attr.get(k, ("unknown", None))[0]).astype("string")
    d["arm"] = d.bowl_kind.map(lambda k: kind_attr.get(k, (None, None))[1]).astype("string")
    d = _bat_rates(d)
    ctx.put("mart_matchup_style_phase", d)
    # batter x venue x pace/spin
    b2 = b.assign(pace_or_spin=b.bowler_pace_or_spin.fillna("unknown"))
    keys = ["batter_id", "venue_id", "pace_or_spin"]
    v = b2.groupby(keys).agg(**_matchup_aggs(), matches=("match_id", "nunique")).reset_index()
    oc2 = oc.assign(pace_or_spin=oc.bowler_pace_or_spin.fillna("unknown"))
    v = v.merge(oc2.groupby(keys).size().rename("outs").reset_index(), on=keys, how="left")
    v["outs"] = v.outs.fillna(0).astype("int64")
    ctx.put("mart_matchup_style_venue", _bat_rates(v))
    # bowler x batter hand x phase
    b3 = b.assign(batter_hand=b.batter_hand.fillna("unknown"))
    keys = ["bowler_id", "competition_id", "season_key", "batter_hand"]
    aggs = dict(balls=("is_legal", "sum"), runs=("bowler_runs", "sum"), wickets=("bowler_wickets", "sum"),
                dots=("is_bowler_dot", "sum"), fours=("is_four", "sum"), sixes=("is_six", "sum"))
    h = _with_phase0(b3, keys, aggs)
    ctx.put("mart_bowler_vs_hand", _bowl_rates(h))
    # head to head
    keys = ["batter_id", "bowler_id"]
    hh = _dt(b).groupby(keys).agg(**_matchup_aggs(), matches=("match_id", "nunique"), first_date=("_dt", "min"),
                                  last_date=("_dt", "max")).reset_index()
    hh["first_date"] = _ds(hh.first_date)
    hh["last_date"] = _ds(hh.last_date)
    hh = hh.merge(oc.groupby(keys).size().rename("outs").reset_index(), on=keys, how="left")
    hh["outs"] = hh.outs.fillna(0).astype("int64")
    ctx.put("mart_batter_vs_bowler", _bat_rates(hh))


def build_mart_ball_locations(ctx):
    b = _balls(ctx)
    bl = ctx.get("ball_locations")
    x = bl.merge(b[["delivery_id", "batter_id", "bowler_id", "competition_id", "season_key", "runs_batter",
                    "is_ball_faced", "is_legal", "bowler_runs", "bowler_wickets", "is_four", "is_six"]], on="delivery_id")
    wz = x[x.wagon_zone.notna() & (x.wagon_zone > 0)]
    w = wz.groupby(["batter_id", "competition_id", "season_key", "wagon_zone"]).agg(
        balls=("is_ball_faced", "sum"), runs=("runs_batter", "sum"), fours=("is_four", "sum"),
        sixes=("is_six", "sum")).reset_index()
    w["wagon_zone"] = w.wagon_zone.astype("int64")
    w["run_share_pct"] = (w.runs / w.groupby(["batter_id", "competition_id", "season_key"]).runs.transform("sum")
                          .replace(0, np.nan) * 100).round(2)
    ctx.put("mart_wagon", w)
    pl = x[x.pitch_line.notna() & x.pitch_length.notna()]
    p = pl.groupby(["bowler_id", "competition_id", "season_key", "pitch_line", "pitch_length"]).agg(
        balls=("is_legal", "sum"), runs=("bowler_runs", "sum"), wickets=("bowler_wickets", "sum")).reset_index()
    p["economy"] = safe_div(p.runs, p.balls, 6).round(2)
    ctx.put("mart_pitch_map", p)


spec("mart_batter_line_length", "mart", "batter x competition x season_key x pitch_line x pitch_length",
     ["batter_id", "competition_id", "season_key", "pitch_line", "pitch_length"], "ball_locations; core_ball",
     "Batter by line and length (measured balls only): balls, runs, dismissals, dots, boundaries, false-shot %.",
     {"batter_id": "players(player_id)", "competition_id": "competitions(competition_id)"})
spec("mart_wagon_by_kind", "mart", "batter x bowl_kind x wagon_zone (all seasons)", ["batter_id", "bowl_kind", "wagon_zone"],
     "ball_locations; core_ball", "Scoring zones per bowler type, for field plans (measured balls only).",
     {"batter_id": "players(player_id)"})
spec("mart_bowler_length_mix", "mart", "bowler x competition x season_key x phase x pitch_length",
     ["bowler_id", "competition_id", "season_key", "phase", "pitch_length"], "ball_locations; core_ball",
     "Length mix by phase: share of measured balls, economy and wickets per length.",
     {"bowler_id": "players(player_id)", "competition_id": "competitions(competition_id)"})
spec("mart_team_likely_xi", "mart", "team (canonical) x competition x player (latest season_key)",
     ["team_id", "competition_id", "player_id"], "core_player_match; core_player; match_players",
     "Usual XI from the team's last 5 matches in its latest season: appearances, usual list position, role.",
     {"team_id": "teams(team_id)", "player_id": "players(player_id)",
      "competition_id": "competitions(competition_id)"})


def build_mart_game_plan(ctx):
    b = _balls(ctx)
    bl = ctx.get("ball_locations")
    o = _outs(ctx, b)
    oc = set(o[o.bowler_credited & (o.player_out_id == o.batter_id)].delivery_id)
    x = bl[["delivery_id", "pitch_line", "pitch_length", "shot_control", "wagon_zone"]].merge(
        b[["delivery_id", "batter_id", "bowler_id", "competition_id", "season_key", "phase", "bowl_kind",
           "runs_batter", "is_ball_faced", "is_batter_dot", "is_four", "is_six", "is_legal", "bowler_runs",
           "bowler_wickets"]], on="delivery_id")
    x["out"] = x.delivery_id.isin(oc)
    x["false_shot"] = x.shot_control.eq(2).fillna(False).astype(bool)
    x["control_known"] = x.shot_control.notna()
    ll = x[x.pitch_line.notna() & x.pitch_length.notna()]
    keys = ["batter_id", "competition_id", "season_key", "pitch_line", "pitch_length"]
    d = ll.groupby(keys).agg(balls=("is_ball_faced", "sum"), runs=("runs_batter", "sum"), outs=("out", "sum"),
                             dots=("is_batter_dot", "sum"), fours=("is_four", "sum"), sixes=("is_six", "sum"),
                             false_shots=("false_shot", "sum"), control_known=("control_known", "sum")).reset_index()
    d["false_shot_pct"] = safe_div(d.false_shots, d.control_known, 100).round(2)
    ctx.put("mart_batter_line_length", _bat_rates(d))
    wz = x[x.wagon_zone.notna() & (x.wagon_zone > 0)]
    keys = ["batter_id", "bowl_kind", "wagon_zone"]
    w = wz.groupby(keys).agg(balls=("is_ball_faced", "sum"), runs=("runs_batter", "sum"), fours=("is_four", "sum"),
                             sixes=("is_six", "sum")).reset_index()
    w["wagon_zone"] = w.wagon_zone.astype("int64")
    w["run_share_pct"] = (w.runs / w.groupby(["batter_id", "bowl_kind"]).runs.transform("sum").replace(0, np.nan)
                          * 100).round(2)
    ctx.put("mart_wagon_by_kind", w)
    lx = x[x.pitch_length.notna()]
    keys = ["bowler_id", "competition_id", "season_key", "pitch_length"]
    aggs = dict(balls=("is_legal", "sum"), runs=("bowler_runs", "sum"), wickets=("bowler_wickets", "sum"))
    m = _with_phase0(lx, keys, aggs)
    m["share_pct"] = (m.balls / m.groupby(["bowler_id", "competition_id", "season_key", "phase"]).balls
                      .transform("sum").replace(0, np.nan) * 100).round(2)
    m["economy"] = safe_div(m.runs, m.balls, 6).round(2)
    ctx.put("mart_bowler_length_mix", m)
    # likely XI: last 5 matches of each team in its latest season per competition
    pm = ctx.get("core_player_match")
    teams = ctx.get("teams").set_index("team_id")
    cp = ctx.get("core_player").set_index("player_id")
    y = pm.copy()
    y["team_id"] = y.team_id.map(teams.canonical_team_id).astype("int64")
    last_season = y.groupby(["team_id", "competition_id"]).match_date.transform("max")
    y = y.merge(y[y.match_date == last_season][["team_id", "competition_id", "season_key"]].drop_duplicates(),
                on=["team_id", "competition_id", "season_key"])
    tm = y[["team_id", "competition_id", "match_id", "match_date"]].drop_duplicates() \
        .sort_values(["team_id", "competition_id", "match_date", "match_id"])
    tm["rank_from_last"] = tm.groupby(["team_id", "competition_id"]).cumcount(ascending=False)
    last5 = tm[tm.rank_from_last < 5]
    z = y.merge(last5[["team_id", "competition_id", "match_id"]], on=["team_id", "competition_id", "match_id"])
    out = z.groupby(["team_id", "competition_id", "season_key", "player_id"]).agg(
        appearances_last5=("match_id", "count"), usual_position=("list_order", "median"),
        last_played=("match_date", "max"), runs_last5=("bat_runs", "sum"), wkts_last5=("bowl_wkts", "sum"),
        balls_bowled_last5=("bowl_balls", "sum")).reset_index()
    out["matches_in_window"] = out.groupby(["team_id", "competition_id"]).appearances_last5.transform("max")
    out["playing_role"] = out.player_id.map(cp.playing_role).astype("string")
    out["bowl_kind"] = out.player_id.map(cp.bowl_kind).astype("string")
    out["batting_hand"] = out.player_id.map(cp.batting_hand).astype("string")
    out["team_name"] = out.team_id.map(teams.name).astype("string")
    out = out.sort_values(["team_id", "competition_id", "appearances_last5", "usual_position"],
                          ascending=[True, True, False, True])
    out["likely_xi_rank"] = out.groupby(["team_id", "competition_id"]).cumcount() + 1
    out["in_likely_xi"] = out.likely_xi_rank <= 11
    ctx.put("mart_team_likely_xi", out.reset_index(drop=True))


# ----------------------------------------------------------------------------- venues
def _match_frame(ctx):
    mc = ctx.get("core_match_context")
    wx = ctx.get("core_match_weather")[["match_id", "dew_gap_start_c", "dew_gap_inn2_mean_c", "dew_gap_inn2_min_c",
                                        "dew_likely_inn2", "temp_inn2_mean_c", "rh_inn2_mean_pct", "start_basis"]]
    b = _balls(ctx)
    ps = b.assign(ps=b.bowler_pace_or_spin.fillna("unknown"))
    g = ps.groupby(["match_id", "ps"]).agg(w=("bowler_wickets", "sum"), r=("bowler_runs", "sum"), n=("is_legal", "sum"))
    g = g.unstack("ps")
    f = mc.merge(wx, on="match_id", how="left")
    for k in ("pace", "spin"):
        for a, nm in (("w", "wkts"), ("r", "runs"), ("n", "balls")):
            col = (a, k)
            f[f"{k}_{nm}"] = f.match_id.map(g[col] if col in g.columns else pd.Series(dtype=float)).fillna(0)
    six = b.groupby("match_id").agg(sixes=("is_six", "sum"), fours=("is_four", "sum"))
    f["sixes"] = f.match_id.map(six.sixes).fillna(0)
    f["fours"] = f.match_id.map(six.fours).fillna(0)
    ins = ctx.get("core_innings_summary")
    i1 = ins[(ins.innings_no == 1) & ~ins.is_super_over].set_index("match_id")
    f["inn1_full"] = f.match_id.map(i1.full_innings).astype("boolean")
    for ph in ("pp", "mid", "death"):
        f[f"inn1_{ph}_runs"] = f.match_id.map(i1[f"{ph}_runs"])
    f["par_ok"] = (f.result != "no result") & ~f.is_dls & f.inn1_full.fillna(False)
    f["is_night"] = f.day_night.isin(["night", "day/night"])
    return f


def _venue_metrics(f: pd.DataFrame, keys: list) -> pd.DataFrame:
    f = f.copy()
    dec = f.chase_won.notna()
    f["_dec"] = dec
    f["_chase_won"] = f.chase_won.astype("float64")
    f["_toss_won"] = f.toss_winner_won.astype("float64")
    f["_toss_field"] = f.toss_decision.eq("field").astype("float64")
    f["_inn1_par"] = f.inn1_runs.astype("float64").where(f.par_ok)
    f["_inn2"] = f.inn2_runs.astype("float64").where(~f.is_dls & (f.result != "no result"))
    for ph in ("pp", "mid", "death"):
        f[f"_inn1_{ph}"] = f[f"inn1_{ph}_runs"].astype("float64").where(f.par_ok)
    f["_dew"] = f.dew_likely_inn2.astype("float64")
    f["_cw_dew"] = f._chase_won.where(f.dew_likely_inn2.fillna(False).astype(bool))
    f["_cw_nodew"] = f._chase_won.where(f.dew_likely_inn2.eq(False).fillna(False).astype(bool))
    f["_night"] = f.is_night.astype("float64").where(f.day_night.notna())
    g = f.groupby(keys)
    d = g.agg(matches=("match_id", "count"), results=("_dec", "sum"),
              avg_inn1_runs=("_inn1_par", "mean"), par_inn1_runs=("_inn1_par", "median"),
              par_matches=("_inn1_par", "count"), avg_inn2_runs=("_inn2", "mean"),
              par_pp_runs=("_inn1_pp", "mean"), par_mid_runs=("_inn1_mid", "mean"), par_death_runs=("_inn1_death", "mean"),
              chase_win_pct=("_chase_won", "mean"), toss_winner_win_pct=("_toss_won", "mean"),
              toss_field_pct=("_toss_field", "mean"),
              pace_wkts=("pace_wkts", "sum"), spin_wkts=("spin_wkts", "sum"), pace_runs=("pace_runs", "sum"),
              spin_runs=("spin_runs", "sum"), pace_balls=("pace_balls", "sum"), spin_balls=("spin_balls", "sum"),
              sixes=("sixes", "sum"), fours=("fours", "sum"),
              night_share=("_night", "mean"), dew_matches=("_dew", "sum"), weather_matches=("_dew", "count"),
              chase_win_pct_dew=("_cw_dew", "mean"), chase_matches_dew=("_cw_dew", "count"),
              chase_win_pct_no_dew=("_cw_nodew", "mean"), chase_matches_no_dew=("_cw_nodew", "count"),
              avg_dew_gap_inn2_c=("dew_gap_inn2_mean_c", "mean")).reset_index()
    for c in ["chase_win_pct", "toss_winner_win_pct", "toss_field_pct", "night_share", "chase_win_pct_dew",
              "chase_win_pct_no_dew"]:
        d[c] = (d[c] * 100).round(1)
    d["bat_first_win_pct"] = (100 - d.chase_win_pct).round(1)
    d["pace_wkt_share_pct"] = safe_div(d.pace_wkts, d.pace_wkts + d.spin_wkts, 100).round(1)
    d["pace_economy"] = safe_div(d.pace_runs, d.pace_balls, 6).round(2)
    d["spin_economy"] = safe_div(d.spin_runs, d.spin_balls, 6).round(2)
    d["sixes_per_match"] = safe_div(d.sixes, d.matches).round(2)
    d["dew_effect_pp"] = (d.chase_win_pct_dew - d.chase_win_pct_no_dew).round(1)
    for c in ["avg_inn1_runs", "par_inn1_runs", "avg_inn2_runs", "par_pp_runs", "par_mid_runs", "par_death_runs",
              "avg_dew_gap_inn2_c"]:
        d[c] = d[c].round(1)
    for c in ["pace_wkts", "spin_wkts", "pace_runs", "spin_runs", "pace_balls", "spin_balls", "sixes", "fours",
              "dew_matches", "weather_matches", "results"]:
        d[c] = d[c].astype("int64")
    return d


def build_mart_venues(ctx):
    f = _match_frame(ctx)
    ctx.put("mart_venue_summary", _venue_metrics(f, ["venue_id", "competition_id", "season_key"]))
    allt = _venue_metrics(f, ["venue_id"])
    rec = _venue_metrics(f[f.match_date >= "2023-01-01"], ["venue_id"])
    keep = ["venue_id", "matches", "par_inn1_runs", "avg_inn1_runs", "chase_win_pct", "toss_winner_win_pct",
            "pace_wkt_share_pct", "pace_economy", "spin_economy", "sixes_per_match", "chase_win_pct_dew",
            "chase_win_pct_no_dew", "dew_effect_pp"]
    rec = rec[keep].rename(columns={c: f"recent_{c}" for c in keep if c != "venue_id"})
    cv = ctx.get("core_venue")[["venue_id", "name", "city", "country", "latitude", "longitude", "coord_basis",
                                "elevation_m", "timezone", "boundary_straight_m", "boundary_square_m", "boundary_mean_m",
                                "boundary_basis", "osm_radial_mean_m", "capacity"]]
    prof = cv.merge(allt, on="venue_id", how="inner").merge(rec, on="venue_id", how="left")
    prof["recent_since"] = "2023-01-01"
    ctx.put("mart_venue_profile", prof)
    # phase pars
    ins = ctx.get("core_innings_summary")
    mc = ctx.get("core_match_context")[["match_id", "venue_id", "competition_id", "season_key", "result", "is_dls"]]
    x = ins[~ins.is_super_over & ins.innings_no.isin([1, 2])].merge(mc, on="match_id")
    x = x[(x.result != "no result") & ~x.is_dls]
    rows = []
    for ph, nm in ((1, "pp"), (2, "mid"), (3, "death")):
        y = x[["venue_id", "competition_id", "season_key", "innings_no", f"{nm}_runs", f"{nm}_wkts", f"{nm}_balls"]] \
            .rename(columns={f"{nm}_runs": "runs", f"{nm}_wkts": "wkts", f"{nm}_balls": "balls"})
        y = y[y.balls > 0]
        g = y.groupby(["venue_id", "competition_id", "season_key", "innings_no"]).agg(
            innings=("runs", "count"), avg_runs=("runs", "mean"), median_runs=("runs", "median"),
            avg_wkts=("wkts", "mean"), runs=("runs", "sum"), balls=("balls", "sum")).reset_index()
        g["phase"] = ph
        rows.append(g)
    p = pd.concat(rows, ignore_index=True)
    p["run_rate"] = safe_div(p.runs, p.balls, 6).round(2)
    p["avg_runs"] = p.avg_runs.round(1)
    p["avg_wkts"] = p.avg_wkts.round(2)
    ctx.put("mart_venue_par_phase", p.drop(columns=["runs", "balls"]))
    # toss / chase by day-night
    f2 = f.assign(day_night=f.day_night.fillna("unknown"))
    t = f2.assign(_cw=f2.chase_won.astype("float64"), _tw=f2.toss_winner_won.astype("float64"),
                  _tf=f2.toss_decision.eq("field").astype("float64"),
                  _bf_tw=(f2.toss_winner_id == f2.bat_first_team_id).astype("float64")) \
        .groupby(["venue_id", "competition_id", "season_key", "day_night"]).agg(
        matches=("match_id", "count"), results=("_cw", "count"), chase_wins=("_cw", "sum"),
        toss_winner_wins=("_tw", "sum"), toss_field=("_tf", "sum")).reset_index()
    t["chase_win_pct"] = safe_div(t.chase_wins, t.results, 100).round(1)
    t["toss_winner_win_pct"] = safe_div(t.toss_winner_wins, t.results, 100).round(1)
    t["toss_field_pct"] = safe_div(t.toss_field, t.matches, 100).round(1)
    for c in ["chase_wins", "toss_winner_wins", "toss_field"]:
        t[c] = t[c].astype("int64")
    ctx.put("mart_toss_chase_venue", t)
    # per-match dew feature
    dm = f[["match_id", "competition_id", "season_key", "venue_id", "match_date", "day_night", "start_hour_local",
            "start_basis", "dew_gap_start_c", "dew_gap_inn2_mean_c", "dew_gap_inn2_min_c", "dew_likely_inn2",
            "temp_inn2_mean_c", "rh_inn2_mean_pct", "toss_decision", "chase_won", "inn1_runs", "inn2_runs",
            "inn1_balls", "inn2_balls", "is_dls"]].copy()
    dm["inn1_run_rate"] = safe_div(dm.inn1_runs, dm.inn1_balls, 6).round(2)
    dm["inn2_run_rate"] = safe_div(dm.inn2_runs, dm.inn2_balls, 6).round(2)
    ctx.put("mart_dew_match", dm[dm.dew_gap_inn2_mean_c.notna()].reset_index(drop=True))


# ----------------------------------------------------------------------------- teams
def build_mart_teams(ctx):
    pm = ctx.get("core_player_match")
    cp = ctx.get("core_player").set_index("player_id")
    teams = ctx.get("teams").set_index("team_id")
    comps = ctx.get("competitions").set_index("competition_id").short_name
    x = pm.copy()
    x["team_id"] = x.team_id.map(teams.canonical_team_id).astype("int64")
    x["nationality"] = x.player_id.map(cp.nationality)
    home = x.competition_id.map(comps).map(C.LEAGUE_HOME)
    x["overseas"] = [bool(isinstance(h, set) and isinstance(n, str) and n not in h) for h, n in zip(home, x.nationality)]
    x["overseas_known"] = [bool(isinstance(h, set) and isinstance(n, str)) for h, n in zip(home, x.nationality)]
    x["lhb"] = _b(x.player_id.map(cp.batting_hand).eq("L"))
    ps = x.player_id.map(cp.pace_or_spin)
    st = x.player_id.map(cp.spin_type)
    x["spin_balls"] = np.where(_b(ps.eq("spin")), x.bowl_balls, 0)
    x["pace_balls"] = np.where(_b(ps.eq("pace")), x.bowl_balls, 0)
    x["wrist_balls"] = np.where(_b(st.eq("wrist")), x.bowl_balls, 0)
    dob = pd.to_datetime(x.player_id.map(cp.date_of_birth), errors="coerce")
    x["age"] = (pd.to_datetime(x.match_date) - dob).dt.days / 365.25
    x["ov_runs"] = np.where(x.overseas, x.bat_runs, 0)
    x["ov_balls_bowled"] = np.where(x.overseas, x.bowl_balls, 0)
    keys = ["team_id", "competition_id", "season_key"]
    g = x.groupby(keys).agg(matches=("match_id", "nunique"), players_used=("player_id", "nunique"),
                            overseas_appearances=("overseas", "sum"), lhb_appearances=("lhb", "sum"),
                            runs=("bat_runs", "sum"), ov_runs=("ov_runs", "sum"), balls_bowled=("bowl_balls", "sum"),
                            ov_balls_bowled=("ov_balls_bowled", "sum"), spin_balls=("spin_balls", "sum"),
                            pace_balls=("pace_balls", "sum"), wrist_balls=("wrist_balls", "sum"),
                            avg_age_xi=("age", "mean"), overseas_flag_known=("overseas_known", "mean")).reset_index()
    ovp = x[x.overseas].groupby(keys).player_id.nunique().rename("overseas_players_used")
    g = g.merge(ovp.reset_index(), on=keys, how="left")
    g["overseas_players_used"] = g.overseas_players_used.fillna(0).astype("int64")
    g["avg_overseas_in_xi"] = safe_div(g.overseas_appearances, g.matches).round(2)
    g["avg_lhb_in_xi"] = safe_div(g.lhb_appearances, g.matches).round(2)
    g["overseas_run_share_pct"] = safe_div(g.ov_runs, g.runs, 100).round(1)
    g["overseas_bowl_share_pct"] = safe_div(g.ov_balls_bowled, g.balls_bowled, 100).round(1)
    g["spin_ball_share_pct"] = safe_div(g.spin_balls, g.balls_bowled, 100).round(1)
    g["pace_ball_share_pct"] = safe_div(g.pace_balls, g.balls_bowled, 100).round(1)
    g["wrist_spin_ball_share_pct"] = safe_div(g.wrist_balls, g.balls_bowled, 100).round(1)
    g["avg_age_xi"] = g.avg_age_xi.round(1)
    g["overseas_flag_known_pct"] = (g.overseas_flag_known * 100).round(1)
    is_league = g.competition_id.map(comps).isin(list(C.LEAGUE_HOME))
    for c in ["overseas_appearances", "overseas_players_used", "avg_overseas_in_xi", "overseas_run_share_pct",
              "overseas_bowl_share_pct"]:
        g[c] = g[c].where(is_league)
    g = g.drop(columns=["ov_runs", "ov_balls_bowled", "overseas_flag_known"])
    # results, toss, Impact Player, captains, keepers from match context (per side)
    mc = ctx.get("core_match_context")
    rows = []
    for s, o in ((1, 2), (2, 1)):
        y = mc[["match_id", "competition_id", "season_key", f"team{s}_id", "toss_winner_id", "winner_id", "result",
                "bat_first_team_id", f"team{s}_impact_subs", f"team{s}_captain_id", f"team{s}_keeper_id",
                "impact_player_era"]].rename(columns={f"team{s}_id": "team_id", f"team{s}_impact_subs": "impact_subs",
                                                      f"team{s}_captain_id": "captain_id",
                                                      f"team{s}_keeper_id": "keeper_id"})
        rows.append(y)
    y = pd.concat(rows, ignore_index=True)
    y["team_id"] = y.team_id.map(teams.canonical_team_id).astype("int64")
    canon_w = y.winner_id.map(teams.canonical_team_id)
    canon_t = y.toss_winner_id.map(teams.canonical_team_id)
    canon_b = y.bat_first_team_id.map(teams.canonical_team_id)
    y["win"] = canon_w.eq(y.team_id)
    y["loss"] = y.result.eq("win") & canon_w.notna() & ~y.win
    y["no_result"] = y.result.eq("no result")
    y["tie"] = y.result.eq("tie")
    y["toss_won"] = canon_t.eq(y.team_id)
    y["batted_first"] = canon_b.eq(y.team_id)
    y["impact_match"] = y.impact_subs > 0
    r = y.groupby(keys).agg(wins=("win", "sum"), losses=("loss", "sum"), no_results=("no_result", "sum"),
                            ties=("tie", "sum"), tosses_won=("toss_won", "sum"), batted_first=("batted_first", "sum"),
                            impact_subs=("impact_subs", "sum"), matches_with_impact_sub=("impact_match", "sum"),
                            impact_era=("impact_player_era", "max"), captains_used=("captain_id", "nunique"),
                            keepers_used=("keeper_id", "nunique"), captain_known=("captain_id", "count")).reset_index()
    g = g.merge(r, on=keys, how="left")
    g["win_pct"] = safe_div(g.wins, g.wins + g.losses, 100).round(1)
    g["captains_used"] = g.captains_used.where(g.captain_known > 0)
    g["keepers_used"] = g.keepers_used.where(g.captain_known > 0)
    g = g.drop(columns=["captain_known"])
    # IPL squad size (non-playing members included)
    sq = ctx.get("stg_ipl_squads").dropna(subset=["team_id"])
    m = ctx.get("matches")
    ipl_id = int(ctx.get("competitions").set_index("short_name").competition_id["IPL"])
    yr = m[m.competition_id == ipl_id].assign(yr=pd.to_datetime(m.match_date).dt.year).groupby("yr").season_key.first()
    sq = sq.assign(team_id=sq.team_id.astype("int64").map(teams.canonical_team_id), season_key=sq.season.map(yr))
    sz = sq.dropna(subset=["season_key"]).groupby(["team_id", "season_key"]).agg(
        squad_size=("player_key", "nunique"), squad_overseas=("overseas", "sum")).reset_index()
    sz["competition_id"] = ipl_id
    g = g.merge(sz, on=keys, how="left")
    g["team_name"] = g.team_id.map(teams.name).astype("string")
    ctx.put("mart_team_season", g)
    # team phase (bat / bowl)
    b = _balls(ctx)
    b = b.assign(bat_team=b.batting_team_id.map(teams.canonical_team_id), bowl_team=b.bowling_team_id.map(teams.canonical_team_id),
                 bnd=b.is_four | b.is_six)
    out = []
    for side, col in (("bat", "bat_team"), ("bowl", "bowl_team")):
        aggs = dict(innings=("innings_id", "nunique"), runs=("runs_total", "sum"), legal_balls=("is_legal", "sum"),
                    wickets=("is_wicket", "sum"), boundaries=("bnd", "sum"), dots=("is_bowler_dot", "sum"))
        t = _with_phase0(b.rename(columns={col: "team_id"}), ["team_id", "competition_id", "season_key"], aggs)
        t["side"] = side
        out.append(t)
    t = pd.concat(out, ignore_index=True)
    t["run_rate"] = safe_div(t.runs, t.legal_balls, 6).round(2)
    t["boundary_pct"] = safe_div(t.boundaries, t.legal_balls, 100).round(2)
    t["dot_pct"] = safe_div(t.dots, t.legal_balls, 100).round(2)
    t["runs_per_innings"] = safe_div(t.runs, t.innings).round(1)
    t["wkts_per_innings"] = safe_div(t.wickets, t.innings).round(2)
    t["team_id"] = t.team_id.astype("int64")
    ctx.put("mart_team_phase", t)


# ----------------------------------------------------------------------------- auction
def build_mart_auction(ctx):
    cp = ctx.get("core_player").set_index("player_id")
    cs = ctx.get("stg_ipl_capped_status_2027")
    ret = ctx.get("stg_auction2027_retained").dropna(subset=["player_id"])
    rel_ = ctx.get("stg_auction2027_released").dropna(subset=["player_id"])
    pool = ctx.get("stg_auction_pool_2027").dropna(subset=["player_id"])
    sales = ctx.get("stg_ipl_auction_sales").dropna(subset=["player_id"])
    sal = ctx.get("stg_ipl_salary_by_season")
    form = ctx.get("mart_player_form_current").set_index("player_id")
    cf = ctx.get("stg_context_player_form").dropna(subset=["player_id"])
    wl = ctx.get("stg_player_workload_12m").set_index("player_id")
    pm = ctx.get("core_player_match")
    comps = ctx.get("competitions").set_index("short_name").competition_id
    ipl = int(comps["IPL"])
    recent_ipl = set(pm[(pm.competition_id == ipl) & (pm.match_date >= "2024-01-01")].player_id)
    # universe: the 2027 lists (retained, released, pool) plus players active in master T20s since 2024
    # who have an IPL link (capped-status list, a sale since 2018, or IPL matches since 2024)
    active = set(pm[pm.match_date >= "2024-01-01"].player_id)
    linked = set(cs.player_id.astype(int)) | set(sales[sales.season >= 2018].player_id.astype(int)) | recent_ipl
    uni = set(ret.player_id.astype(int)) | set(rel_.player_id.astype(int)) | set(pool.player_id.astype(int)) | \
        (linked & active)
    uni = sorted(p for p in uni if p in cp.index)
    d = pd.DataFrame({"player_id": uni})
    d["player_name"] = d.player_id.map(cp.full_name).astype("string")
    d["nationality"] = d.player_id.map(cp.nationality).astype("string")
    csi = cs.set_index("player_id")
    ind = d.player_id.map(csi.indian).astype("boolean")
    d["overseas"] = (~ind).where(ind.notna(), d.nationality.ne("India")).astype("boolean")
    d["capped_2027"] = d.player_id.map(csi.capped_2027).fillna("unknown").astype("string")
    d["bcci_central_contract"] = d.player_id.map(csi.bcci_central_contract).astype("boolean")
    dob = pd.to_datetime(d.player_id.map(cp.date_of_birth), errors="coerce")
    d["age_at_auction"] = ((pd.Timestamp(C.AUCTION_DATE) - dob).dt.days / 365.25).round(1)
    for c in ["playing_role", "batting_hand", "bowl_kind", "pace_or_spin"]:
        d[c] = d.player_id.map(cp[c]).astype("string")
    # 2027 status
    rti = ret.drop_duplicates("player_id").set_index("player_id")
    rli = rel_.drop_duplicates("player_id").set_index("player_id")
    pli = pool.drop_duplicates("player_id").set_index("player_id")
    status = np.where(d.player_id.isin(rti.index), "retained",
                      np.where(d.player_id.isin(rli.index), "released",
                               np.where(d.player_id.isin(pli.index), "pool_candidate", "other")))
    d["status_2027"] = pd.array(status, dtype="string")
    d["team_2027"] = d.player_id.map(rti.team).fillna(d.player_id.map(rli.team)).astype("string")
    d["retained_salary_cr"] = d.player_id.map(rti.salary_cr)
    d["released_salary_cr"] = d.player_id.map(rli.salary_cr)
    d["traded_in_2027"] = d.player_id.map(rti.traded_in).astype("boolean")
    d["withdrawal_ban_flag"] = d.player_id.map(pli.withdrawal_ban_flag).astype("boolean")
    d["pool_reason"] = d.player_id.map(pli.pool_reason).astype("string")
    # price history
    s = sales.copy()
    s["player_id"] = s.player_id.astype("int64")
    s = s.sort_values(["player_id", "season"])
    sg = s.groupby("player_id").agg(auction_sales=("season", "count"), first_sale_season=("season", "min"),
                                    last_sale_season=("season", "max"), max_price_cr=("price_cr_best", "max"))
    last = s.drop_duplicates("player_id", keep="last").set_index("player_id")
    for c in sg.columns:
        d[c] = d.player_id.map(sg[c])
    d["last_sale_price_cr"] = d.player_id.map(last.price_cr_best)
    d["auction_sales"] = d.auction_sales.fillna(0).astype("int64")
    for c in ["first_sale_season", "last_sale_season"]:
        d[c] = d[c].astype("Int64")
    sl = sal.dropna(subset=["player_id"]).sort_values("season")
    sl = sl.assign(fee_cr=sl.fee_lakh / 100)
    lsl = sl.drop_duplicates("player_id", keep="last").set_index("player_id")
    d["last_ipl_salary_season"] = d.player_id.map(lsl.season).astype("Int64")
    d["last_ipl_salary_cr"] = d.player_id.map(lsl.fee_cr)
    # IPL experience in master
    ip = _dt(pm[pm.competition_id == ipl]).groupby("player_id").agg(ipl_matches=("match_id", "count"),
                                                                    ipl_last_match=("_dt", "max"))
    ip["ipl_last_match"] = _ds(ip.ipl_last_match)
    ip2 = pm[(pm.competition_id == ipl) & (pm.match_date >= "2024-01-01")].groupby("player_id").size()
    d["ipl_matches"] = d.player_id.map(ip.ipl_matches).fillna(0).astype("int64")
    d["ipl_matches_2024_26"] = d.player_id.map(ip2).fillna(0).astype("int64")
    d["ipl_last_match_date"] = d.player_id.map(ip.ipl_last_match).astype("string")
    # recent T20 form (master leagues)
    for c in ["d365_matches", "d365_bat_runs", "d365_bat_balls", "d365_bat_out", "d365_bat_sr", "d365_bowl_balls",
              "d365_bowl_runs", "d365_bowl_wkts", "d365_bowl_econ", "bat_last10_runs", "bat_last10_sr",
              "bowl_last10_wkts", "bowl_last10_econ", "last_match_date"]:
        d[f"form_{c}"] = d.player_id.map(form[c]) if c in form.columns else np.nan
    # last 24 months, master leagues, by competition (T20I and franchise leagues)
    rec = pm[pm.match_date >= "2024-12-01"]
    r = rec.groupby("player_id").agg(t20_matches_24m=("match_id", "count"), t20_comps_24m=("competition_id", "nunique"),
                                     t20_runs_24m=("bat_runs", "sum"), t20_balls_24m=("bat_balls", "sum"),
                                     t20_wkts_24m=("bowl_wkts", "sum"), t20_bowl_balls_24m=("bowl_balls", "sum"),
                                     t20_bowl_runs_24m=("bowl_runs", "sum"))
    for c in r.columns:
        d[c] = d.player_id.map(r[c]).fillna(0).astype("int64")
    d["t20_sr_24m"] = safe_div(d.t20_runs_24m, d.t20_balls_24m, 100).round(2)
    d["t20_econ_24m"] = safe_div(d.t20_bowl_runs_24m, d.t20_bowl_balls_24m, 6).round(2)
    # context leagues (2024-2026, not in master)
    cg = cf.assign(player_id=cf.player_id.astype("int64")).groupby("player_id").agg(
        ctx_leagues=("league", "nunique"), ctx_matches=("matches", "sum"), ctx_runs=("runs", "sum"),
        ctx_balls=("balls", "sum"), ctx_wkts=("wickets", "sum"), ctx_bowl_balls=("balls_bowled", "sum"),
        ctx_bowl_runs=("runs_conceded", "sum"))
    for c in cg.columns:
        d[c] = d.player_id.map(cg[c]).fillna(0).astype("int64")
    d["ctx_sr"] = safe_div(d.ctx_runs, d.ctx_balls, 100).round(2)
    d["ctx_econ"] = safe_div(d.ctx_bowl_runs, d.ctx_bowl_balls, 6).round(2)
    # workload
    for c in ["matches_12m", "allfmt_matches_12m", "matches_3m"]:
        d[f"workload_{c}"] = d.player_id.map(wl[c]).astype("Int64")
    ctx.put("mart_auction_player_2027", d)
    # teams
    pu = ctx.get("stg_auction2027_purse").drop(columns=["source", "licence"])
    tn = ctx.get("stg_team_needs_2027").drop(columns=["source", "licence", "team_name", "purse_left_cr", "slots_left",
                                                       "overseas_slots_left"], errors="ignore")
    ctx.put("mart_auction_team_2027", pu.merge(tn, on="team", how="left"))
    # price history
    a = sales[["player_id", "season", "team_id", "price_cr_best"]].rename(columns={"price_cr_best": "amount_cr"})
    a["kind"] = "auction_sale"
    r2 = ctx.get("stg_ipl_retentions").dropna(subset=["player_id"])
    r2 = r2.assign(amount_cr=r2.price_lakh / 100, kind="retention:" + r2.status.fillna("unknown"))[
        ["player_id", "season", "team_id", "amount_cr", "kind"]]
    ph = pd.concat([a, r2], ignore_index=True)
    ph["team_id"] = ph.team_id.fillna(-1).astype("int64")
    ph["player_id"] = ph.player_id.astype("int64")
    ph["season"] = ph.season.astype("int64")
    ph = ph.sort_values("amount_cr", ascending=False).drop_duplicates(["player_id", "season", "kind", "team_id"])
    ph["team_id"] = ph.team_id.replace(-1, pd.NA).astype("Int64")
    ctx.put("mart_ipl_price_history", ph.sort_values(["player_id", "season"]).reset_index(drop=True))


# ----------------------------------------------------------------------------- data health
def build_mart_coverage(ctx):
    m = ctx.get("matches")[["match_id", "competition_id", "season_key", "venue_id"]]
    mc = ctx.get("core_match_context").set_index("match_id")
    rows = []

    def add(layer, unit, frame, covered_col):
        g = frame.groupby(["competition_id", "season_key"]).agg(denominator=(covered_col, "size"),
                                                                numerator=(covered_col, "sum")).reset_index()
        g["layer"] = layer
        g["unit"] = unit
        rows.append(g)

    f = m.copy()
    bmatch = set(ctx.get("deliveries").match_id)
    f["has_balls"] = f.match_id.isin(bmatch)
    add("core.deliveries", "matches", f, "has_balls")
    f["start_known"] = f.match_id.map(mc.start_time_local).notna()
    add("core_match_context.start_time", "matches", f, "start_known")
    f["start_published"] = f.match_id.map(mc.start_confidence).eq("published")
    add("core_match_context.start_time_published", "matches", f, "start_published")
    f["dn_known"] = f.match_id.map(mc.day_night).notna()
    add("core_match_context.day_night", "matches", f, "dn_known")
    f["cap_both"] = f.match_id.map(mc.team1_captain_id).notna() & f.match_id.map(mc.team2_captain_id).notna()
    add("core_match_context.captain_both_sides", "matches", f, "cap_both")
    f["keep_both"] = f.match_id.map(mc.team1_keeper_id).notna() & f.match_id.map(mc.team2_keeper_id).notna()
    add("core_match_context.keeper_both_sides", "matches", f, "keep_both")
    f["home"] = f.match_id.map(mc.home_source).notna()
    add("core_match_context.home_flag", "matches", f, "home")
    wx = ctx.get("core_match_weather").set_index("match_id")
    f["weather"] = f.match_id.isin(wx.index)
    add("core_match_weather", "matches", f, "weather")
    f["weather_known_start"] = f.match_id.map(wx.start_basis).eq("known_start")
    add("core_match_weather.known_start", "matches", f, "weather_known_start")
    esp = set(ctx.get("stg_espn_match_facts").match_id)
    f["espn"] = f.match_id.isin(esp)
    add("stg_espn_match_facts", "matches", f, "espn")
    off = set(ctx.get("stg_official_matches").match_id)
    f["official"] = f.match_id.isin(off)
    add("stg_official_matches", "matches", f, "official")
    cv = ctx.get("core_venue").set_index("venue_id")
    f["ground_coords"] = f.venue_id.map(cv.coord_basis).astype("string").str.startswith("scout").fillna(False)
    add("core_venue.ground_coordinates", "matches", f, "ground_coords")
    f["boundary"] = f.venue_id.map(cv.boundary_straight_m).notna()
    add("core_venue.boundary_measured", "matches", f, "boundary")
    b = ctx.get("core_ball")[["competition_id", "season_key", "bowler_pace_or_spin", "batter_hand", "delivery_id"]].copy()
    b["style"] = b.bowler_pace_or_spin.notna()
    add("core_ball.bowler_style_known", "balls", b, "style")
    b["hand"] = b.batter_hand.notna()
    add("core_ball.batter_hand_known", "balls", b, "hand")
    bl = ctx.get("ball_locations")
    ll = set(bl[bl.pitch_line.notna()].delivery_id)
    wg = set(bl[bl.wagon_zone.notna()].delivery_id)
    b["ll"] = b.delivery_id.isin(ll)
    add("ball_locations.line_length", "balls", b, "ll")
    b["wagon"] = b.delivery_id.isin(wg)
    add("ball_locations.wagon", "balls", b, "wagon")
    if "mart_ball_tags_wide" in ctx.t:
        b["tags"] = b.delivery_id.isin(set(ctx.get("mart_ball_tags_wide").delivery_id))
        add("feat_ball_tags.balls_with_tagged_text", "balls", b, "tags")
    pf = ctx.get("mart_player_form")[["competition_id", "season_key", "prior_matches"]].copy()
    pf["has_prior"] = pf.prior_matches > 0
    add("mart_player_form.has_prior_history", "player-matches", pf, "has_prior")
    d = pd.concat(rows, ignore_index=True)
    d["numerator"] = d.numerator.astype("int64")
    d["pct"] = safe_div(d.numerator, d.denominator, 100).round(1)
    d["layer_group"] = d.layer.str.split(".").str[0].str.split("_").str[0].map(
        {"core": "core", "stg": "staging", "ball": "core", "mart": "mart"}).fillna("core")
    ctx.put("mart_coverage", d[["competition_id", "season_key", "layer", "layer_group", "unit", "numerator",
                                "denominator", "pct"]])


def run(ctx: Context):
    for fn, names in [(build_mart_batter_phase, ["mart_batter_phase"]), (build_mart_bowler_phase, ["mart_bowler_phase"]),
                      (build_mart_player_career, ["mart_player_career"]),
                      (build_mart_player_dismissals, ["mart_player_dismissals"]),
                      (build_mart_player_form, ["mart_player_form", "mart_player_form_current"]),
                      (build_mart_matchups, ["mart_matchup_style_phase", "mart_matchup_style_venue",
                                             "mart_bowler_vs_hand", "mart_batter_vs_bowler"]),
                      (build_mart_ball_locations, ["mart_wagon", "mart_pitch_map"]),
                      (build_mart_game_plan, ["mart_batter_line_length", "mart_wagon_by_kind",
                                              "mart_bowler_length_mix", "mart_team_likely_xi"]),
                      (build_mart_venues, ["mart_venue_summary", "mart_venue_profile", "mart_venue_par_phase",
                                           "mart_toss_chase_venue", "mart_dew_match"]),
                      (build_mart_teams, ["mart_team_season", "mart_team_phase"]),
                      (build_mart_auction, ["mart_auction_player_2027", "mart_auction_team_2027",
                                            "mart_ipl_price_history"]),
                      (build_mart_coverage, ["mart_coverage"])]:
        t0 = time.time()
        fn(ctx)
        dt = time.time() - t0
        for n in names:
            ctx.timings[n] = dt / len(names)
        log(f"marts {', '.join(f'{n}={len(ctx.get(n)):,}' for n in names)} ({dt:.1f}s)")
