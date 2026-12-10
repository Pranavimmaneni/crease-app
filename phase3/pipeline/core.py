"""Core layer: master tables (unchanged ids) plus conformed enrichments joined on stable ids.

Master tables keep their names and columns from sql/schema.sql. New core tables are prefixed core_.
In sample mode the match-level master tables are filtered to the sample matches.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C
from .util import Context, log, read_parquet, rel, safe_div, spec

M = C.MASTER

# ----------------------------------------------------------------------------- master specs
_MS = "master/parquet (Cricsheet + cricreadR, built by src/build_master.py)"
spec("competitions", "core", "one row per competition", ["competition_id"], _MS, "Master competitions.")
spec("teams", "core", "one row per team name", ["team_id"], _MS, "Master teams (renamed franchises keep old rows).",
     {"canonical_team_id": "teams(team_id)", "main_competition_id": "competitions(competition_id)"})
spec("venues", "core", "one row per ground", ["venue_id"], _MS, "Master venues.")
spec("venue_aliases", "core", "one row per venue string", ["alias"], _MS, "Venue strings mapped to venues.",
     {"venue_id": "venues(venue_id)"})
spec("bowling_styles", "core", "one row per bowling style", ["style_id"], _MS, "Master bowling styles.")
spec("players", "core", "one row per player", ["player_id"], _MS, "Master players.",
     {"style_id": "bowling_styles(style_id)"})
spec("matches", "core", "one row per match", ["match_id"], _MS, "Master matches (season_key = grouping key).",
     {"competition_id": "competitions(competition_id)", "venue_id": "venues(venue_id)",
      "team1_id": "teams(team_id)", "team2_id": "teams(team_id)", "winner_id": "teams(team_id)",
      "toss_winner_id": "teams(team_id)", "player_of_match_id": "players(player_id)"})
spec("match_players", "core", "one row per player per match (playing XI)", ["match_id", "player_id"], _MS,
     "Master playing XIs.", {"match_id": "matches(match_id)", "player_id": "players(player_id)",
                              "team_id": "teams(team_id)"})
spec("innings", "core", "one row per innings (super overs included)", ["innings_id"], _MS, "Master innings.",
     {"match_id": "matches(match_id)", "batting_team_id": "teams(team_id)", "bowling_team_id": "teams(team_id)"})
spec("deliveries", "core", "one row per ball", ["delivery_id"], _MS, "Master deliveries (primary table).",
     {"innings_id": "innings(innings_id)", "match_id": "matches(match_id)", "batter_id": "players(player_id)",
      "bowler_id": "players(player_id)", "non_striker_id": "players(player_id)", "venue_id": "venues(venue_id)"})
spec("wickets", "core", "one row per dismissal", ["delivery_id", "wicket_no"], _MS, "Master wickets.",
     {"delivery_id": "deliveries(delivery_id)", "player_out_id": "players(player_id)",
      "fielder_id": "players(player_id)"})
spec("ball_locations", "core", "one row per ball with line/length/wagon", ["delivery_id"], _MS,
     "Master ball locations (cricreadR measured).", {"delivery_id": "deliveries(delivery_id)"})
MASTER_TABLES = ["competitions", "teams", "venues", "venue_aliases", "bowling_styles", "players", "matches",
                 "match_players", "innings", "deliveries", "wickets", "ball_locations"]

# ----------------------------------------------------------------------------- core specs
spec("core_season", "core", "one row per competition and season_key", ["competition_id", "season_key"],
     "matches", "Season dimension: dates, labels and match counts per season_key.",
     {"competition_id": "competitions(competition_id)"})
spec("core_player", "core", "one row per player", ["player_id"],
     "players; stg_player_styles; stg_player_bio; stg_player_caps; match_players",
     "Player dimension: styles (hand, arm, pace/spin, finger/wrist, bowl_kind), date of birth, nationality, "
     "role, height, international caps, first/last match.", {"player_id": "players(player_id)"})
spec("core_venue", "core", "one row per venue", ["venue_id"],
     "venues; stg_venue_geo; stg_venue_boundaries; stg_venue_boundary_osm; stg_venue_attributes; matches",
     "Venue dimension: coordinates (with basis), elevation, timezone, measured boundaries, OSM estimate, "
     "capacity, match counts.", {"venue_id": "venues(venue_id)"})
spec("core_innings_summary", "core", "one row per innings", ["innings_id"], "deliveries; wickets; innings; matches",
     "Innings totals: runs, wickets, legal balls, boundaries, extras and runs/wickets per phase.",
     {"innings_id": "innings(innings_id)", "match_id": "matches(match_id)"})
spec("core_match_context", "core", "one row per match", ["match_id"],
     "matches; innings; stg_official_matches; stg_espn_match_facts; stg_start_times; stg_match_captain_keeper; "
     "stg_match_home; stg_substitutions; stg_venue_geo",
     "Match context: start time (local/UTC with source and confidence), day/night, floodlit, toss, bat-first "
     "and chase outcome, captains and keepers, home/neutral, Impact Player use and innings totals.",
     {"match_id": "matches(match_id)", "toss_winner_id": "teams(team_id)", "bat_first_team_id": "teams(team_id)",
      "chase_team_id": "teams(team_id)", "home_team_id": "teams(team_id)",
      "team1_captain_id": "players(player_id)", "team2_captain_id": "players(player_id)",
      "team1_keeper_id": "players(player_id)", "team2_keeper_id": "players(player_id)"})
spec("core_match_weather", "core", "one row per match with hourly weather", ["match_id"],
     "stg_weather_hourly; core_match_context",
     "Weather over the match hours: values at the start and means over each innings window, dew point and "
     "dew gap (temp minus dew point), with the basis of the start hour used.", {"match_id": "matches(match_id)"})
spec("core_ball", "core", "one row per ball (deliveries enriched)", ["delivery_id"],
     "deliveries; innings; matches; wickets; core_player",
     "Deliveries with innings number, teams, season_key, first wicket on the ball, bowler-credited wickets, "
     "batter hand and bowler style. A view in SQLite/Postgres, materialised in parquet.",
     {"delivery_id": "deliveries(delivery_id)"})
spec("core_player_match", "core", "one row per player per match (XI)", ["match_id", "player_id"],
     "match_players; core_ball; wickets; matches",
     "Per-player match line: batting runs/balls/out, bowling balls/runs/wickets (super overs excluded).",
     {"match_id": "matches(match_id)", "player_id": "players(player_id)", "team_id": "teams(team_id)"})
spec("core_player_team_season", "core", "one row per player, competition, season_key and team",
     ["player_id", "competition_id", "season_key", "team_id"], "core_player_match; core_player; teams",
     "Team history derived from master XIs, with the overseas flag (nationality vs league home country).",
     {"player_id": "players(player_id)", "team_id": "teams(team_id)",
      "competition_id": "competitions(competition_id)"})


# ============================================================================= helpers
def _load_master(ctx: Context):
    comps = read_parquet(M / "competitions.parquet")
    matches = read_parquet(M / "matches.parquet")
    if ctx.mode == "sample":
        sid = dict(zip(comps.short_name, comps.competition_id))
        keep = np.zeros(len(matches), dtype=bool)
        for short, seasons in C.SAMPLE_FILTER.items():
            keep |= (matches.competition_id == sid[short]).to_numpy() & matches.season_key.isin(seasons).to_numpy()
        matches = matches[keep]
    ids = set(matches.match_id)
    ctx.match_ids = ids if ctx.mode == "sample" else None
    ctx.put("competitions", comps)
    for name in ["teams", "venues", "venue_aliases", "bowling_styles", "players"]:
        ctx.put(name, read_parquet(M / f"{name}.parquet"))
    ctx.put("matches", matches)
    for name in ["match_players", "innings", "deliveries"]:
        df = read_parquet(M / f"{name}.parquet")
        if ctx.match_ids is not None:
            df = df[df.match_id.isin(ids)]
        ctx.put(name, df)
    dids = ctx.get("deliveries").delivery_id
    for name in ["wickets", "ball_locations"]:
        df = read_parquet(M / f"{name}.parquet")
        if ctx.match_ids is not None:
            df = df[df.delivery_id.isin(dids)]
        ctx.put(name, df)
    for name in MASTER_TABLES:
        ctx.input_files[name] = [str(M / f"{name}.parquet")]


def _hhmm_to_hour(s: pd.Series) -> pd.Series:
    x = s.astype("string").str.extract(r"(\d{1,2}):(\d{2})")
    return pd.to_numeric(x[0], errors="coerce") + pd.to_numeric(x[1], errors="coerce") / 60.0


# ============================================================================= builders
def build_core_season(ctx):
    m = ctx.get("matches")
    m = m.assign(match_date=pd.to_datetime(m.match_date))
    g = m.groupby(["competition_id", "season_key"])
    out = g.agg(season=("season", "min"), season_label=("season_label", "first"),
                first_match_date=("match_date", "min"), last_match_date=("match_date", "max"),
                n_matches=("match_id", "count")).reset_index()
    out["first_match_date"] = out.first_match_date.dt.strftime("%Y-%m-%d")
    out["last_match_date"] = out.last_match_date.dt.strftime("%Y-%m-%d")
    ctx.put("core_season", out)


def build_core_player(ctx):
    p = ctx.get("players")
    st = ctx.get("stg_player_styles").drop(columns=["source", "licence"])
    bio = ctx.get("stg_player_bio").drop(columns=["source", "licence"])
    caps = ctx.get("stg_player_caps").drop(columns=["source", "licence"])
    mp = ctx.get("match_players")
    m = ctx.get("matches")[["match_id", "match_date", "competition_id"]]
    teams = ctx.get("teams")
    # nationality: the national team a player has played most T20Is/IT20s for (full master, not the sample)
    mp_full = read_parquet(M / "match_players.parquet", ["match_id", "player_id", "team_id"])
    m_full = read_parquet(M / "matches.parquet", ["match_id", "competition_id", "match_date"])
    m_full["match_date"] = pd.to_datetime(m_full.match_date)
    intl = mp_full.merge(m_full, on="match_id").merge(teams[["team_id", "name", "is_international"]], on="team_id")
    intl = intl[intl.is_international & (intl.name != "ICC World XI")]
    nat = intl.groupby(["player_id", "name"]).size().reset_index(name="n") \
        .sort_values(["player_id", "n"], ascending=[True, False]).drop_duplicates("player_id")
    nat = dict(zip(nat.player_id.astype("int64"), nat.name))
    cs = ctx.get("stg_ipl_capped_status_2027")
    cs_nat = dict(zip(cs.player_id.astype("int64"), cs.nationality))
    # appearances (full master so the dimension does not change with the sample)
    app = mp_full.merge(m_full, on="match_id").groupby("player_id").agg(
        first_match_date=("match_date", "min"), last_match_date=("match_date", "max"),
        n_matches=("match_id", "count")).reset_index()
    d = p[["player_id", "scorecard_name", "full_name", "cricsheet_key", "cricinfo_id"]] \
        .merge(st, on="player_id", how="left").merge(bio, on="player_id", how="left", suffixes=("", "_bio")) \
        .merge(caps, on="player_id", how="left").merge(app, on="player_id", how="left")
    from .util import norm_nation
    nation = []
    nsrc = []
    for pid, country, csn in zip(d.player_id, d.country.astype(object), d.player_id.map(cs_nat)):
        if pid in nat:
            nation.append(nat[pid]); nsrc.append("national team in master (most T20I/IT20 XIs)")
        elif isinstance(country, str) and country:
            nation.append(norm_nation(country)); nsrc.append("bio country")
        elif isinstance(csn, str) and csn:
            nation.append(norm_nation(csn)); nsrc.append("auction scout nationality")
        else:
            nation.append(None); nsrc.append(None)
    d["nationality"] = pd.array(nation, dtype="string")
    d["nationality_source"] = pd.array(nsrc, dtype="string")
    d["playing_role"] = d.playing_role.where(d.playing_role.notna(), d.playing_role_bio).astype("string")
    for f in ("t20i", "odi", "test"):
        d[f"{f}_capped"] = d[f"{f}_capped"].astype("boolean").fillna(False)
    d["first_match_date"] = d.first_match_date.dt.strftime("%Y-%m-%d").astype("string")
    d["last_match_date"] = d.last_match_date.dt.strftime("%Y-%m-%d").astype("string")
    d["n_matches"] = d.n_matches.fillna(0).astype("int64")
    d = d.drop(columns=["playing_role_bio"])
    ctx.put("core_player", d)


def build_core_venue(ctx):
    v = ctx.get("venues")
    geo = ctx.get("stg_venue_geo").drop(columns=["source", "licence"])
    b = ctx.get("stg_venue_boundaries").drop(columns=["source", "licence"])
    o = ctx.get("stg_venue_boundary_osm").drop(columns=["source", "licence"])
    a = ctx.get("stg_venue_attributes").drop(columns=["source", "licence"])
    w = ctx.get("stg_weather_hourly")[["match_id", "timezone"]].drop_duplicates("match_id")
    m_full = read_parquet(M / "matches.parquet", ["match_id", "venue_id", "match_date"])
    m_full["match_date"] = pd.to_datetime(m_full.match_date)
    tzv = m_full.merge(w, on="match_id").groupby("venue_id").timezone.agg(lambda s: s.mode().iat[0])
    cnt = m_full.groupby("venue_id").agg(n_matches=("match_id", "count"), first_match_date=("match_date", "min"),
                                         last_match_date=("match_date", "max")).reset_index()
    d = v[["venue_id", "name", "city", "country"]].merge(geo, on="venue_id", how="left") \
        .merge(b, on="venue_id", how="left").merge(o, on="venue_id", how="left") \
        .merge(a, on="venue_id", how="left").merge(cnt, on="venue_id", how="left")
    d["timezone"] = d.timezone.where(d.timezone.notna(), d.venue_id.map(tzv)).astype("string")
    d["boundary_mean_m"] = d[["boundary_straight_m", "boundary_square_m"]].mean(axis=1)
    d["first_match_date"] = d.first_match_date.dt.strftime("%Y-%m-%d").astype("string")
    d["last_match_date"] = d.last_match_date.dt.strftime("%Y-%m-%d").astype("string")
    d["n_matches"] = d.n_matches.fillna(0).astype("int64")
    ctx.put("core_venue", d)


def build_core_ball(ctx):
    d = ctx.get("deliveries")
    inn = ctx.get("innings")[["innings_id", "innings_no", "batting_team_id", "bowling_team_id", "is_super_over"]]
    m = ctx.get("matches")[["match_id", "season_key", "match_date"]]
    w = ctx.get("wickets")
    w1 = w[w.wicket_no == 1][["delivery_id", "player_out_id", "kind"]].rename(columns={"kind": "wicket_kind"})
    wc = w.groupby("delivery_id").agg(bowler_wickets=("bowler_credited", "sum"))
    cp = ctx.get("core_player")
    hand = dict(zip(cp.player_id, cp.batting_hand))
    sty = cp.set_index("player_id")[["bowling_arm", "pace_or_spin", "spin_type", "bowl_kind"]]
    b = d.drop(columns=["season"]).merge(inn, on="innings_id", how="left").merge(m, on="match_id", how="left")
    b = b.merge(w1, on="delivery_id", how="left").merge(wc, on="delivery_id", how="left")
    b["bowler_wickets"] = b.bowler_wickets.fillna(0).astype("int64")
    b["match_date"] = b.match_date.astype(str)
    b["is_ball_faced"] = b.wides.eq(0)
    b["bowler_runs"] = b.runs_batter + b.wides + b.noballs
    b["is_bowler_dot"] = b.is_legal & b.bowler_runs.eq(0)
    b["is_batter_dot"] = b.is_ball_faced & b.runs_batter.eq(0)
    b["batter_hand"] = b.batter_id.map(hand).astype("string")
    b["bowler_arm"] = b.bowler_id.map(sty.bowling_arm).astype("string")
    b["bowler_pace_or_spin"] = b.bowler_id.map(sty.pace_or_spin).astype("string")
    b["bowler_spin_type"] = b.bowler_id.map(sty.spin_type).astype("string")
    b["bowl_kind"] = b.bowler_id.map(sty.bowl_kind).astype("string").fillna("unknown")
    # BBL Power Surge flag (1-based overs in the staging table)
    ps = ctx.get("stg_bbl_power_surge").dropna(subset=["surge_start_over"])
    b["is_power_surge"] = False
    if len(ps):
        x = b[["match_id", "innings_no", "over_no"]].reset_index().merge(ps, on=["match_id", "innings_no"])
        hit = x[(x.over_no + 1 >= x.surge_start_over) & (x.over_no + 1 <= x.surge_end_over)]["index"]
        b.loc[hit, "is_power_surge"] = True
    cols = ["delivery_id", "match_id", "innings_id", "innings_no", "is_super_over", "competition_id", "season_key",
            "match_date", "venue_id", "batting_team_id", "bowling_team_id", "over_no", "ball_in_over", "ball_seq",
            "phase", "is_power_surge", "batter_id", "non_striker_id", "bowler_id", "runs_batter", "runs_extras",
            "runs_total", "wides", "noballs", "byes", "legbyes", "is_legal", "is_ball_faced", "bowler_runs",
            "is_four", "is_six", "is_batter_dot", "is_bowler_dot", "is_wicket", "player_out_id", "wicket_kind",
            "bowler_wickets", "batter_hand", "bowler_arm", "bowler_pace_or_spin", "bowler_spin_type", "bowl_kind"]
    ctx.put("core_ball", b[cols].sort_values("delivery_id"))


def build_core_innings_summary(ctx):
    b = ctx.get("core_ball")
    inn = ctx.get("innings")
    w = ctx.get("wickets")
    w = w[~w.kind.isin(["retired hurt", "retired not out"])]
    wk = w.merge(b[["delivery_id", "innings_id", "phase"]], on="delivery_id")
    g = b.groupby("innings_id")
    s = g.agg(runs=("runs_total", "sum"), legal_balls=("is_legal", "sum"), fours=("is_four", "sum"),
              sixes=("is_six", "sum"), extras=("runs_extras", "sum"))
    s["wickets"] = wk.groupby("innings_id").size().reindex(s.index).fillna(0).astype("int64")
    for ph, nm in ((1, "pp"), (2, "mid"), (3, "death")):
        s[f"{nm}_runs"] = b[b.phase == ph].groupby("innings_id").runs_total.sum().reindex(s.index).fillna(0).astype("int64")
        s[f"{nm}_wkts"] = wk[wk.phase == ph].groupby("innings_id").size().reindex(s.index).fillna(0).astype("int64")
        s[f"{nm}_balls"] = b[(b.phase == ph) & b.is_legal].groupby("innings_id").size().reindex(s.index).fillna(0).astype("int64")
    s = s.reset_index()
    d = inn[["innings_id", "match_id", "innings_no", "batting_team_id", "bowling_team_id", "is_super_over",
             "target_runs"]].merge(s, on="innings_id", how="left")
    for c in s.columns:
        if c != "innings_id":
            d[c] = d[c].fillna(0).astype("int64")
    d["overs"] = (d.legal_balls // 6) + (d.legal_balls % 6) / 10.0
    d["run_rate"] = safe_div(d.runs, d.legal_balls, 6.0)
    d["all_out"] = d.wickets >= 10
    d["full_innings"] = (d.legal_balls >= 120) | d.all_out
    ctx.put("core_innings_summary", d)


def build_core_match_context(ctx):
    m = ctx.get("matches")
    comps = ctx.get("competitions")[["competition_id", "short_name"]]
    ins = ctx.get("core_innings_summary")
    reg = ins[~ins.is_super_over]
    i1 = reg[reg.innings_no == 1].set_index("match_id")
    i2 = reg[reg.innings_no == 2].set_index("match_id")
    d = m[["match_id", "competition_id", "season_key", "match_date", "venue_id", "team1_id", "team2_id",
           "toss_winner_id", "toss_decision", "result", "winner_id", "method", "stage"]].merge(comps, on="competition_id")
    d["match_date"] = d.match_date.astype(str)
    d["bat_first_team_id"] = d.match_id.map(i1.batting_team_id).astype("Int64")
    d["chase_team_id"] = d.match_id.map(i1.bowling_team_id).astype("Int64")
    decided = d.result.eq("win") & d.winner_id.notna()
    d["toss_winner_won"] = pd.array(np.where(decided, d.toss_winner_id == d.winner_id, None), dtype="boolean")
    d["bat_first_won"] = pd.array(np.where(decided & d.bat_first_team_id.notna(),
                                           d.bat_first_team_id == d.winner_id, None), dtype="boolean")
    d["chase_won"] = pd.array(np.where(decided & d.chase_team_id.notna(), d.chase_team_id == d.winner_id, None),
                              dtype="boolean")
    d["is_dls"] = d.method.isin(["D/L", "VJD"])
    for k, src in (("inn1", i1), ("inn2", i2)):
        d[f"{k}_runs"] = d.match_id.map(src.runs).astype("Int64")
        d[f"{k}_wkts"] = d.match_id.map(src.wickets).astype("Int64")
        d[f"{k}_balls"] = d.match_id.map(src.legal_balls).astype("Int64")

    # --- start time: official > ESPN (published) > scout merge (published) > ESPN unpublished > none
    tz_venue = ctx.get("stg_venue_geo").set_index("venue_id").timezone
    tz_w = ctx.get("stg_weather_hourly").drop_duplicates("match_id").set_index("match_id").timezone
    off = ctx.get("stg_official_matches").set_index("match_id")
    esp = ctx.get("stg_espn_match_facts").set_index("match_id")
    stt = ctx.get("stg_start_times").set_index("match_id")
    tz = d.match_id.map(esp.timezone)
    tz = tz.where(tz.notna(), d.match_id.map(tz_w))
    tz = tz.where(tz.notna(), d.venue_id.map(tz_venue))
    tz = tz.where(tz.notna(), d.match_id.map(stt.timezone))
    d["timezone"] = tz.astype("string")

    def utc_to_local_hhmm(utc: pd.Series) -> pd.Series:
        out = pd.Series(pd.NA, index=utc.index, dtype="string")
        ts = pd.to_datetime(utc, utc=True, errors="coerce")
        for zone, idx in d.groupby("timezone").groups.items():
            sub = ts.loc[idx].dropna()
            if len(sub):
                out.loc[sub.index] = sub.dt.tz_convert(zone).dt.strftime("%H:%M")
        return out

    cand = []
    off_utc = d.match_id.map(off.start_time_utc)
    cand.append(("official", utc_to_local_hhmm(off_utc), "published", C.LICENCE["iplt20"]))
    e_local = d.match_id.map(esp.start_time_local).astype("string").str[-5:]
    e_pub = d.match_id.map(esp.time_published).astype("boolean").fillna(False)
    cand.append(("espn", e_local.where(e_pub), "published", C.LICENCE["espn"]))
    s_hhmm = d.match_id.map(stt.start_local_hhmm).astype("string")
    s_conf = d.match_id.map(stt.start_confidence)
    s_src = d.match_id.map(stt.start_source).astype("string")
    cand.append(("scout:" , s_hhmm.where(s_conf.eq("published")), "published", None))
    cand.append(("espn_unpublished", e_local.where(~e_pub), "low_unpublished", C.LICENCE["espn"]))
    hhmm = pd.Series(pd.NA, index=d.index, dtype="string")
    src = pd.Series(pd.NA, index=d.index, dtype="string")
    conf = pd.Series(pd.NA, index=d.index, dtype="string")
    for name, val, cf, _ in cand:
        take = hhmm.isna() & val.notna()
        hhmm[take] = val[take]
        src[take] = (name + s_src[take].fillna("")) if name == "scout:" else name
        conf[take] = cf
    d["start_time_local"] = hhmm
    d["start_source"] = src
    d["start_confidence"] = conf
    d["start_hour_local"] = _hhmm_to_hour(hhmm).astype("float64")
    # UTC from local date + time + timezone
    utc = pd.Series(pd.NA, index=d.index, dtype="string")
    loc = pd.to_datetime(d.match_date + " " + hhmm.fillna(""), errors="coerce", format="%Y-%m-%d %H:%M")
    for zone, idx in d.groupby("timezone").groups.items():
        sub = loc.loc[idx].dropna()
        if len(sub):
            try:
                conv = sub.dt.tz_localize(zone, ambiguous="NaT", nonexistent="NaT").dt.tz_convert("UTC")
                utc.loc[conv.dropna().index] = conv.dropna().dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:  # noqa: BLE001 - unknown zone strings
                pass
    d["start_time_utc"] = utc
    # --- day/night: ESPN floodlit > scout derived (start vs sunset) > rule on start hour
    fl = d.match_id.map(esp.floodlit).astype("string")
    d["floodlit"] = fl
    dn = fl.map({"day": "day", "night": "night", "daynight": "day/night"})
    sd = d.match_id.map(stt.derived_day_night).astype("string")
    dn = dn.where(dn.notna(), sd)
    hr = d.start_hour_local.to_numpy(dtype="float64", na_value=np.nan)
    rule = pd.Series(np.select([hr >= 17.5, hr >= 14.5, ~np.isnan(hr)], ["night", "day/night", "day"], default=""),
                     index=d.index).replace({"": pd.NA}).astype("string")
    dn = dn.where(dn.notna(), rule)
    d["day_night"] = dn.astype("string")
    d["day_night_source"] = pd.Series(np.select([fl.notna().to_numpy(bool), sd.notna().to_numpy(bool),
                                                 rule.notna().to_numpy(bool)],
                                                ["espn floodlit", "scout start vs sunset", "start-hour rule"], default=""),
                                      index=d.index).replace({"": pd.NA}).astype("string")
    d["sunset_local"] = d.match_id.map(stt.sunset_local).astype("string")
    # --- captains / keepers
    ck = ctx.get("stg_match_captain_keeper").set_index(["match_id", "team_id"])
    for side in (1, 2):
        key = pd.MultiIndex.from_arrays([d.match_id, d[f"team{side}_id"]])
        sub = ck.reindex(key)
        d[f"team{side}_captain_id"] = pd.array(sub.captain_id.to_numpy(), dtype="Int64")
        d[f"team{side}_keeper_id"] = pd.array(sub.keeper_id.to_numpy(), dtype="Int64")
    d["captain_keeper_source"] = d.match_id.map(ck.reset_index().drop_duplicates("match_id").set_index("match_id").source) \
        .astype("string")
    # --- home / neutral
    hm = ctx.get("stg_match_home").set_index("match_id")
    d["home_team_id"] = d.match_id.map(hm.home_team_id).astype("Int64")
    d["is_neutral"] = d.match_id.map(hm.is_neutral).astype("boolean")
    d["home_source"] = d.match_id.map(hm.source).astype("string")
    # --- Impact Player (Cricsheet replacements with reason impact_player)
    sb = ctx.get("stg_substitutions")
    ip = sb[sb.reason.eq("impact_player")].groupby(["match_id", "team_id"]).size()
    for side in (1, 2):
        key = pd.MultiIndex.from_arrays([d.match_id, d[f"team{side}_id"]])
        d[f"team{side}_impact_subs"] = ip.reindex(key).fillna(0).astype("int64").to_numpy()
    d["impact_player_era"] = (d.short_name.eq("IPL") & d.match_date.ge("2023-01-01")) | \
                             (d.short_name.eq("SMAT") & d.match_date.ge("2022-10-01"))
    d = d.drop(columns=["method"])
    ctx.put("core_match_context", d)


def build_core_match_weather(ctx):
    w = ctx.get("stg_weather_hourly")
    mc = ctx.get("core_match_context")
    if ctx.match_ids is not None:
        w = w[w.match_id.isin(ctx.match_ids)]
    hours = np.arange(10, 24)
    vars_ = ["temp_c", "rh_pct", "dew_point_c", "dew_gap_c", "precip_mm", "cloud_cover_pct", "wind_speed_kmh"]
    ids = np.sort(w.match_id.unique())
    piv = {v: w.pivot_table(index="match_id", columns="local_hour", values=v, aggfunc="mean")
           .reindex(index=ids, columns=hours).to_numpy() for v in vars_}
    ctxm = mc.set_index("match_id").reindex(ids)
    start = ctxm.start_hour_local.astype("float64").to_numpy()
    basis = np.where(~np.isnan(start), "known_start", "imputed_start")
    # impute: median known start by competition and day/night, else competition, else 15:00
    known = mc.dropna(subset=["start_hour_local"])
    med_c = known.groupby("competition_id").start_hour_local.median()
    imp = ctxm.competition_id.map(med_c).fillna(15.0).to_numpy()
    start = np.where(np.isnan(start), imp, start)
    clamped = start < 10
    start_c = np.clip(start, 10, 23)

    def window_mean(arr, a, b):
        lo = np.floor(start_c + a)
        hi = np.maximum(np.ceil(start_c + b), lo + 1)
        mask = (hours[None, :] >= lo[:, None]) & (hours[None, :] < hi[:, None])
        x = np.where(mask, arr, np.nan)
        with np.errstate(invalid="ignore"):
            return np.nanmean(x, axis=1), np.nanmin(x, axis=1), np.nansum(x, axis=1)

    def at_start(arr):
        f = np.clip(np.floor(start_c).astype(int) - 10, 0, 13)
        c_ = np.clip(f + 1, 0, 13)
        frac = start_c - np.floor(start_c)
        r = np.arange(len(arr))
        a, b = arr[r, f], arr[r, c_]
        return np.where(np.isnan(b), a, a * (1 - frac) + b * frac)

    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        out = pd.DataFrame({"match_id": ids})
        out["start_hour_used"] = start_c
        out["start_basis"] = basis
        out["start_before_10_clamped"] = clamped
        for v, nm in (("temp_c", "temp"), ("rh_pct", "rh"), ("dew_point_c", "dew_point"), ("dew_gap_c", "dew_gap")):
            out[f"{nm}_start" + ("_c" if nm != "rh" else "_pct")] = at_start(piv[v])
        for k, (a, b) in (("inn1", C.INNINGS1_HOURS), ("inn2", C.INNINGS2_HOURS)):
            for v, nm in (("temp_c", "temp"), ("rh_pct", "rh"), ("dew_point_c", "dew_point"), ("dew_gap_c", "dew_gap")):
                mean, mn, _ = window_mean(piv[v], a, b)
                out[f"{nm}_{k}_mean" + ("_c" if nm != "rh" else "_pct")] = mean
                if v == "dew_gap_c" and k == "inn2":
                    out["dew_gap_inn2_min_c"] = mn
        _, _, ptot = window_mean(piv["precip_mm"], 0.0, 3.5)
        out["precip_match_mm"] = ptot
        out["cloud_cover_match_mean_pct"] = window_mean(piv["cloud_cover_pct"], 0.0, 3.5)[0]
        out["wind_speed_match_mean_kmh"] = window_mean(piv["wind_speed_kmh"], 0.0, 3.5)[0]
    out["dew_likely_inn2"] = pd.array(np.where(np.isnan(out.dew_gap_inn2_min_c), None,
                                               out.dew_gap_inn2_min_c <= C.DEW_GAP_THRESHOLD_C), dtype="boolean")
    out["dew_gap_change_c"] = out.dew_gap_inn2_mean_c - out.dew_gap_inn1_mean_c
    src = w.drop_duplicates("match_id").set_index("match_id")
    out["source"] = out.match_id.map(src.source).astype("string")
    out["licence"] = out.match_id.map(src.licence).astype("string")
    num = out.select_dtypes("float64").columns
    out[num] = out[num].round(2)
    ctx.put("core_match_weather", out)


def build_core_player_match(ctx):
    b = ctx.get("core_ball")
    b = b[~b.is_super_over]
    mp = ctx.get("match_players").dropna(subset=["player_id"]).copy()
    mp["player_id"] = mp.player_id.astype("int64")
    m = ctx.get("matches")[["match_id", "match_date", "competition_id", "season_key", "venue_id"]]
    w = ctx.get("wickets")
    w = w[~w.kind.isin(["retired hurt", "retired not out"])].merge(b[["delivery_id", "match_id"]], on="delivery_id")
    bat = b.groupby(["match_id", "batter_id"]).agg(bat_runs=("runs_batter", "sum"), bat_balls=("is_ball_faced", "sum"),
                                                   bat_fours=("is_four", "sum"), bat_sixes=("is_six", "sum"),
                                                   bat_dots=("is_batter_dot", "sum"))
    bat.index.names = ["match_id", "player_id"]
    outs = w.groupby(["match_id", "player_out_id"]).size().rename("bat_out")
    outs.index.names = ["match_id", "player_id"]
    ns = b.groupby(["match_id", "non_striker_id"]).size().rename("ns_balls")
    ns.index.names = ["match_id", "player_id"]
    bowl = b.groupby(["match_id", "bowler_id"]).agg(bowl_balls=("is_legal", "sum"), bowl_runs=("bowler_runs", "sum"),
                                                    bowl_wkts=("bowler_wickets", "sum"), bowl_dots=("is_bowler_dot", "sum"),
                                                    bowl_fours=("is_four", "sum"), bowl_sixes=("is_six", "sum"))
    bowl.index.names = ["match_id", "player_id"]
    d = mp.merge(m, on="match_id").set_index(["match_id", "player_id"])
    d = d.join(bat).join(outs).join(ns).join(bowl)
    for c in ["bat_runs", "bat_balls", "bat_fours", "bat_sixes", "bat_dots", "bat_out", "ns_balls",
              "bowl_balls", "bowl_runs", "bowl_wkts", "bowl_dots", "bowl_fours", "bowl_sixes"]:
        d[c] = d[c].fillna(0).astype("int64")
    d = d.reset_index()
    d["batted"] = (d.bat_balls > 0) | (d.bat_out > 0) | (d.ns_balls > 0)
    d["bat_out"] = d.bat_out.clip(upper=1)
    d["bowled"] = d.bowl_balls > 0
    d["match_date"] = d.match_date.astype(str)
    d = d.drop(columns=["ns_balls"])
    ctx.put("core_player_match", d.sort_values(["player_id", "match_date", "match_id"]))


def build_core_player_team_season(ctx):
    pm = ctx.get("core_player_match")
    cp = ctx.get("core_player").set_index("player_id")
    comps = ctx.get("competitions").set_index("competition_id").short_name
    teams = ctx.get("teams").set_index("team_id")
    g = pm.assign(_dt=pd.to_datetime(pm.match_date)).groupby(["player_id", "competition_id", "season_key", "team_id"]).agg(
        matches=("match_id", "count"), bat_runs=("bat_runs", "sum"), bowl_wkts=("bowl_wkts", "sum"),
        first_match_date=("_dt", "min"), last_match_date=("_dt", "max")).reset_index()
    g["first_match_date"] = g.first_match_date.dt.strftime("%Y-%m-%d")
    g["last_match_date"] = g.last_match_date.dt.strftime("%Y-%m-%d")
    g["canonical_team_id"] = g.team_id.map(teams.canonical_team_id).astype("int64")
    g["nationality"] = g.player_id.map(cp.nationality).astype("string")
    short = g.competition_id.map(comps)
    home = short.map(C.LEAGUE_HOME)
    ov = [None if (not isinstance(h, set)) or pd.isna(n) else (n not in h) for h, n in zip(home, g.nationality)]
    g["is_overseas"] = pd.array(ov, dtype="boolean")
    ctx.put("core_player_team_season", g)


def run(ctx: Context):
    import time
    _load_master(ctx)
    log(f"core: master loaded ({len(ctx.get('matches')):,} matches, {len(ctx.get('deliveries')):,} balls)")
    for fn in [build_core_season, build_core_player, build_core_venue, build_core_ball, build_core_innings_summary,
               build_core_match_context, build_core_match_weather, build_core_player_match,
               build_core_player_team_season]:
        t0 = time.time()
        fn(ctx)
        name = fn.__name__.replace("build_", "")
        ctx.timings[name] = time.time() - t0
        log(f"core {name}: {len(ctx.get(name)):,} rows ({time.time() - t0:.1f}s)")
