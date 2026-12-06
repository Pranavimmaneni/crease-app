"""Fixtures (UC8) and About (sources, licences, known limits; PRD v2 section 6). No model, guests too."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Query

from app.data.warehouse import page_warehouse
from app.db import connection

router = APIRouter(prefix="/api")


def _page_venues() -> dict[int, int]:
    """Warehouse venue_id -> venue_id of the stat pages, by name. The two databases number venues differently.
    Empty when the app database is down: the list then shows no venue links."""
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
    leagues = wh.query("SELECT league, COUNT(*) AS n, MIN(match_date) AS first, MAX(match_date) AS last "
                       "FROM ref_fixtures GROUP BY league ORDER BY MIN(match_date)").dicts()
    return {"today": today, "fixtures": rows, "leagues": leagues,
            "note": "From public fixture lists; each row links to its source. Placeholder rows have teams to be "
                    "confirmed."}


SOURCES = [
    {"name": "Cricsheet", "use": "Ball-by-ball data for all 9 competitions", "licence": "ODC-BY 1.0",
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

LIMITS = [
    "Line and length are known for 32.4% of balls and the wagon wheel for 48.9%. Recent seasons have less: 2025 has "
    "16.9% and 14.0%, 2026 has 29.0% and 24.2%.",
    "SMAT, the Vitality Blast and non-official T20Is have almost no match commentary.",
    "There are no Afghanistan matches (Cricsheet does not publish them). The Indian state leagues have facts "
    "and scorecards only, with no ball-by-ball data.",
    "About 35% of 2026 balls have no bowler style (1,622 players).",
    "The 2027 auction pool is the official IPL list of 3 Dec 2026 (282 players). Players with no match in our data "
    "are marked 'no match data in Crease'. Prices are ranges, not promises.",
    "Commentary tags are rule-based and have no gold set yet. The app says \"mentioned in commentary\", "
    "never \"measured\".",
    "Dew is estimated from reanalysis weather (ERA5 or NASA POWER), not measured at the ground.",
    "Under 30 balls, a number has a \"low sample\" label. Rankings use shrunk rates.",
]


@router.get("/about")
def about() -> dict:
    return {"sources": SOURCES, "limits": LIMITS}
