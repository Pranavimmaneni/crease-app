"""Fixtures (UC8) and About (sources, licences, known limits; PRD v2 section 6). No model, guests too."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Query

from app.data.warehouse import page_warehouse

router = APIRouter(prefix="/api")


@router.get("/fixtures")
def fixtures(league: str | None = Query(None, max_length=10), days: int = Query(60, ge=1, le=400),
             include_past: bool = False) -> dict:
    """Upcoming men's T20 fixtures from official sites (ref_fixtures). Team and venue links are shown with
    their confidence; placeholders (TBC teams) are labelled."""
    wh = page_warehouse()
    today = dt.date.today().isoformat()
    until = (dt.date.today() + dt.timedelta(days=days)).isoformat()
    rows = wh.query(
        """
        SELECT fixture_id, league, season_key, match_date, local_start_time, match_no, stage, is_placeholder,
               team1_name, team2_name, team1_id, team2_id, team_link_confidence, venue_name, venue_id,
               venue_link_confidence, source_url, source
        FROM ref_fixtures
        WHERE (:league IS NULL OR league = :league) AND match_date <= :until AND (:past OR match_date >= :today)
        ORDER BY match_date, local_start_time, fixture_id
        """, {"league": league, "until": until, "today": today, "past": include_past}, max_rows=None).dicts()
    leagues = wh.query("SELECT league, COUNT(*) AS n, MIN(match_date) AS first, MAX(match_date) AS last "
                       "FROM ref_fixtures GROUP BY league ORDER BY MIN(match_date)").dicts()
    return {"today": today, "fixtures": rows, "leagues": leagues,
            "note": "From public fixture lists; each row links to its source. Placeholder rows have teams to be "
                    "confirmed."}


SOURCES = [
    {"name": "Cricsheet", "use": "Ball-by-ball data for all 9 competitions", "licence": "ODC-BY 1.0",
     "url": "https://cricsheet.org"},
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
    {"name": "ERA5 (Copernicus) and NASA POWER", "use": "Hourly weather and dew estimates for venues",
     "licence": "Copernicus licence; NASA open data", "url": "https://cds.climate.copernicus.eu"},
    {"name": "OpenStreetMap", "use": "Ground coordinates and boundary estimates", "licence": "ODbL 1.0",
     "url": "https://www.openstreetmap.org"},
]

LIMITS = [
    "Line and length are known for 17.8% of balls and the wagon wheel for 29.6%. There are none for 2025-26 yet.",
    "There are no Afghanistan matches (Cricsheet does not publish them). The Indian state leagues have facts "
    "and scorecards only, with no ball-by-ball data.",
    "About 35% of 2026 balls have no bowler style (1,622 players).",
    "The 2027 auction pool is derived until the official list is out. Prices are ranges, not promises.",
    "Commentary tags are rule-based and have no gold set yet. The app says \"mentioned in commentary\", "
    "never \"measured\".",
    "Dew is estimated from reanalysis weather (ERA5 or NASA POWER), not measured at the ground.",
    "Under 30 balls, a number has a \"low sample\" label. Rankings use shrunk rates.",
]


@router.get("/about")
def about() -> dict:
    return {"sources": SOURCES, "limits": LIMITS}
