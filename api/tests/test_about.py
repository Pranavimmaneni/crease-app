"""W-38: every number on the About page comes from SQL, and this test checks it with its own queries (rule 7)."""
import re

from app.data.warehouse import page_warehouse
from app.db import connection
from app.routers import info


def _one(sql: str):
    return page_warehouse().query(sql, max_rows=None).rows[0]


def test_about_numbers_match_independent_sql(client):
    a = client.get("/api/about").json()
    text = " ".join(a["limits"])
    n = a["numbers"]
    assert n["warehouse"], "the warehouse numbers are missing"

    balls, line, wagon = _one("SELECT COUNT(*), COUNT(l.pitch_line), COUNT(l.wagon_zone) FROM core_ball b "
                              "LEFT JOIN ball_locations l USING (delivery_id) WHERE NOT b.is_super_over")
    assert f"Line and length are known for {info.pct(line, balls)}% of balls and the wagon wheel for " \
           f"{info.pct(wagon, balls)}%." in text

    year = n["warehouse"]["recent"][-1]["year"]
    yb, unknown, bowlers = _one(
        "SELECT COUNT(*), COUNT(*) FILTER (WHERE bowl_kind = 'unknown'), "
        "COUNT(DISTINCT bowler_id) FILTER (WHERE bowl_kind = 'unknown') FROM core_ball "
        f"WHERE NOT is_super_over AND LEFT(CAST(match_date AS VARCHAR), 4) = '{year}'")
    assert f"{info.pct(unknown, yb)}% of {year} balls have no bowler style ({bowlers:,} bowlers)." in text

    m = re.search(r"SMAT ball-by-ball matches by season: ([^.]+)\.", text)
    assert m, text
    for season, count in re.findall(r"(\d{4}-\d{2}) has ([\d,]+)", m.group(1)):
        (real,) = _one("SELECT COUNT(*) FROM core_match_context m JOIN competitions c USING (competition_id) "
                       f"WHERE c.short_name = 'SMAT' AND m.season_key = '{season}'")
        assert int(count.replace(",", "")) == real

    with connection() as conn:
        pages = conn.execute("SELECT COUNT(*) AS n, MAX(match_date)::text AS d FROM matches").fetchone()
    wh_n, wh_last = _one("SELECT COUNT(*), MAX(match_date) FROM matches")
    assert f"The stat pages use {pages['n']:,} matches up to {pages['d']}." in text
    assert f"{wh_n:,} matches up to {str(wh_last)[:10]}" in text

    pool = n["pool"]
    assert f"({pool['players']:,} players). {pool['no_data']:,} of them have no match in our data" in text


def test_smat_text_names_the_missing_seasons():
    t = info.smat_text([("2022-23", 44), ("2023-24", 39), ("2024-25", 8), ("2026-27", 132)])
    assert t == ("SMAT ball-by-ball matches by season: 2023-24 has 39, 2024-25 has 8, 2026-27 has 132. "
                 "2025-26 has no ball-by-ball data.")
    assert info.smat_text([]) is None


def test_limits_without_numbers_still_show_the_static_lines():
    assert info.limits({}) == info.STATIC_LIMITS
