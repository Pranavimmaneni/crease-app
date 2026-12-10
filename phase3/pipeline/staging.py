"""Staging layer: typed, cleaned copies of each phase-2 source, with source and licence columns.

Rules:
- Staging tables are always built from the full source files (the sample filter applies in core).
- ESPN: only numbers, ids, times and flags are staged from espn/matches.parquet. Commentary and
  story text (espn/commentary.parquet, espn/stories.parquet) are never read here.
- Each stage declares its input files. A stage whose inputs did not change since the last run is
  loaded from the staging cache (incremental refresh); --force rebuilds everything.
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from . import config as C
from .util import (REGISTRY, Context, file_freshness, fingerprint, load_json, log, norm,
                   norm_nation, read_csv, read_parquet, rel, save_json, spec, to_date_str)

M = C.MASTER
P2 = C.P2
S = C.SCOUTS

STAGES: list[tuple[str, list, callable]] = []


def stage(name, inputs, grain, key, description, fks=None, private=False, layer="staging"):
    """Register a cached stage. layer = staging (default) or ref (reference knowledge from the scouts)."""
    def deco(fn):
        srcs = "; ".join(rel(p) for p in inputs)
        spec(name, layer, grain, key, srcs, description, fks, private)
        STAGES.append((name, list(inputs), fn))
        return fn
    return deco


# ------------------------------------------------------------------ catalog licences
_CAT = None


def cat_licence(scout: str, file: str, default: str = "see source") -> str:
    """Licence string recorded for a scout file in catalog_qa/data_catalog.csv."""
    global _CAT
    if _CAT is None:
        try:
            d = read_csv(S / "catalog_qa" / "data_catalog.csv")
            _CAT = {(r.scout, r.file): str(r.licence) for r in d.itertuples()}
        except FileNotFoundError:
            _CAT = {}
    return _CAT.get((scout, file), default)


def _with_src(df: pd.DataFrame, source: str, licence: str) -> pd.DataFrame:
    df = df.copy()
    df["source"] = source
    df["licence"] = licence
    return df


def _master(name, columns=None):
    return read_parquet(M / f"{name}.parquet", columns=columns)


def _cricinfo_map() -> dict:
    p = _master("players", ["player_id", "cricinfo_id"]).dropna()
    return dict(zip(p.cricinfo_id.astype("int64"), p.player_id.astype("int64")))


def _cricsheet_map() -> dict:
    p = _master("players", ["player_id", "cricsheet_key"])
    return dict(zip(p.cricsheet_key, p.player_id.astype("int64")))


def _int(s):
    return pd.to_numeric(s, errors="coerce").astype("Int64")


# ====================================================================== match facts
ESPN_MATCHES = P2 / "espn" / "matches.parquet"


@stage("stg_espn_match_facts", [ESPN_MATCHES, M / "matches.parquet"],
       "one row per match scraped from ESPNcricinfo", ["match_id"],
       "Start time (UTC and local), timezone, floodlit/day-night, toss and story flags from the ESPN "
       "scorecard page. Numbers and flags only: no ESPN text.",
       {"match_id": "matches(match_id)"}, private=True)
def stg_espn_match_facts(ctx):
    cols = ["match_id", "cricinfo_match_id", "start_time_utc", "timezone", "start_time_local",
            "time_published", "floodlit", "day_night", "ground_id", "has_commentary", "toss_decision",
            "preview_story_id", "report_story_id"]
    e = read_parquet(ESPN_MATCHES, columns=cols)
    m = _master("matches", ["match_id"])
    e = e[e.match_id.isin(m.match_id)].drop_duplicates("match_id", keep="last")
    out = pd.DataFrame({
        "match_id": e.match_id.astype("int64"),
        "cricinfo_match_id": e.cricinfo_match_id.astype("int64"),
        "start_time_utc": pd.to_datetime(e.start_time_utc, utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "start_time_local": e.start_time_local.astype("string"),
        "timezone": e.timezone.astype("string"),
        "time_published": e.time_published.astype("boolean"),
        "floodlit": e.floodlit.astype("string"),
        "is_day_night": e.day_night.astype("boolean"),
        "espn_ground_id": _int(e.ground_id),
        "toss_decision_espn": e.toss_decision.replace({"bowl": "field"}).astype("string"),
        "has_commentary": e.has_commentary.astype("boolean"),
        "has_preview": e.preview_story_id.notna(),
        "has_report": e.report_story_id.notna(),
    })
    return _with_src(out, "espn/matches.parquet (scorecard page)", C.LICENCE["espn"])


OFFICIAL_MATCHES = S / "official_sites" / "official_matches.csv"


@stage("stg_official_matches", [OFFICIAL_MATCHES],
       "one row per IPL match on iplt20.com linked to master", ["match_id"],
       "Official IPL start time (UTC) and toss decision.",
       {"match_id": "matches(match_id)"}, private=True)
def stg_official_matches(ctx):
    o = read_csv(OFFICIAL_MATCHES)
    o = o[o.match_id.notna()].copy()
    o["match_id"] = o.match_id.astype("int64")
    o = o.drop_duplicates("match_id")
    out = pd.DataFrame({
        "match_id": o.match_id,
        "start_time_utc": pd.to_datetime(o.start_utc, errors="coerce").dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "toss_decision_official": o.toss_decision.astype("string").str.lower()
                                  .replace({"bowl": "field", "bowling": "field", "batting": "bat"}),
        "official_venue_id": _int(o.venue_id),
    })
    return _with_src(out, "scouts/official_sites/official_matches.csv (iplt20.com)", C.LICENCE["iplt20"])


START_COV = S / "catalog_qa" / "start_time_coverage.csv"


@stage("stg_start_times", [START_COV], "one row per master match (pre-D3 set) with a merged start time",
       ["match_id"],
       "Start time merged by the catalog_qa scout from official, ESPN, Wikipedia and fixture audits, "
       "with sunset and a derived day/night label.", {"match_id": "matches(match_id)"})
def stg_start_times(ctx):
    d = read_csv(START_COV)
    out = pd.DataFrame({
        "match_id": d.match_id.astype("int64"),
        "start_local_hhmm": d.start_local_hhmm.astype("string"),
        "start_source": d.start_source.astype("string"),
        "start_confidence": d.start_confidence.astype("string"),
        "n_sources": _int(d.n_sources),
        "timezone": d.timezone.astype("string"),
        "sunset_local": d.sunset_local.astype("string"),
        "derived_day_night": d.derived_day_night.astype("string"),
    })
    lic = {"wikipedia": C.LICENCE["wikipedia"], "official": C.LICENCE["iplt20"], "espn": C.LICENCE["espn"],
           "espn_unpublished": C.LICENCE["espn"]}
    out["source"] = "scouts/catalog_qa/start_time_coverage.csv:" + out.start_source.fillna("none")
    out["licence"] = out.start_source.map(lic).fillna(C.LICENCE["wikipedia"]).astype("string")
    return out


# ------------------------------------------------------------------ captain / keeper
IPL_CK = S / "ipl" / "ipl_match_captain_keeper.csv"


@stage("stg_match_captain_keeper", [ESPN_MATCHES, IPL_CK, M / "match_players.parquet", M / "players.parquet",
                                    M / "matches.parquet"],
       "one row per match and team", ["match_id", "team_id"],
       "Captain and wicketkeeper per team per match. ESPN scorecard ids mapped to master players via "
       "cricinfo_id and the team via XI membership; IPL scout table fills the rest.",
       {"match_id": "matches(match_id)", "team_id": "teams(team_id)",
        "captain_id": "players(player_id)", "keeper_id": "players(player_id)"}, private=True)
def stg_match_captain_keeper(ctx):
    ci = _cricinfo_map()
    mp = _master("match_players", ["match_id", "player_id", "team_id"]).dropna()
    xi = set(zip(mp.match_id.astype("int64"), mp.player_id.astype("int64")))
    team_of = dict(zip(zip(mp.match_id.astype("int64"), mp.player_id.astype("int64")), mp.team_id.astype("int64")))
    e = read_parquet(ESPN_MATCHES, columns=["match_id", "team1_captain_id", "team1_keeper_id",
                                            "team2_captain_id", "team2_keeper_id"])
    m = _master("matches", ["match_id"])
    e = e[e.match_id.isin(m.match_id)].drop_duplicates("match_id", keep="last")
    rows = []
    for r in e.itertuples(index=False):
        for side in (1, 2):
            cv, kv = getattr(r, f"team{side}_captain_id"), getattr(r, f"team{side}_keeper_id")
            cap = ci.get(int(cv)) if pd.notna(cv) else None
            kp = ci.get(int(kv)) if pd.notna(kv) else None
            team = team_of.get((r.match_id, cap)) if cap else None
            if team is None and kp:
                team = team_of.get((r.match_id, kp))
            if team is None:
                continue
            rows.append((r.match_id, team,
                         cap if cap and (r.match_id, cap) in xi else None,
                         kp if kp and (r.match_id, kp) in xi else None,
                         "espn/matches.parquet", C.LICENCE["espn"], "reported", 1))
    a = pd.DataFrame(rows, columns=["match_id", "team_id", "captain_id", "keeper_id", "source", "licence",
                                    "confidence", "prio"])
    d = read_csv(IPL_CK)
    b = pd.DataFrame({"match_id": d.match_id.astype("int64"), "team_id": d.team_id.astype("int64"),
                      "captain_id": _int(d.captain_id), "keeper_id": _int(d.keeper_id),
                      "source": "scouts/ipl/ipl_match_captain_keeper.csv:" + d.source.astype(str).str[:60],
                      "licence": cat_licence("ipl", "ipl_match_captain_keeper.csv"),
                      "confidence": d.confidence.astype("string"), "prio": 2})
    out = pd.concat([a, b], ignore_index=True)
    out["captain_id"] = _int(out.captain_id)
    out["keeper_id"] = _int(out.keeper_id)
    # fill gaps of the preferred row from the other source
    out = out.sort_values(["match_id", "team_id", "prio"])
    g = out.groupby(["match_id", "team_id"], sort=False)
    first = g.first()     # first non-null per column
    first = first.reset_index().drop(columns="prio")
    first = first[first.match_id.isin(m.match_id)]
    return first


# ------------------------------------------------------------------ home / neutral
IPL_HOME = S / "ipl" / "ipl_match_home_flag.csv"
INTL_HOME = S / "international" / "match_home_away.csv"


@stage("stg_match_home", [IPL_HOME, INTL_HOME, M / "matches.parquet", M / "teams.parquet"],
       "one row per match with a home/neutral decision", ["match_id"],
       "Home team and neutral flag: IPL from the official site and Wikipedia (ipl scout), T20Is from "
       "series names and venue country (international scout).",
       {"match_id": "matches(match_id)", "home_team_id": "teams(team_id)"})
def stg_match_home(ctx):
    i = read_csv(IPL_HOME)
    a = pd.DataFrame({"match_id": i.match_id.astype("int64"), "home_team_id": _int(i.home_team_id),
                      "home_type": i.home_type.astype("string"),
                      "is_neutral": i.home_type.isin(["neutral", "designated_neutral", "playoff_neutral"]),
                      "source": "scouts/ipl/ipl_match_home_flag.csv",
                      "licence": cat_licence("ipl", "ipl_match_home_flag.csv")})
    h = read_csv(INTL_HOME)
    m = _master("matches", ["match_id", "team1_id", "team2_id"])
    h = h.merge(m, on="match_id", how="inner")
    home = np.where(h.home_away == "home_team1", h.team1_id,
                    np.where(h.home_away == "home_team2", h.team2_id, np.nan))
    b = pd.DataFrame({"match_id": h.match_id.astype("int64"), "home_team_id": pd.array(home, dtype="Float64").astype("Int64"),
                      "home_type": h.home_away.astype("string"), "is_neutral": h.home_away.eq("neutral"),
                      "source": "scouts/international/match_home_away.csv",
                      "licence": cat_licence("international", "match_home_away.csv")})
    out = pd.concat([a, b], ignore_index=True).drop_duplicates("match_id")
    return out[out.match_id.isin(m.match_id)]


# ------------------------------------------------------------------ weather
WEATHER = P2 / "weather" / "match_weather_hourly.parquet"
WEATHER_PRE_FILL = P2 / "weather" / "match_weather_hourly_pre_fill.parquet"
WEATHER_FILL = S / "venues_weather" / "match_weather_fill.parquet"


@stage("stg_weather_hourly", [WEATHER, WEATHER_FILL], "one row per match and local hour (10:00-23:00)",
       ["match_id", "local_hour"],
       "Hourly weather at the ground for each match day, local time. Open-Meteo ERA5 archive, except 230 "
       "matches filled from NASA POWER (labelled in source).", {"match_id": "matches(match_id)"})
def stg_weather_hourly(ctx):
    w = read_parquet(WEATHER)
    fill_ids = set(read_parquet(WEATHER_FILL, columns=["match_id"]).match_id) if WEATHER_FILL.exists() else set()
    out = pd.DataFrame({
        "match_id": w.match_id.astype("int64"),
        "local_date": w.date.astype("string"),
        "local_hour": w.hour.astype("int64"),
        "timezone": w.timezone.astype("string"),
        "temp_c": w.temperature_2m.astype("float64"),
        "rh_pct": w.relative_humidity_2m.astype("float64"),
        "dew_point_c": w.dew_point_2m.astype("float64"),
        "dew_gap_c": w.dew_gap_c.astype("float64"),
        "precip_mm": w.precipitation.astype("float64"),
        "cloud_cover_pct": w.cloud_cover.astype("float64"),
        "wind_speed_kmh": w.wind_speed_10m.astype("float64"),
        "wind_dir_deg": w.wind_direction_10m.astype("float64"),
    })
    is_fill = out.match_id.isin(fill_ids)
    out["source"] = np.where(is_fill, "NASA POWER hourly (fill, +1.6 C / -9% RH vs ERA5)",
                             "Open-Meteo archive (ERA5)")
    out["licence"] = np.where(is_fill, C.LICENCE["nasa_power"], C.LICENCE["open_meteo"])
    return out.drop_duplicates(["match_id", "local_hour"])


# ------------------------------------------------------------------ venues
VCOORD = S / "venues_weather" / "venue_coordinates.csv"
VELEV = S / "venues_weather" / "venue_elevation.csv"
VGEO_NEW = P2 / "weather_new" / "venues_geocoded.csv"
BOUNDARIES = P2 / "boundaries.csv"
OSM = S / "venues_weather" / "boundary_estimates_osm.csv"
VATTR = S / "venues_weather" / "venue_attributes.csv"


@stage("stg_venue_geo", [VCOORD, VELEV, VGEO_NEW, M / "venues.parquet"], "one row per master venue",
       ["venue_id"],
       "Best coordinates per ground (ground-level where the venues_weather scout found them, else "
       "city-level geocoding), elevation and IANA timezone.", {"venue_id": "venues(venue_id)"})
def stg_venue_geo(ctx):
    v = _master("venues", ["venue_id", "latitude", "longitude"])
    c = read_csv(VCOORD)[["venue_id", "latitude", "longitude", "coord_source", "confidence"]]
    g = read_csv(VGEO_NEW)[["venue_id", "latitude", "longitude", "geo_source"]]
    e = read_csv(VELEV)[["venue_id", "elevation_m", "timezone"]]
    d = v.merge(c, on="venue_id", how="left", suffixes=("_m", "")) \
         .merge(g, on="venue_id", how="left", suffixes=("", "_g")).merge(e, on="venue_id", how="left")
    lat = d.latitude.where(d.latitude.notna(), d.latitude_g).where(lambda s: s.notna(), d.latitude_m)
    lon = d.longitude.where(d.longitude.notna(), d.longitude_g).where(lambda s: s.notna(), d.longitude_m)
    basis = np.where(d.latitude.notna(), "scout venue_coordinates: " + d.coord_source.astype(str).str[:60],
                     np.where(d.latitude_g.notna(), "city geocode (weather_new/venues_geocoded.csv)",
                              np.where(d.latitude_m.notna(), "master venues (city centre)", None)))
    out = pd.DataFrame({"venue_id": d.venue_id.astype("int64"), "latitude": lat.astype("float64"),
                        "longitude": lon.astype("float64"), "coord_basis": pd.array(basis, dtype="string"),
                        "coord_confidence": d.confidence.astype("string"),
                        "elevation_m": d.elevation_m.astype("float64"), "timezone": d.timezone.astype("string")})
    out["source"] = "scouts/venues_weather/venue_coordinates.csv; venue_elevation.csv; weather_new/venues_geocoded.csv"
    out["licence"] = cat_licence("venues_weather", "venue_coordinates.csv")
    return out


@stage("stg_venue_boundaries", [BOUNDARIES], "one row per linked ground", ["venue_id"],
       "Measured boundary dimensions (satellite or published) from cricketboundary.com.",
       {"venue_id": "venues(venue_id)"})
def stg_venue_boundaries(ctx):
    b = read_csv(BOUNDARIES)
    b = b[b.venue_id.notna()].copy()
    b["venue_id"] = b.venue_id.astype("int64")
    b = b.sort_values("data_source", ascending=False).drop_duplicates("venue_id")
    out = pd.DataFrame({"venue_id": b.venue_id, "boundary_straight_m": b.straight_m.astype("float64"),
                        "boundary_square_m": b.square_m.astype("float64"),
                        "playing_area_m2": b.playing_area_m2.astype("float64"),
                        "six_difficulty": b.six_difficulty.astype("float64"),
                        "field_shape": b["shape"].astype("string"),
                        "boundary_basis": b.data_source.astype("string")})
    return _with_src(out, "phase2/out/boundaries.csv (cricketboundary.com)", C.LICENCE["cricketboundary"])


@stage("stg_venue_boundary_osm", [OSM], "one row per ground with an OSM cricket field polygon", ["venue_id"],
       "Radial boundary estimate from OpenStreetMap field polygons (estimates, kept apart from measured).",
       {"venue_id": "venues(venue_id)"})
def stg_venue_boundary_osm(ctx):
    o = read_csv(OSM)
    o = o[o.venue_id.notna()].copy()
    o["venue_id"] = o.venue_id.astype("int64").replace(C.VENUE_ID_REMAP)
    o = o.drop_duplicates("venue_id")
    out = pd.DataFrame({"venue_id": o.venue_id.astype("int64"),
                        "osm_radial_mean_m": o.radial_mean_m.astype("float64"),
                        "osm_radial_min_m": o.radial_min_m.astype("float64"),
                        "osm_radial_max_m": o.radial_max_m.astype("float64"),
                        "osm_plausible": o.plausible_boundary.astype("boolean")})
    return _with_src(out, "scouts/venues_weather/boundary_estimates_osm.csv", C.LICENCE["osm"])


@stage("stg_venue_attributes", [VATTR], "one row per venue with any attribute", ["venue_id"],
       "Capacity, year established and end names (DBpedia/Wikipedia/Wikidata).",
       {"venue_id": "venues(venue_id)"})
def stg_venue_attributes(ctx):
    a = read_csv(VATTR)

    def pick(fields, numeric=False):
        x = a[a.field.isin(fields)].copy()
        x["rank"] = x.field.map({f: i for i, f in enumerate(fields)})
        if numeric:
            x["value"] = pd.to_numeric(x.value.astype(str).str.replace(",", "").str.extract(r"(\d+)")[0],
                                       errors="coerce")
            x = x[x.value.notna()]
        x = x.sort_values(["venue_id", "rank"]).drop_duplicates("venue_id")
        return x.set_index("venue_id").value

    out = pd.DataFrame({"capacity": pick(["capacity", "capacity_wikipedia_table", "capacity_dbpedia"], True),
                        "established_year": pick(["established", "established_dbpedia", "opened_dbpedia"], True),
                        "end_names": pick(["end_names"])}).reset_index()
    out["capacity"] = _int(out.capacity)
    out["established_year"] = _int(out.established_year)
    out.loc[(out.established_year < 1700) | (out.established_year > 2027), "established_year"] = pd.NA
    out["end_names"] = out.end_names.astype("string")
    return _with_src(out, "scouts/venues_weather/venue_attributes.csv",
                     "CC BY-SA 3.0/4.0 (DBpedia, Wikipedia); CC0 (Wikidata)")


# ------------------------------------------------------------------ players
PSTYLES = P2 / "player_styles" / "player_styles.csv"
PMETA = P2 / "player_meta.parquet"
WIKIDATA = P2 / "wikidata_players.csv"
INFOBOX = S / "players_bio" / "player_infobox.csv"
CAPS = S / "players_bio" / "player_intl_caps_summary.csv"
TEAMS_HIST = S / "players_bio" / "player_teams_history.csv"
# W-15 (plan v3, 5 Dec 2026): add-only bowl_kind fills from official sources. Used only when no other source knows.
REF_BOWL_KIND = P2 / "ref" / "ref_bowl_kind_fill_20261205.csv"


def parse_bowling(text):
    """Map a bowling-style string to (arm, pace_or_spin, spin_type)."""
    if text is None or (isinstance(text, float) and np.isnan(text)) or text is pd.NA:
        return (None, None, None)
    first = norm(re.split(r"[,/]", str(text))[0])
    if not first:
        return (None, None, None)
    arm = "left" if "left" in first else "right"
    if "unorthodox" in first:   # left-arm unorthodox = wrist spin; must come before the "orthodox" test
        return (arm, "spin", "wrist")
    if any(k in first for k in ("offbreak", "off break", "orthodox", "off spin")):
        return (arm, "spin", "finger")
    if any(k in first for k in ("legbreak", "leg break", "googly", "wrist", "chinaman", "leg spin")):
        return (arm, "spin", "wrist")
    if any(k in first for k in ("fast", "medium")):
        return (arm, "pace", None)
    if "slow" in first:
        return (arm, "spin", None)
    return (arm if ("left" in first or "right" in first) else None, None, None)


def bowl_kind(arm, pace_or_spin, spin_type):
    arm, pace_or_spin, spin_type = [None if (x is None or x is pd.NA or (isinstance(x, float) and np.isnan(x)))
                                    else x for x in (arm, pace_or_spin, spin_type)]
    if pace_or_spin == "pace":
        return f"{arm}-arm pace" if arm else "pace (arm unknown)"
    if pace_or_spin == "spin":
        if spin_type == "finger":
            return "left-arm orthodox" if arm == "left" else "off-spin"
        if spin_type == "wrist":
            return "left-arm wrist-spin" if arm == "left" else "leg-spin"
        return "spin (other)"
    return "unknown"


@stage("stg_player_styles", [PSTYLES, PMETA, M / "players.parquet", M / "bowling_styles.parquet", REF_BOWL_KIND],
       "one row per master player", ["player_id"],
       "Batting hand and bowling style (arm, pace/spin, finger/wrist, bowl_kind) per player. Order: "
       "master, phase-2 player_styles, then ESPN/cricreadR player_meta parsed, then the W-15 official fills.",
       {"player_id": "players(player_id)"})
def stg_player_styles(ctx):
    p = _master("players", ["player_id", "cricinfo_id", "batting_hand", "batting_hand_source", "style_id"])
    bs = _master("bowling_styles")
    ps = read_csv(PSTYLES)
    pm = read_parquet(PMETA, columns=["cricinfo_id", "batting_style", "bowling_style", "playing_role"]) \
        .drop_duplicates("cricinfo_id")
    d = p.merge(ps[["player_id", "batting_hand", "bowling_style", "bowling_arm", "pace_or_spin", "spin_type",
                    "bowling_style_source", "playing_role"]], on="player_id", how="left", suffixes=("", "_ps"))
    d = d.merge(pm, on="cricinfo_id", how="left", suffixes=("", "_pm"))
    if REF_BOWL_KIND.exists():
        rf = pd.read_csv(REF_BOWL_KIND, dtype={"player_id": "int64"}, keep_default_na=False)
        rf = rf[["player_id", "bowling_style_raw", "bowling_arm", "pace_or_spin", "spin_type"]].rename(columns={
            "bowling_style_raw": "style_rf", "bowling_arm": "arm_rf", "pace_or_spin": "ps_rf", "spin_type": "st_rf"})
        d = d.merge(rf, on="player_id", how="left")
    else:
        d = d.assign(style_rf=None, arm_rf=None, ps_rf=None, st_rf=None)
    d = d.merge(bs[["style_id", "name", "arm", "pace_or_spin"]].rename(
        columns={"name": "style_m", "arm": "arm_m", "pace_or_spin": "ps_m"}), on="style_id", how="left")
    hand_pm = d.batting_style.astype("string").str.lower().map(
        lambda s: "L" if isinstance(s, str) and s.startswith("left") else ("R" if isinstance(s, str) and s.startswith("right") else None))
    hand = d.batting_hand.where(d.batting_hand.notna(), d.batting_hand_ps)
    hand = hand.where(hand.notna(), hand_pm)
    hand_src = np.where(d.batting_hand.notna(), "master:" + d.batting_hand_source.astype(str),
                        np.where(d.batting_hand_ps.notna(), "phase2 player_styles",
                                 np.where(pd.notna(hand_pm), "player_meta", None)))
    arms, pss, sts, srcs, styles = [], [], [], [], []
    for r in d.itertuples(index=False):
        if pd.notna(r.pace_or_spin):
            arms.append(r.bowling_arm if pd.notna(r.bowling_arm) else None)
            pss.append(r.pace_or_spin)
            st = r.spin_type if pd.notna(r.spin_type) else None
            if st is None and r.pace_or_spin == "spin":
                st = parse_bowling(r.bowling_style)[2]
            sts.append(st)
            srcs.append("phase2 player_styles:" + str(r.bowling_style_source))
            styles.append(r.bowling_style)
        elif pd.notna(r.style_m):
            a, ps_, st = parse_bowling(r.style_m)
            arms.append(r.arm_m)
            pss.append(r.ps_m)
            sts.append(st if r.ps_m == "spin" else None)
            srcs.append("master bowling_styles")
            styles.append(r.style_m)
        elif pd.notna(r.bowling_style_pm):
            a, ps_, st = parse_bowling(r.bowling_style_pm)
            arms.append(a); pss.append(ps_); sts.append(st)
            srcs.append("player_meta (parsed)" if ps_ else None)
            styles.append(r.bowling_style_pm)
        elif isinstance(r.ps_rf, str) and r.ps_rf:
            arms.append(r.arm_rf or None); pss.append(r.ps_rf); sts.append(r.st_rf or None)
            srcs.append("ref_bowl_kind_fill (W-15, official sources)")
            styles.append(r.style_rf)
        else:
            arms.append(None); pss.append(None); sts.append(None); srcs.append(None); styles.append(None)
    role = d.playing_role.where(d.playing_role.notna(), d.playing_role_pm)
    out = pd.DataFrame({"player_id": d.player_id.astype("int64"),
                        "batting_hand": pd.array(hand, dtype="string"),
                        "batting_hand_source": pd.array(hand_src, dtype="string"),
                        "bowling_style": pd.array(styles, dtype="string"),
                        "bowling_arm": pd.array(arms, dtype="string"),
                        "pace_or_spin": pd.array(pss, dtype="string"),
                        "spin_type": pd.array(sts, dtype="string"),
                        "bowling_style_source": pd.array(srcs, dtype="string"),
                        "playing_role": role.astype("string")})
    out["bowl_kind"] = [bowl_kind(a, b, c) for a, b, c in zip(out.bowling_arm.astype(object),
                                                              out.pace_or_spin.astype(object),
                                                              out.spin_type.astype(object))]
    out["bowl_kind"] = out.bowl_kind.astype("string")
    return _with_src(out, "master players; phase2/out/player_styles; phase2/out/player_meta.parquet",
                     "ODC-By 1.0 (Cricsheet); MIT (cricreadR/ESPN metadata); CC BY-SA (Wikipedia infobox)")


@stage("stg_player_bio", [PMETA, WIKIDATA, INFOBOX, M / "players.parquet"], "one row per master player",
       ["player_id"],
       "Date of birth, country, playing role and height, coalesced field by field (player_meta, then "
       "Wikidata, then the Wikipedia infobox), each with its own source column.",
       {"player_id": "players(player_id)"})
def stg_player_bio(ctx):
    p = _master("players", ["player_id", "cricinfo_id"])
    pm = read_parquet(PMETA, columns=["cricinfo_id", "dob", "country", "playing_role", "birthplace"]) \
        .drop_duplicates("cricinfo_id")
    wd = read_csv(WIKIDATA)
    wd = wd.rename(columns={"ci": "cricinfo_id"})
    wd["cricinfo_id"] = pd.to_numeric(wd.cricinfo_id, errors="coerce")
    wd = wd.dropna(subset=["cricinfo_id"]).drop_duplicates("cricinfo_id")
    wd["cricinfo_id"] = wd.cricinfo_id.astype("int64")
    ib = read_csv(INFOBOX)[["player_id", "birth_date", "country", "role_resource", "height_cm"]] \
        .drop_duplicates("player_id")
    d = p.merge(pm, on="cricinfo_id", how="left").merge(
        wd[["cricinfo_id", "dob", "countryLabel", "height"]].rename(columns={"dob": "dob_wd"}),
        on="cricinfo_id", how="left").merge(ib, on="player_id", how="left", suffixes=("", "_ib"))

    def coalesce(cols_src):
        val = pd.Series([None] * len(d), dtype=object)
        src = pd.Series([None] * len(d), dtype=object)
        for col, name in cols_src:
            x = d[col]
            take = val.isna() & x.notna()
            val[take] = x[take]
            src[take] = name
        return val, src

    dob, dob_src = coalesce([("dob", "player_meta"), ("dob_wd", "wikidata"), ("birth_date", "wikipedia infobox")])
    country, c_src = coalesce([("country", "player_meta"), ("countryLabel", "wikidata"),
                               ("country_ib", "wikipedia infobox")])
    role, r_src = coalesce([("playing_role", "player_meta"), ("role_resource", "wikipedia infobox")])
    height, h_src = coalesce([("height", "wikidata"), ("height_cm", "wikipedia infobox")])
    out = pd.DataFrame({"player_id": d.player_id.astype("int64"),
                        "date_of_birth": to_date_str(pd.Series(dob).astype(str).str[:10]),
                        "dob_source": pd.array(dob_src, dtype="string"),
                        "country": pd.array([norm_nation(x) for x in country], dtype="string"),
                        "country_source": pd.array(c_src, dtype="string"),
                        "playing_role": pd.array(role, dtype="string"),
                        "role_source": pd.array(r_src, dtype="string"),
                        "height_cm": pd.to_numeric(pd.Series(height), errors="coerce").astype("float64"),
                        "height_source": pd.array(h_src, dtype="string")})
    return _with_src(out, "phase2/out/player_meta.parquet; wikidata_players.csv; scouts/players_bio/player_infobox.csv",
                     "MIT (cricreadR/ESPN metadata); CC0 (Wikidata); CC BY-SA 3.0 (DBpedia)")


@stage("stg_player_caps", [CAPS], "one row per player with any international cap record", ["player_id"],
       "International caps per format (T20I, ODI, Test): capped flag and first known date.",
       {"player_id": "players(player_id)"})
def stg_player_caps(ctx):
    c = read_csv(CAPS)
    c["capped"] = c.capped.astype(str).str.lower().eq("true")
    piv = c.pivot_table(index="player_id", columns="format", values="capped", aggfunc="max")
    first = c[c.capped].pivot_table(index="player_id", columns="format", values="earliest_known_first_date",
                                    aggfunc="min")
    out = pd.DataFrame(index=piv.index)
    for f in ("T20I", "ODI", "Test"):
        out[f"{f.lower()}_capped"] = piv[f].fillna(False).astype(bool) if f in piv else False
        out[f"{f.lower()}_first_date"] = first[f].astype("string") if f in first else pd.NA
    out = out.reset_index()
    out["player_id"] = out.player_id.astype("int64")
    return _with_src(out, "scouts/players_bio/player_intl_caps_summary.csv",
                     cat_licence("players_bio", "player_intl_caps_summary.csv"))


@stage("stg_player_teams_history", [TEAMS_HIST], "one row per player and club listed in the infobox",
       ["player_id", "club"],
       "Club/franchise history from DBpedia infoboxes (years are unordered; see years_listed).",
       {"player_id": "players(player_id)", "master_team_id": "teams(team_id)"})
def stg_player_teams_history(ctx):
    h = read_csv(TEAMS_HIST)
    out = pd.DataFrame({"player_id": h.player_id.astype("int64"), "club": h.club.astype("string"),
                        "master_team_id": _int(h.master_team_id), "years_listed": h.years_listed.astype("string"),
                        "club_kind": h.club_kind_by_name.astype("string")})
    out = out.drop_duplicates(["player_id", "club"])
    return _with_src(out, "scouts/players_bio/player_teams_history.csv (DBpedia)", C.LICENCE["dbpedia"])


# ------------------------------------------------------------------ substitutions (Impact Player)
SUBS = P2 / "cricsheet_extras" / "substitutions.parquet"


@stage("stg_substitutions", [SUBS, M / "matches.parquet", M / "teams.parquet", M / "players.parquet"],
       "one row per substitution event", ["sub_id"],
       "Cricsheet replacement events (Impact Player, concussion, supersub, role) mapped to master ids.",
       {"match_id": "matches(match_id)", "team_id": "teams(team_id)",
        "player_in_id": "players(player_id)", "player_out_id": "players(player_id)"})
def stg_substitutions(ctx):
    s = read_parquet(SUBS)
    m = _master("matches", ["match_id", "source_match_id", "team1_id", "team2_id"])
    t = _master("teams", ["team_id", "name"])
    s = s.merge(m, on="source_match_id", how="inner")
    tid = dict(zip(t.name, t.team_id))
    team = s.team.map(tid)
    ck = _cricsheet_map()
    out = pd.DataFrame({"match_id": s.match_id.astype("int64"), "innings_no": s.innings_no.astype("int64"),
                        "over_no": s.over.astype("int64"), "kind": s.kind.astype("string"),
                        "reason": s.reason.astype("string"), "team_id": _int(team),
                        "player_in_id": _int(s.player_in_key.map(ck)),
                        "player_out_id": _int(s.player_out_key.map(ck))})
    out = out.reset_index(drop=True)
    out.insert(0, "sub_id", np.arange(1, len(out) + 1, dtype="int64"))
    return _with_src(out, "phase2/out/cricsheet_extras/substitutions.parquet", C.LICENCE["cricsheet"])


# ------------------------------------------------------------------ BBL Power Surge
SURGE = S / "ball_layers" / "bbl_power_surge_overs.csv"


@stage("stg_bbl_power_surge", [SURGE], "one row per BBL innings since 2020-21", ["match_id", "innings_no"],
       "Power Surge overs taken per BBL innings (1-based over numbers).",
       {"match_id": "matches(match_id)"})
def stg_bbl_power_surge(ctx):
    d = read_csv(SURGE)
    out = pd.DataFrame({"match_id": d.match_id.astype("int64"), "innings_no": d.innings_no.astype("int64"),
                        "surge_start_over": _int(d.power_surge_start_over),
                        "surge_end_over": _int(d.power_surge_end_over),
                        "status": d.status.astype("string")}).drop_duplicates(["match_id", "innings_no"])
    return _with_src(out, "scouts/ball_layers/bbl_power_surge_overs.csv", cat_licence("ball_layers", "bbl_power_surge_overs.csv"))


# ------------------------------------------------------------------ IPL auction and 2027
AUC = S / "auction_ipl"
A27 = P2 / "auction2027"


def _passthrough(path, scout, file, cols, rename=None, int_cols=(), float_cols=(), bool_cols=()):
    d = read_csv(path)
    d = d[[c for c in cols if c in d.columns]].rename(columns=rename or {})
    for c in int_cols:
        if c in d:
            d[c] = _int(d[c])
    for c in float_cols:
        if c in d:
            d[c] = pd.to_numeric(d[c], errors="coerce").astype("float64")
    for c in bool_cols:
        if c in d:
            d[c] = d[c].map(lambda v: None if pd.isna(v) else str(v).strip().lower() in ("true", "1", "yes")).astype("boolean")
    for c in d.columns:
        if d[c].dtype == object:
            d[c] = d[c].astype("string")
    lic = cat_licence(scout, file) if scout else C.LICENCE["iplt20"]
    return _with_src(d, rel(path), lic)


@stage("stg_ipl_auction_sales", [AUC / "ipl_auction_prices_2008_2026.csv"],
       "one row per IPL auction sale (2008-2026)", ["sale_id"],
       "IPL auction sales with best price in crore, team and flags.",
       {"player_id": "players(player_id)", "team_id": "teams(team_id)"}, private=True)
def stg_ipl_auction_sales(ctx):
    d = _passthrough(AUC / "ipl_auction_prices_2008_2026.csv", "auction_ipl", "ipl_auction_prices_2008_2026.csv",
                     ["season", "auction_round", "auction_date", "player", "player_id", "country", "role", "category",
                      "base_price_amount", "currency", "price_usd", "price_cr_best", "team", "team_id", "rtm",
                      "accelerated_round_flag"],
                     int_cols=("season", "player_id", "team_id"),
                     float_cols=("base_price_amount", "price_usd", "price_cr_best"),
                     bool_cols=("rtm", "accelerated_round_flag"))
    d.insert(0, "sale_id", np.arange(1, len(d) + 1, dtype="int64"))
    return d


@stage("stg_ipl_retentions", [AUC / "ipl_retentions_history.csv"], "one row per retention/icon/draft record",
       ["retention_id"], "IPL retentions 2008-2027 with salary in lakh.",
       {"player_id": "players(player_id)", "team_id": "teams(team_id)"}, private=True)
def stg_ipl_retentions(ctx):
    d = _passthrough(AUC / "ipl_retentions_history.csv", "auction_ipl", "ipl_retentions_history.csv",
                     ["season", "status", "team", "team_id", "player", "player_id", "overseas", "price_lakh",
                      "price_kind", "confidence"],
                     int_cols=("season", "team_id", "player_id"), float_cols=("price_lakh",), bool_cols=("overseas",))
    d.insert(0, "retention_id", np.arange(1, len(d) + 1, dtype="int64"))
    return d


@stage("stg_ipl_salary_by_season", [AUC / "ipl_salary_by_season.csv"], "one row per player, team and season",
       ["season", "player_id", "team_id"], "IPL salary per squad member per season (derived by the auction scout).",
       {"player_id": "players(player_id)", "team_id": "teams(team_id)"}, private=True)
def stg_ipl_salary_by_season(ctx):
    d = _passthrough(AUC / "ipl_salary_by_season.csv", "auction_ipl", "ipl_salary_by_season.csv",
                     ["season", "player_id", "player", "team_id", "team", "fee_lakh", "fee_usd", "currency", "method"],
                     int_cols=("season", "player_id", "team_id"), float_cols=("fee_lakh", "fee_usd"))
    return d.dropna(subset=["player_id", "team_id"]).drop_duplicates(["season", "player_id", "team_id"])


@stage("stg_ipl_squads", [S / "ipl" / "ipl_squads.csv"], "one row per squad member per IPL season",
       ["season", "team_id", "player_key"], "IPL squads 2008-2026 including non-playing members.",
       {"player_id": "players(player_id)", "team_id": "teams(team_id)"}, private=True)
def stg_ipl_squads(ctx):
    d = _passthrough(S / "ipl" / "ipl_squads.csv", "ipl", "ipl_squads.csv",
                     ["team_id", "team", "season", "player", "player_id", "overseas", "nationality", "role",
                      "captain_flag", "joined_how", "price_lakh", "matches_played_master"],
                     int_cols=("team_id", "season", "player_id", "matches_played_master"), float_cols=("price_lakh",),
                     bool_cols=("overseas", "captain_flag"))
    d["player_key"] = d.player_id.astype("string").fillna("name:" + d.player.fillna(""))
    return d.drop_duplicates(["season", "team_id", "player_key"])


@stage("stg_auction2027_retained", [A27 / "retained.csv"], "one row per player retained for IPL 2027",
       ["team", "player"], "Official IPL 2027 retentions with salary.",
       {"player_id": "players(player_id)"}, private=True)
def stg_auction2027_retained(ctx):
    return _passthrough(A27 / "retained.csv", None, None,
                        ["team", "team_name", "player", "player_id", "overseas", "traded_in", "salary_lakh", "salary_cr"],
                        int_cols=("player_id",), float_cols=("salary_lakh", "salary_cr"),
                        bool_cols=("overseas", "traded_in"))


@stage("stg_auction2027_released", [A27 / "released.csv"], "one row per player released before IPL 2027",
       ["team", "player"], "Official IPL 2027 release list with last salary.",
       {"player_id": "players(player_id)"}, private=True)
def stg_auction2027_released(ctx):
    return _passthrough(A27 / "released.csv", None, None,
                        ["team", "team_name", "player", "player_id", "overseas", "salary_lakh", "salary_cr", "retired"],
                        int_cols=("player_id",), float_cols=("salary_lakh", "salary_cr"), bool_cols=("overseas", "retired"))


@stage("stg_auction2027_purse", [A27 / "purse.csv"], "one row per IPL team", ["team"],
       "IPL 2027 purse left, slots and overseas slots (official retention table).", private=True)
def stg_auction2027_purse(ctx):
    return _passthrough(A27 / "purse.csv", None, None,
                        ["team", "team_name", "players_held", "overseas_held", "salaries_cr", "purse_left_cr",
                         "total_purse_cr", "slots_left", "overseas_slots_left"],
                        int_cols=("players_held", "overseas_held", "slots_left", "overseas_slots_left"),
                        float_cols=("salaries_cr", "purse_left_cr", "total_purse_cr"))


@stage("stg_ipl_capped_status_2027", [AUC / "player_ipl_capped_status_2027.csv"], "one row per player",
       ["player_id"], "Capped/uncapped status for the 2027 auction (official labels, Cricsheet caps, contracts).",
       {"player_id": "players(player_id)"}, private=True)
def stg_ipl_capped_status_2027(ctx):
    d = _passthrough(AUC / "player_ipl_capped_status_2027.csv", "auction_ipl", "player_ipl_capped_status_2027.csv",
                     ["player_id", "player", "nationality", "indian", "last_intl_appearance_any",
                      "bcci_central_contract", "ipl_2027_status_derived"],
                     int_cols=("player_id",), bool_cols=("indian", "bcci_central_contract"))
    s = d.ipl_2027_status_derived.astype("string").str.lower()
    d["capped_2027"] = np.where(s.str.startswith("uncapped"), "uncapped",
                                np.where(s.str.startswith("capped"), "capped", "unknown"))
    d["capped_2027"] = d.capped_2027.astype("string")
    return d.dropna(subset=["player_id"]).drop_duplicates("player_id")


@stage("stg_team_needs_2027", [AUC / "team_needs_2027.csv"], "one row per IPL team", ["team"],
       "Squad composition after retentions and remaining needs for IPL 2027.", private=True)
def stg_team_needs_2027(ctx):
    d = read_csv(AUC / "team_needs_2027.csv")
    d = d.drop(columns=[c for c in ("basis", "sources", "derived", "retrieved_at") if c in d.columns])
    for c in d.columns:
        if d[c].dtype == object:
            d[c] = d[c].astype("string")
    return _with_src(d, rel(AUC / "team_needs_2027.csv"), cat_licence("auction_ipl", "team_needs_2027.csv"))


@stage("stg_auction_pool_2027", [AUC / "auction_pool_2027_candidates.csv"], "one row per candidate",
       ["candidate_id"], "Likely IPL 2027 auction pool (released players and recent unsold players).",
       {"player_id": "players(player_id)"}, private=True)
def stg_auction_pool_2027(ctx):
    d = _passthrough(AUC / "auction_pool_2027_candidates.csv", "auction_ipl", "auction_pool_2027_candidates.csv",
                     ["player", "player_id", "nationality", "overseas", "pool_reason", "released_by_2027",
                      "last_ipl_season", "last_ipl_team", "last_ipl_fee_lakh", "on_2025_mega_list",
                      "withdrawal_ban_flag", "capped_status_2027", "last_auction_outcome", "last_auction_season"],
                     int_cols=("player_id", "last_ipl_season", "last_auction_season"),
                     float_cols=("last_ipl_fee_lakh",),
                     bool_cols=("overseas", "on_2025_mega_list", "withdrawal_ban_flag"))
    d.insert(0, "candidate_id", np.arange(1, len(d) + 1, dtype="int64"))
    return d


CTX_FORM = S / "auction_context" / "context_player_form_2024_2026.csv"
CTX_LEAGUES = S / "auction_context" / "context_league_summary.csv"


@stage("stg_context_player_form", [CTX_FORM, CTX_LEAGUES], "one row per player and context league",
       ["cricsheet_key", "league"],
       "T20 form 2024-2026 in 12 context leagues not in master (PSL, Hundred, ILT20, LPL, BPL, Super Smash, ...).",
       {"player_id": "players(player_id)"})
def stg_context_player_form(ctx):
    d = read_csv(CTX_FORM)
    lg = read_csv(CTX_LEAGUES)
    names = dict(zip(lg.code, lg.league))
    ck = _cricsheet_map()
    out = pd.DataFrame({"player_id": _int(d.cricsheet_key.map(ck).where(lambda s: s.notna(), d.player_id)),
                        "cricsheet_key": d.cricsheet_key.astype("string"), "player_name": d.player_name.astype("string"),
                        "league": d.league.astype("string"), "league_name": d.league.map(names).astype("string"),
                        "matches": d.matches.astype("int64"), "runs": d.runs.astype("int64"),
                        "balls": d.balls.astype("int64"), "dismissals": d.dismissals.astype("int64"),
                        "wickets": d.wickets.astype("int64"), "balls_bowled": d.balls_bowled.astype("int64"),
                        "runs_conceded": d.runs_conceded.astype("int64"), "window": d.window.astype("string")})
    return _with_src(out.drop_duplicates(["cricsheet_key", "league"]),
                     "scouts/auction_context/context_player_form_2024_2026.csv (Cricsheet league zips)",
                     C.LICENCE["cricsheet"])


WORKLOAD = S / "availability_injuries" / "player_workload_12m.csv"


@stage("stg_player_workload_12m", [WORKLOAD], "one row per IPL-relevant player", ["player_id"],
       "All-format workload in the 12 and 3 months to 21 Nov 2026.", {"player_id": "players(player_id)"})
def stg_player_workload_12m(ctx):
    return _passthrough(WORKLOAD, "availability_injuries", "player_workload_12m.csv",
                        ["player_id", "matches_12m", "balls_faced_12m", "balls_bowled_12m", "matches_3m",
                         "allfmt_matches_12m", "allfmt_balls_bowled_12m", "last_match_date_in_master"],
                        int_cols=("player_id", "matches_12m", "balls_faced_12m", "balls_bowled_12m", "matches_3m",
                                  "allfmt_matches_12m", "allfmt_balls_bowled_12m")).drop_duplicates("player_id")


# ====================================================================== runner
def run(ctx: Context):
    cache = ctx.out_dir / "_staging_cache"
    fp_path = cache / "fingerprints.json"
    old = load_json(fp_path, {}) or {}
    new = {}
    for name, inputs, fn in STAGES:
        t0 = __import__("time").time()
        fp = fingerprint(inputs)
        cpath = cache / f"{name}.parquet"
        if not ctx.force and old.get(name) == fp and cpath.exists():
            df = read_parquet(cpath)
            how = "cached"
        else:
            df = fn(ctx)
            cache.mkdir(parents=True, exist_ok=True)
            df.to_parquet(cpath, index=False)
            how = "built"
        new[name] = fp
        ctx.put(name, df)
        ctx.input_files[name] = [str(p) for p in inputs]
        ctx.timings[name] = __import__("time").time() - t0
        log(f"staging {name}: {len(df):,} rows ({how})")
    save_json(fp_path, new)
