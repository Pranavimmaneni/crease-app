"""The player pool for one fixture, the default teams (H2H and GL), swaps, and the India pool list (W-22).

Sources: the fixture from `ref_fixtures`; the squads only from the mapped squad file (squads.py); every number from
SQL on the warehouse (points.py), with data before the match date only. No model.
The pool of a fixture is cached for each data version and squad file.
"""
from __future__ import annotations

import datetime as dt
from functools import lru_cache
from zoneinfo import ZoneInfo

from app.data.version import data_version
from app.data.warehouse import Warehouse, page_warehouse
from app.fantasy import charts as ch
from app.fantasy import confirmed as cf
from app.fantasy import team as tm
from app.fantasy.points import history_points, in_list, match_counts, roles_as_of
from app.fantasy.rules import COMPONENTS, POINT_PARTS, load_rules, rules_label
from app.fantasy.squads import NO_SOURCE, file_stamp, load_squads

LAST_N = 10          # projection window: the last 10 matches (all T20 competitions in the data)
MIN_MATCHES = 3      # under 3 matches: "no data", not in the default team
GL_MIN_MATCHES = 6   # GL score only from 6 matches
LEAGUE_OF_COMPETITION = {4: "BBL", 9: "SA20", 1: "T20I"}
NO_DATA_FEW = "no data: fewer than 3 matches in our data"
PROJECTION_TEXT = ("Projection = average fantasy points in the last 10 matches (all T20 competitions in our data). "
                   "Floor = 20th percentile. Ceiling = 80th percentile. GL score = ceiling, only with 6 or more "
                   "matches.")
INDIA_POOL_NOTE = "India has not named its T20I squad. This is a pool of players, not a team."
CONFIRMED_NOTE = "The teams named the playing XIs at the toss. The default team uses only these 22 players."
# Fixed page texts (plan W-34). Numbers are never in these texts.
TEXTS = {
    "credits": "No credit budget. Your app's credits can force 1-3 swaps. Use Swap.",
    "disclaimer": ("For fun and learning only. This is not betting advice and not a tip. Crease is not part of "
                   "Dream11 or any fantasy app. A projection is an estimate from past matches; a player can score "
                   "0 or much more."),
    "squads": "Squads come from the announced squad lists only. The playing XI is named at the toss.",
}


class FixtureError(LookupError):
    pass


def fixture(fixture_id: int, wh: Warehouse | None = None) -> dict:
    wh = wh or page_warehouse()
    rows = wh.query("""
SELECT f.fixture_id, f.league, f.competition_id, f.season_key, f.match_date, f.local_start_time, f.match_no,
       f.team1_name, f.team2_name, f.team1_id, f.team2_id, f.venue_name, f.venue_id, f.source_url,
       v.city AS venue_city, v.country AS venue_country
FROM ref_fixtures f LEFT JOIN venues v ON v.venue_id = f.venue_id
WHERE f.fixture_id = :f AND f.row_type = 'match' AND NOT f.is_placeholder""",
                    {"f": int(fixture_id)}).dicts()
    if not rows:
        raise FixtureError(f"No fixture {fixture_id}.")
    return rows[0]


# The fixture lists give the start time in the time zone of the ground (source note, upcoming_fixtures.csv).
TZ_OF_COUNTRY = {"India": "Asia/Kolkata", "South Africa": "Africa/Johannesburg"}
TZ_OF_AUSTRALIAN_CITY = {"Perth": "Australia/Perth", "Adelaide": "Australia/Adelaide", "Brisbane": "Australia/Brisbane",
                         "Carrara": "Australia/Brisbane", "Hobart": "Australia/Hobart", "Launceston": "Australia/Hobart",
                         "Melbourne": "Australia/Melbourne", "Geelong": "Australia/Melbourne",
                         "Sydney": "Australia/Sydney", "Canberra": "Australia/Sydney"}


def ground_tz(city: str | None, country: str | None) -> str | None:
    if country == "Australia":
        return TZ_OF_AUSTRALIAN_CITY.get(city or "")
    return TZ_OF_COUNTRY.get(country or "")


def start_time(fx: dict) -> dict:
    """The start time as the fixture list gives it (ground time), its time zone and the same moment in UTC.
    No time zone for the ground = no UTC time (the page then shows the ground time only)."""
    local, tz = fx.get("local_start_time"), ground_tz(fx.get("venue_city"), fx.get("venue_country"))
    utc = None
    if local and tz:
        try:
            hh, mm = (int(x) for x in str(local).split(":")[:2])
            day = dt.date.fromisoformat(str(fx["match_date"])[:10])
            utc = (dt.datetime(day.year, day.month, day.day, hh, mm, tzinfo=ZoneInfo(tz))
                   .astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        except (ValueError, KeyError):
            utc = None
    return {"ground_time": local, "ground_tz": tz, "utc": utc}


COMP_SHORT = {1: "T20I", 2: "IPL", 3: "SMAT", 4: "BBL", 5: "CPL", 6: "T20 Blast", 7: "T20I (non-official)", 8: "MLC",
              9: "SA20"}


def _join_words(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def venue_view(fx: dict, wh: Warehouse) -> dict | None:
    """Matches at the ground before the match date, by competition (SQL). When the fixture's own competition has
    no match there, a note says where the venue numbers come from."""
    if fx.get("venue_id") is None:
        return None
    rows = wh.query("""
SELECT m.competition_id, COUNT(*) AS matches FROM matches m
WHERE m.venue_id = :v AND m.match_date < :d GROUP BY m.competition_id ORDER BY COUNT(*) DESC, m.competition_id""",
                    {"v": int(fx["venue_id"]), "d": str(fx["match_date"])[:10]}).dicts()
    by_comp = [{"competition": COMP_SHORT.get(r["competition_id"], str(r["competition_id"])),
                "matches": int(r["matches"])} for r in rows]
    own = COMP_SHORT.get(fx["competition_id"], fx["league"])
    note = None
    if not any(r["competition_id"] == fx["competition_id"] for r in rows):
        ground = "Chepauk" if fx["venue_id"] == 49 else fx["venue_name"]
        others = [r["competition"] for r in sorted(by_comp, key=lambda r: (r["competition"] != "IPL", r["competition"]))]
        note = (f"No {own} match was played at {ground} before. "
                + (f"Venue numbers are from {_join_words(others)} matches." if others
                   else "We have no match at this ground."))
    return {"venue_id": fx["venue_id"], "name": fx["venue_name"], "city": fx.get("venue_city"),
            "matches_before": by_comp, "note": note}


def next_fixture_id(today: str | None = None, wh: Warehouse | None = None) -> int:
    """The first BBL fixture on or after today where both teams are in the squad file."""
    wh = wh or page_warehouse()
    today = today or dt.date.today().isoformat()
    squads = load_squads("BBL")
    for r in wh.query("""
SELECT fixture_id, team1_name, team2_name FROM ref_fixtures
WHERE competition_id = 4 AND row_type = 'match' AND NOT is_placeholder AND match_date >= :today
ORDER BY match_date, fixture_id""", {"today": today}).dicts():
        if r["team1_name"] in squads and r["team2_name"] in squads:
            return r["fixture_id"]
    raise FixtureError("No coming BBL fixture with both squads in the squad file.")


def _player(row: dict, side: str, team: str, counts: dict, roles: dict, hist: dict) -> dict:
    pid = row["player_id"]
    base = {"player_id": pid, "name": row["player"], "side": side, "team": team, "is_captain": row["is_captain"],
            "role": None, "n_matches": 0, "last_match_date": None, "last_competition": None, "last5": [],
            "projection": None, "floor": None, "ceiling": None, "gl_score": None, "label": row["label"]}
    if pid is None:
        return base
    c = counts.get(pid) or {}
    n = int(c.get("n_matches") or 0)
    points = [h["total"] for h in hist.get(pid, [])]
    base.update({
        "role": (roles.get(pid) or {}).get("role") or "BAT",
        "n_matches": n, "last_match_date": str(c["last_match_date"])[:10] if c.get("last_match_date") else None,
        "last_competition": COMP_SHORT.get(c.get("last_competition_id"), c.get("last_competition")),
        "last5": points[:5],
        **tm.projection(points, n, min_matches=MIN_MATCHES, gl_min_matches=GL_MIN_MATCHES),
    })
    if n < MIN_MATCHES:
        base["label"] = NO_DATA_FEW
    return base


def _players_for(ids: list[int], before: str, rules: dict, wh: Warehouse) -> tuple[dict, dict, dict]:
    if not ids:
        return {}, {}, {}
    counts = match_counts(ids, before, wh=wh)
    roles = roles_as_of(ids, before, rules=rules, wh=wh)
    hist: dict[int, list[dict]] = {}
    for h in history_points(ids, before, LAST_N, rules=rules, wh=wh):  # newest first for each player
        hist.setdefault(h["player_id"], []).append(h)
    return counts, roles, hist


@lru_cache(maxsize=32)
def _pool_cached(fixture_id: int, version: str, squad_stamp: str) -> dict:
    """The precomputed file when its key matches (precompute.py), else the SQL now."""
    from app.fantasy import precompute as pc
    data = pc.read_json(pc.pool_path(fixture_id, version, squad_stamp))
    if data and data.get("data_version") == version and data.get("fixture", {}).get("fixture_id") == fixture_id:
        return pc.pool_from_file(data)
    return compute_pool(fixture_id, version)


def compute_pool(fixture_id: int, version: str) -> dict:
    wh = page_warehouse()
    rules = load_rules()
    fx = fixture(fixture_id, wh)
    league = LEAGUE_OF_COMPETITION.get(fx["competition_id"], fx["league"])
    squads = load_squads(league)
    missing = [t for t in (fx["team1_name"], fx["team2_name"]) if t not in squads]
    if missing:
        raise FixtureError(f"No squad rows for {', '.join(missing)} in the squad file.")
    before = str(fx["match_date"])
    rows = [(r, side, fx[f"{side}_name"]) for side in ("team1", "team2") for r in squads[fx[f"{side}_name"]]]
    ids = sorted({r["player_id"] for r, _, _ in rows if r["player_id"] is not None})
    counts, roles, hist = _players_for(ids, before, rules, wh)
    players = [_player(r, side, team, counts, roles, hist) for r, side, team in rows]
    data_to = wh.query("SELECT MAX(match_date) FROM matches WHERE match_date < :d", {"d": before}).scalar()
    return {"fixture": fx, "as_of": before, "data_to": str(data_to) if data_to else None,
            "data_version": version, "players": players, "start": start_time(fx), "venue": venue_view(fx, wh),
            "history": _history_view(hist, wh)}


HIST_KEYS = ("match_id", "match_date", "team_id", "role") + COMPONENTS + POINT_PARTS + ("total",)


def _history_view(hist: dict[int, list[dict]], wh: Warehouse) -> dict[int, list[dict]]:
    """Each player's last matches (newest first) with the counts, the points and the match facts (SQL)."""
    match_ids = sorted({h["match_id"] for hs in hist.values() for h in hs})
    info: dict[int, dict] = {}
    if match_ids:
        ids_sql, prm = in_list("m", match_ids)
        for r in wh.query(f"""
SELECT m.match_id, m.competition_id, m.team1_id, m.team2_id, t1.name AS team1, t2.name AS team2, v.name AS venue
FROM matches m LEFT JOIN teams t1 ON t1.team_id = m.team1_id LEFT JOIN teams t2 ON t2.team_id = m.team2_id
LEFT JOIN venues v ON v.venue_id = m.venue_id WHERE m.match_id IN ({ids_sql})""", prm).dicts():
            info[r["match_id"]] = r
    out: dict[int, list[dict]] = {}
    for pid, hs in hist.items():
        rows = []
        for h in hs:
            m = info.get(h["match_id"], {})
            own_is_1 = h["team_id"] == m.get("team1_id")
            rows.append({**{k: h.get(k) for k in HIST_KEYS}, "match_date": str(h["match_date"])[:10],
                         "competition": COMP_SHORT.get(m.get("competition_id"), None),
                         "team": m.get("team1") if own_is_1 else m.get("team2"),
                         "opponent": m.get("team2") if own_is_1 else m.get("team1"), "venue": m.get("venue")})
        out[pid] = rows
    return out


def get_pool(fixture_id: int) -> dict:
    """The cached pool. Do not change the dict: build new dicts for answers."""
    return _pool_cached(int(fixture_id), data_version(), file_stamp())


# ---------------------------------------------------------------- answers

def _side_names(fx: dict) -> dict:
    return {"team1": fx["team1_name"], "team2": fx["team2_name"]}


def _team_view(by_id: dict, ids: list[int] | None, captain, vice, rules: dict) -> dict | None:
    if ids is None:
        return None
    players = [by_id[i] for i in ids]
    return {"player_ids": list(ids), "captain": captain, "vice_captain": vice,
            "projected_points": tm.team_total(players, captain, vice, lambda p: p["projection"],
                                              rules["multipliers"]),
            "gl_points": tm.team_total(players, captain, vice, tm.gl_pick_score, rules["multipliers"]),
            "role_counts": tm.role_counts(players), "side_counts": tm.side_counts(players),
            "no_data_players": [i for i in ids if by_id[i]["projection"] is None]}


def role_rule_text(rules: dict) -> str:
    r = rules["roles"]
    return (f"Role = Crease role from the last {r['window_matches']} matches before the match date. "
            f"WK: kept wicket in 1 or more of them. "
            f"BOWL: {r['bowl_min_balls_per_match']} or more legal balls a match, and an average batting position of "
            f"{r['low_order_avg_position_from']} or more (or did not bat). "
            f"AR: {r['ar_min_balls_per_match']} or more legal balls a match, and a higher batting position. "
            "BAT: all others. "
            "Your fantasy app can give a different role.")


def _rules_view(rules: dict, max_per_side: int) -> dict:
    return {"version": rules["version"], "label": rules_label(rules), "role_limits": rules["team"]["role_limits"],
            "max_per_side": max_per_side, "max_per_side_allowed": rules["team"]["max_per_side_allowed"],
            "multipliers": rules["multipliers"], "projection": PROJECTION_TEXT, "role_rule": role_rule_text(rules)}


def _public_players(pool: dict) -> list[dict]:
    return [dict(p) for p in pool["players"]]


def squad_sets(pool: dict) -> tuple[dict[str, set[int]], dict[str, int]]:
    """The player ids of each side's squad, and the count of squad rows with no player_id."""
    ids = {"team1": set(), "team2": set()}
    unmapped = {"team1": 0, "team2": 0}
    for p in pool["players"]:
        if p["player_id"] is None:
            unmapped[p["side"]] += 1
        else:
            ids[p["side"]].add(p["player_id"])
    return ids, unmapped


def _confirmed_view(fixture_id: int) -> tuple[set[int] | None, dict | None]:
    conf = cf.get_confirmed(fixture_id)
    if not conf:
        return None, None
    ids = set(conf["team1"]) | set(conf["team2"])
    return ids, {"set_at": conf["set_at"], "team1": conf["team1"], "team2": conf["team2"],
                 "badge": "Confirmed XI", "note": CONFIRMED_NOTE}


def default_teams(fixture_id: int, max_per_side: int | None = None) -> dict:
    rules = load_rules()
    max_per_side = int(max_per_side or rules["team"]["max_per_side"])
    pool = get_pool(fixture_id)
    by_id = {p["player_id"]: p for p in pool["players"] if p["player_id"] is not None}
    limits = rules["team"]["role_limits"]
    proj = lambda p: p["projection"]  # noqa: E731
    xi, confirmed = _confirmed_view(fixture_id)
    cands = pool["players"] if xi is None else [p for p in pool["players"] if p["player_id"] in xi]
    h2h_ids = tm.best_team(cands, proj, limits, max_per_side)
    gl_ids = tm.best_team(cands, tm.gl_pick_score, limits, max_per_side)
    notes = []
    h2h = gl = None
    if h2h_ids is None:
        notes.append("Not enough players with data to make a team that keeps the team rules.")
    else:
        c, v = tm.captains([by_id[i] for i in h2h_ids], proj)
        h2h = _team_view(by_id, h2h_ids, c, v, rules)
        differ = len(set(gl_ids or []) - set(h2h_ids))
        same = gl_ids is None or differ < 2
        g_ids = h2h_ids if same else gl_ids
        gc, gv = tm.captains([by_id[i] for i in g_ids], tm.gl_pick_score)
        gl = {**_team_view(by_id, g_ids, gc, gv, rules), "same_as_h2h": same, "differs_by": 0 if same else differ,
              "note": "GL team = H2H team (fewer than 2 players differ)." if same else None}
    n_no_data = sum(1 for p in pool["players"] if p["projection"] is None)
    if n_no_data:
        notes.append(f"{n_no_data} of {len(pool['players'])} squad players have no data. They are not in the "
                     "default team. You can swap them in.")
    players = _public_players(pool)
    for p in players:
        p["in_confirmed_xi"] = None if xi is None else p["player_id"] in xi
    rows = {k: ch.xi_range_rows(players, t["player_ids"], t["captain"], t["vice_captain"])
            for k, t in (("h2h", h2h), ("gl", gl)) if t}
    return {"fixture": pool["fixture"], "start": pool["start"], "venue": pool["venue"], "as_of": pool["as_of"],
            "data_to": pool["data_to"], "data_version": pool["data_version"], "rules": _rules_view(rules, max_per_side),
            "players": players, "h2h": h2h, "gl": gl, "notes": notes, "texts": TEXTS, "confirmed": confirmed,
            "chart_rows": rows, "charts": {k: ch.xi_range_spec(r, pool["data_to"]) for k, r in rows.items()}}


def player_last10(fixture_id: int, player_id: int) -> dict:
    """The "Last 10 matches" panel: the matches behind the projection, with counts and points (SQL, from the
    cached pool). Raises KeyError when the player is not in the two squads."""
    pool = get_pool(fixture_id)
    player = next((p for p in pool["players"] if p["player_id"] == player_id), None)
    if player is None:
        raise KeyError(player_id)
    fx = pool["fixture"]
    opponent = fx["team2_name"] if player["side"] == "team1" else fx["team1_name"]
    matches = [dict(m) for m in pool["history"].get(player_id, [])]
    rows = ch.last10_rows(matches)
    return {"fixture_id": fx["fixture_id"], "as_of": pool["as_of"], "player": dict(player), "opponent": opponent,
            "matches": matches, "n_shown": len(matches), "chart_rows": {"last10": rows},
            "charts": {"last10": ch.last10_spec(rows, pool["data_to"])},
            "note": (f"{player['label']}." if player["projection"] is None and player["label"] else None)}


def swap_team(fixture_id: int, team_ids: list[int], out_id: int, in_id: int, captain: int | None,
              vice: int | None, max_per_side: int | None = None) -> dict:
    """Raises team.SwapError (the rule and a message) when the swap breaks a rule."""
    rules = load_rules()
    max_per_side = int(max_per_side or rules["team"]["max_per_side"])
    pool = get_pool(fixture_id)
    by_id = {p["player_id"]: p for p in pool["players"] if p["player_id"] is not None}
    xi, _ = _confirmed_view(fixture_id)
    if xi is not None and in_id in by_id and in_id not in xi:
        raise tm.SwapError("confirmed_xi", "XI rule: only players in the confirmed XIs can play. "
                                           f"{by_id[in_id]['name']} is not in the XI.")
    done = tm.swap(by_id, team_ids, out_id, in_id, captain, vice, rules["team"]["role_limits"], max_per_side,
                   _side_names(pool["fixture"]))
    notes = []
    if xi is not None:
        out_of_xi = [by_id[i]["name"] for i in done["ids"] if i not in xi]
        if out_of_xi:
            notes.append(f"Not in the confirmed XI: {', '.join(out_of_xi)}. Swap them out.")
    if by_id[in_id]["projection"] is None:
        notes.append(f"{by_id[in_id]['name']}: {by_id[in_id]['label'] or NO_DATA_FEW}. "
                     "This player adds 0 to the projected points.")
    rows = ch.xi_range_rows(pool["players"], done["ids"], done["captain"], done["vice_captain"])
    return {"fixture_id": pool["fixture"]["fixture_id"], "rules": _rules_view(rules, max_per_side),
            "swapped": {"out": out_id, "in": in_id},
            "chart_rows": {"xi": rows}, "charts": {"xi": ch.xi_range_spec(rows, pool["data_to"])},
            "team": _team_view(by_id, done["ids"], done["captain"], done["vice_captain"], rules), "notes": notes}


# ---------------------------------------------------------------- India pool (list only)

INDIA_POOL_DATE = "2026-12-22"  # 1st T20I v Sri Lanka, Rajkot (ref_fixtures)


@lru_cache(maxsize=4)
def _india_cached(before: str, version: str) -> dict:
    wh = page_warehouse()
    rules = load_rules()
    start = (dt.date.fromisoformat(before) - dt.timedelta(days=365)).isoformat()
    rows = wh.query("""
SELECT pm.player_id, COALESCE(p.full_name, p.scorecard_name) AS name, COUNT(*) AS t20i_last_12_months, MAX(pm.match_date) AS last_t20i
FROM core_player_match pm JOIN teams t ON t.team_id = pm.team_id JOIN core_player p ON p.player_id = pm.player_id
WHERE t.name = 'India' AND t.is_international AND pm.competition_id = 1
  AND pm.match_date >= :start AND pm.match_date < :before
GROUP BY pm.player_id, p.full_name, p.scorecard_name""", {"start": start, "before": before}).dicts()
    ids = [r["player_id"] for r in rows]
    counts, roles, hist = _players_for(ids, before, rules, wh)
    players = []
    for r in rows:
        p = _player({"player": r["name"], "player_id": r["player_id"], "is_captain": False, "label": None},
                    "team1", "India", counts, roles, hist)
        players.append({**p, "t20i_last_12_months": r["t20i_last_12_months"], "last_t20i": r["last_t20i"]})
    players.sort(key=lambda p: (p["projection"] is None, -(p["projection"] or 0), p["name"] or ""))
    return {"as_of": before, "window": f"T20I for India from {start} to the day before {before}",
            "note": INDIA_POOL_NOTE, "players": players, "data_version": version}


def india_pool(before: str = INDIA_POOL_DATE) -> dict:
    return _india_cached(before, data_version())
