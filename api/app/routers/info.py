"""Fixtures (UC8) and About (sources, licences, known limits; PRD v2 section 6). No model, guests too."""
from __future__ import annotations

import datetime as dt
import re
from urllib.parse import urlsplit
from functools import lru_cache

from fastapi import APIRouter, Query

from app.data.warehouse import page_warehouse
from app.db import connection
from app.stats.duck import pages_backend

router = APIRouter(prefix="/api")


def _site(url: str | None) -> str | None:
    """'https://www.cricket.com.au/matches/...' -> 'cricket.com.au'."""
    host = urlsplit(url).hostname if url else None
    return host.removeprefix("www.") if host else None


def _page_venues() -> dict[int, int]:
    """Warehouse venue_id -> venue_id of the stat pages, by name. The two databases number venues differently.
    Empty when the app database is down: the list then shows no venue links.
    With PAGES_BACKEND=duckdb the stat pages read the warehouse, so each venue ID maps to itself."""
    if pages_backend() == "duckdb":
        rows = page_warehouse().query(
            "SELECT venue_id FROM venues WHERE venue_id IN (SELECT venue_id FROM ref_fixtures)", max_rows=None).rows
        return {int(r[0]): int(r[0]) for r in rows}
    try:
        with connection(timeout=5) as conn:
            pages = {r["n"]: int(r["venue_id"]) for r in conn.execute(
                "SELECT n, MIN(venue_id) AS venue_id FROM (SELECT lower(alias) AS n, venue_id FROM venue_aliases "
                "UNION SELECT lower(name), venue_id FROM venues) x GROUP BY n HAVING COUNT(DISTINCT venue_id) = 1")}
    except Exception:  # noqa: BLE001
        return {}
    names = page_warehouse().query(
        "SELECT v.venue_id, v.name FROM core_venue v WHERE v.venue_id IN (SELECT venue_id FROM ref_fixtures)",
        max_rows=None).rows
    return {int(i): pages[n.lower()] for i, n in names if n and n.lower() in pages}


@router.get("/fixtures")
def fixtures(league: str | None = Query(None, max_length=10), days: int = Query(60, ge=1, le=400),
             include_past: bool = False) -> dict:
    """Upcoming men's T20 fixtures from official sites (ref_fixtures). Team and venue links are shown with
    their confidence; placeholders (TBC teams) are labelled."""
    wh = page_warehouse()
    today = dt.date.today().isoformat()
    until = (dt.date.today() + dt.timedelta(days=days)).isoformat()
    where = "match_date <= :until" + (" AND league = :league" if league else "") + (
        "" if include_past else " AND match_date >= :today")
    params = {"until": until} | ({"league": league} if league else {}) | ({} if include_past else {"today": today})
    rows = wh.query(
        f"""
        SELECT fixture_id, league, season_key, match_date, local_start_time, match_no, stage, is_placeholder,
               team1_name, team2_name, team1_id, team2_id, team_link_confidence, venue_name, venue_id,
               venue_link_confidence, source_url, source
        FROM ref_fixtures
        WHERE {where}
        ORDER BY match_date, local_start_time, fixture_id
        """, params, max_rows=None).dicts()
    pages = _page_venues()
    for r in rows:
        r["page_venue_id"] = pages.get(r["venue_id"])
        r["source"] = _site(r.get("source_url"))  # the data side's file names never go to the page
    leagues = wh.query("SELECT league, COUNT(*) AS n, MIN(match_date) AS first, MAX(match_date) AS last "
                       "FROM ref_fixtures GROUP BY league ORDER BY MIN(match_date)").dicts()
    return {"today": today, "fixtures": rows, "leagues": leagues,
            "note": "From public fixture lists; each row links to its source. Placeholder rows have teams to be "
                    "confirmed."}


SOURCES = [
    {"name": "Cricsheet", "use": "Ball-by-ball data for all 9 competitions (IT20 = non-official T20 internationals)", "licence": "ODC-BY 1.0",
     "url": "https://cricsheet.org"},
    {"name": "cricreadR (R package)", "use": "Line, length, shot type and wagon wheel values, and some commentary",
     "licence": "MIT (package); the values come from ESPNcricinfo", "url": None},
    {"name": "Wikipedia", "use": "Player roles, rule history and text in search answers", "licence": "CC BY-SA 4.0",
     "url": "https://en.wikipedia.org"},
    {"name": "Wikidata", "use": "Dates of birth, nationality", "licence": "CC0 1.0", "url": "https://www.wikidata.org"},
    {"name": "cricketboundary.com", "use": "Measured boundary sizes", "licence": "CC BY-NC",
     "url": "https://cricketboundary.com"},
    {"name": "ESPNcricinfo", "use": "Commentary, match reports and previews: text search only, short quotes "
     "with a link; never stored in the database", "licence": "Private (all rights reserved)",
     "url": "https://www.espncricinfo.com"},
    {"name": "MCC Laws of Cricket and ICC playing conditions", "use": "Rule answers, short quotes with the clause "
     "number", "licence": "MCC and ICC copyright", "url": "https://www.lords.org/mcc/the-laws-of-cricket"},
    {"name": "IPL (iplt20.com)", "use": "2027 retentions, releases and purse for the mock auction",
     "licence": "Personal use only; shown in summary", "url": "https://www.iplt20.com"},
    {"name": "Public fixture lists (league sites and score sites)", "use": "Fixtures", "licence": "Facts only, "
     "with a link to each source", "url": None},
    {"name": "ERA5 (Copernicus) through Open-Meteo, and NASA POWER", "use": "Hourly weather and dew estimates for venues",
     "licence": "Copernicus licence; Open-Meteo CC BY 4.0; NASA open data", "url": "https://open-meteo.com"},
    {"name": "GeoNames", "use": "Place coordinates", "licence": "CC BY 4.0", "url": "https://www.geonames.org"},
    {"name": "OpenStreetMap", "use": "Ground coordinates and boundary estimates", "licence": "ODbL 1.0",
     "url": "https://www.openstreetmap.org"},
]

# Limits with no number in them. The lines with numbers are made from SQL in about_numbers() (rule 7).
STATIC_LIMITS = [
    "SMAT, the Vitality Blast and non-official T20Is have almost no match commentary.",
    "There are no Afghanistan matches (Cricsheet does not publish them). The Indian state leagues have facts "
    "and scorecards only, with no ball-by-ball data.",
    "Commentary tags are rule-based and have no gold set yet. The app says \"mentioned in commentary\", "
    "never \"measured\".",
    "Dew is estimated from reanalysis weather (ERA5 or NASA POWER), not measured at the ground.",
    "Under 30 balls, a number has a \"low sample\" label. Rankings use shrunk rates.",
]

COVERAGE_SQL = """
SELECT COALESCE(LEFT(CAST(b.match_date AS VARCHAR), 4), 'all') AS yr, COUNT(*) AS balls,
       COUNT(l.pitch_line) AS line_balls, COUNT(l.wagon_zone) AS wagon_balls,
       COUNT(*) FILTER (WHERE b.bowl_kind = 'unknown') AS no_style_balls,
       COUNT(DISTINCT b.bowler_id) FILTER (WHERE b.bowl_kind = 'unknown') AS no_style_bowlers
FROM core_ball b LEFT JOIN ball_locations l ON l.delivery_id = b.delivery_id
WHERE NOT b.is_super_over
GROUP BY GROUPING SETS ((), (LEFT(CAST(b.match_date AS VARCHAR), 4)))
"""

SMAT_SQL = """
SELECT m.season_key, COUNT(*) AS matches
FROM core_match_context m JOIN competitions c ON c.competition_id = m.competition_id
WHERE c.short_name = 'SMAT' GROUP BY m.season_key ORDER BY m.season_key
"""


def pct(part: int, whole: int) -> float:
    return round(100.0 * part / whole, 1) if whole else 0.0


def _season_start(key: str) -> int | None:
    return int(key[:4]) if re.fullmatch(r"\d{4}-\d{2}", key or "") else None


@lru_cache
def warehouse_numbers() -> dict | None:
    """Coverage, bowler style and SMAT seasons from the warehouse. Read once per process: the data version is too
    (app.data.version), so a new snapshot needs an API restart and then gives new numbers. None when it fails."""
    try:
        wh = page_warehouse()
        years = {r["yr"]: r for r in wh.query(COVERAGE_SQL, max_rows=None).dicts()}
        smat = [(r["season_key"], int(r["matches"])) for r in wh.query(SMAT_SQL, max_rows=None).dicts()]
    except Exception:  # noqa: BLE001 - the About page still shows its sources and the other limits
        return None
    cal = sorted(y for y in years if y != "all" and y.isdigit())
    def row(y: str) -> dict:
        r = years[y]
        return {"year": y, "balls": int(r["balls"]), "line_pct": pct(r["line_balls"], r["balls"]),
                "wagon_pct": pct(r["wagon_balls"], r["balls"]), "no_style_pct": pct(r["no_style_balls"], r["balls"]),
                "no_style_bowlers": int(r["no_style_bowlers"])}
    return {"all": row("all"), "recent": [row(y) for y in cal[-2:]], "smat": smat}


def smat_text(smat: list[tuple[str, int]], last: int = 4) -> str | None:
    """The last `last` SMAT seasons by start year, with the seasons in that range that have no match."""
    starts = {_season_start(k): (k, n) for k, n in smat if _season_start(k) is not None}
    if not starts:
        return None
    top = max(starts)
    window = range(top - last + 1, top + 1)
    have = [f"{starts[y][0]} has {starts[y][1]:,}" for y in window if y in starts]
    missing = [f"{y}-{(y + 1) % 100:02d}" for y in window if y not in starts]
    text = "SMAT ball-by-ball matches by season: " + ", ".join(have) + "."
    if missing:
        text += " " + " and ".join(missing) + (" has" if len(missing) == 1 else " have") + " no ball-by-ball data."
    return text


def _app_numbers() -> dict:
    """Page data dates and the active auction pool from the app database. Empty when the database is down."""
    from app.auction import pool as pool_mod

    try:
        with connection(timeout=5) as conn:
            pages = conn.execute("SELECT COUNT(*) AS matches, MAX(match_date)::text AS last_date FROM matches").fetchone()
            pool = pool_mod.active_pool(conn)
    except Exception:  # noqa: BLE001
        return {}
    players = pool.get("players") or []
    return {"pages": {"matches": int(pages["matches"]), "last_date": pages["last_date"]},
            "pool": {"label": pool.get("label"), "source": pool.get("source"), "players": len(players),
                     "no_data": sum(p.get("player_id") is None for p in players)}}


def about_numbers() -> dict:
    from app.routers.pages import _ask_data

    n = {"warehouse": warehouse_numbers(), "ask": _ask_data(), **_app_numbers()}
    if pages_backend() == "duckdb" and n.get("ask"):
        n["pages"] = dict(n["ask"])  # the stat pages read the warehouse: the same matches as Ask
    return n


def limits(n: dict) -> list[str]:
    out = []
    wh = n.get("warehouse")
    if wh:
        a = wh["all"]
        text = f"Line and length are known for {a['line_pct']}% of balls and the wagon wheel for {a['wagon_pct']}%."
        if wh["recent"]:
            text += " Recent seasons have less: " + ", ".join(
                f"{r['year']} has {r['line_pct']}% and {r['wagon_pct']}%" for r in wh["recent"]) + "."
        out.append(text)
        last = wh["recent"][-1] if wh["recent"] else None
        if last and last["no_style_pct"]:
            out.append(f"{last['no_style_pct']}% of {last['year']} balls have no bowler style "
                       f"({last['no_style_bowlers']:,} bowlers).")
        smat = smat_text(wh["smat"])
        if smat:
            out.append(smat)
    pages, ask = n.get("pages"), n.get("ask")
    if pages and ask and pages != ask:
        out.append(f"The stat pages use {pages['matches']:,} matches up to {pages['last_date']}. Ask and the game "
                   f"plan use a newer copy: {ask['matches']:,} matches up to {ask['last_date']}.")
    pool = n.get("pool")
    if pool and pool["players"]:
        what = ("the official IPL list of 3 Dec 2026" if pool["source"] != "derived"
                else "made by Crease from past auctions, not the official list")
        out.append(f"The 2027 auction pool is {what} ({pool['players']:,} players). {pool['no_data']:,} of them have "
                   "no match in our data and are marked 'no match data in Crease'. Prices are ranges, not promises.")
    return out + STATIC_LIMITS


@router.get("/about")
def about() -> dict:
    """Sources, licences and known limits. Every number in a limit comes from SQL (about_numbers)."""
    n = about_numbers()
    return {"sources": SOURCES, "limits": limits(n), "numbers": n}
