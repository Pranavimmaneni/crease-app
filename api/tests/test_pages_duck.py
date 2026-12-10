"""The stat pages on the DuckDB warehouse (PAGES_BACKEND=duckdb, app/stats/duck.py).

Each number is checked against core_ball, the table that Ask reads, so the pages and Ask cannot disagree.
Player and venue IDs here are warehouse IDs (the older page tests use the IDs of the midterm copy on Postgres).
"""
import pytest

from app.data.warehouse import backend_name, duckdb_path, page_warehouse
from app.stats import duck, trigram

pytestmark = pytest.mark.skipif(backend_name() != "duckdb" or not duckdb_path().exists(),
                                reason="needs the DuckDB warehouse snapshot")

SURYAKUMAR, BUMRAH, KOHLI, WANKHEDE = 838, 1546, 4196, 70
IPL_2021_24 = {"comp": "IPL", "from": 2021, "to": 2024}
ALL_COMPS = ["T20I", "IPL", "SMAT", "BBL", "CPL", "VB", "IT20", "MLC", "SA20"]


@pytest.fixture(autouse=True)
def duck_pages(monkeypatch):
    monkeypatch.setenv("PAGES_BACKEND", "duckdb")


def rows(sql, params=None):
    return page_warehouse().query(sql, params or {}).rows


def test_ids_are_the_players_we_mean():
    names = dict(rows("SELECT player_id, full_name FROM players WHERE player_id IN (838, 1546, 4196)"))
    assert names == {838: "Suryakumar Yadav", 1546: "Jasprit Bumrah", 4196: "Virat Kohli"}
    assert rows("SELECT name FROM venues WHERE venue_id = 70")[0][0] == "Wankhede Stadium"


@pytest.mark.parametrize("url", [
    "/api/meta", "/api/home", "/api/featured", "/api/venues", f"/api/venues/{WANKHEDE}", f"/api/players/{SURYAKUMAR}",
    f"/api/players/{SURYAKUMAR}/batting", f"/api/players/{SURYAKUMAR}/batting/wagon",
    f"/api/players/{SURYAKUMAR}/batting/pitch-map", f"/api/players/{BUMRAH}/bowling",
    f"/api/players/{BUMRAH}/bowling/pitch-map", f"/api/players/{BUMRAH}/bowling/vs-batters",
    f"/api/matchups/{KOHLI}", "/api/search?q=kohli", "/api/about",
])
def test_endpoints_answer(client, url):
    assert client.get(url).status_code == 200


def test_bad_input_is_refused(client):
    assert client.get(f"/api/players/{SURYAKUMAR}/batting", params={"comp": "XYZ"}).status_code == 422
    assert client.get(f"/api/players/{SURYAKUMAR}/batting", params={"from": 2024, "to": 2021}).status_code == 422
    assert client.get(f"/api/players/{BUMRAH}/bowling/pitch-map", params={"hand": "X"}).status_code == 422
    assert client.get("/api/players/999999/batting").status_code == 404
    assert client.get("/api/venues/999999").status_code == 404


def test_pages_and_ask_use_the_same_matches(client):
    data = client.get("/api/meta").json()
    assert data["data"]["pages"] == data["data"]["ask"]
    assert [c["comp"] for c in data["competitions"]] == ALL_COMPS
    groups = client.get("/api/venues").json()["competitions"]
    assert [g["comp"] for g in groups] == ALL_COMPS and all(g["venues"] for g in groups)
    assert not any("newer copy" in text for text in client.get("/api/about").json()["limits"])


def test_batting_equals_core_ball(client):
    got = client.get(f"/api/players/{SURYAKUMAR}/batting").json()["summary"]
    want = rows("SELECT COUNT(*) FILTER (WHERE wides = 0), SUM(runs_batter), SUM(CASE WHEN is_four THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN is_six THEN 1 ELSE 0 END) FROM core_ball WHERE batter_id = :p AND NOT is_super_over",
                {"p": SURYAKUMAR})[0]
    assert [got["balls"], got["runs"], got["fours"], got["sixes"]] == [int(v) for v in want]


def test_bowling_equals_core_ball(client):
    got = client.get(f"/api/players/{BUMRAH}/bowling").json()["summary"]
    want = rows("SELECT COUNT(*) FILTER (WHERE is_legal), SUM(runs_batter + wides + noballs), SUM(bowler_wickets) "
                "FROM core_ball WHERE bowler_id = :p AND NOT is_super_over", {"p": BUMRAH})[0]
    assert [got["balls"], got["runs"], got["wickets"]] == [int(v) for v in want]


def test_head_to_head_equals_core_ball(client):
    top = client.get(f"/api/matchups/{KOHLI}").json()["head_to_head"][0]
    want = rows("SELECT COUNT(*) FILTER (WHERE wides = 0), SUM(runs_batter) FROM core_ball "
                "WHERE batter_id = :p AND bowler_id = :b AND NOT is_super_over", {"p": KOHLI, "b": top["player_id"]})[0]
    assert [top["balls"], top["runs"]] == [int(v) for v in want]


def test_fixture_numbers_of_the_midterm_copy_still_hold(client):
    # IPL 2021-2024 did not change after the midterm load, so the values of web/e2e/pages.spec.ts must be the same.
    bat = client.get(f"/api/players/{SURYAKUMAR}/batting", params=IPL_2021_24).json()["summary"]
    assert (bat["strike_rate"], bat["runs"], bat["balls"]) == (162.0, 1570, 969)
    bowl = client.get(f"/api/players/{BUMRAH}/bowling", params=IPL_2021_24).json()
    assert (bowl["summary"]["economy"], bowl["summary"]["balls"]) == (7.05, 961)
    death = next(p for p in bowl["by_phase"] if p["name"] == "Death")
    assert (death["economy"], death["balls"]) == (7.26, 361)
    venue = client.get(f"/api/venues/{WANKHEDE}", params=IPL_2021_24).json()["headline"]
    assert (venue["chase_wins"], venue["results"]) == (27, 45)


def test_season_ranges_add_up(client):
    url = f"/api/players/{SURYAKUMAR}/batting"
    a = client.get(url, params={"comp": "IPL", "from": 2021, "to": 2022}).json()["summary"]
    b = client.get(url, params={"comp": "IPL", "from": 2023, "to": 2024}).json()["summary"]
    both = client.get(url, params=IPL_2021_24).json()["summary"]
    assert (a["runs"] + b["runs"], a["balls"] + b["balls"]) == (both["runs"], both["balls"])
    assert 0 < both["balls"] < client.get(url).json()["summary"]["balls"]


def test_home_cards(client):
    cards = client.get("/api/home", params=IPL_2021_24).json()["cards"]
    assert [c["kind"] for c in cards] == ["form", "weak_spot", "bowler_edge", "venue"]
    assert [c["player"] for c in cards] == ["Abhishek Sharma", "Virat Kohli", "KL Rahul", "Suryakumar Yadav"]
    weak = next(c for c in client.get("/api/home", params={"comp": "BBL"}).json()["cards"] if c["kind"] == "weak_spot")
    assert weak["value"] is None and weak["compare_balls"] == 0  # Kohli has never played in the BBL
    featured = [p["full_name"] for p in client.get("/api/featured").json()["players"]]
    assert featured == ["Suryakumar Yadav", "Virat Kohli", "MS Dhoni", "Jasprit Bumrah", "Rashid Khan", "Andre Russell"]


def test_search(client):
    players = client.get("/api/search", params={"q": "sky"}).json()["players"]
    assert players[0]["player_id"] == SURYAKUMAR and players[0]["alias"] == "SKY"
    assert client.get("/api/search", params={"q": "kohli"}).json()["players"][0]["player_id"] == KOHLI
    assert client.get("/api/search", params={"q": "wankhede"}).json()["venues"][0]["venue_id"] == WANKHEDE
    before = rows("SELECT COUNT(*) FROM players")[0][0]
    assert client.get("/api/search", params={"q": "'; DROP TABLE players; --"}).status_code == 200
    assert rows("SELECT COUNT(*) FROM players")[0][0] == before


def test_page_ids_map_to_themselves(client):
    assert client.get(f"/api/gameplan/page-ids?ids={KOHLI},{BUMRAH}").json() == {
        "ids": {str(KOHLI): KOHLI, str(BUMRAH): BUMRAH}}


def test_sql_translation_and_trigrams():
    assert duck.translate("SELECT 1 WHERE a = %(pid)s AND q <%% b") == "SELECT 1 WHERE a = $pid AND q <% b"
    assert trigram.trigrams("Kohli") == ["  k", " ko", "koh", "ohl", "hli", "li "]
    q = frozenset(trigram.trigrams("kohli"))
    assert trigram.word_similarity(q, trigram.trigrams("Virat Kohli")) == 1.0
    assert trigram.word_similarity(frozenset(trigram.trigrams("koh")), trigram.trigrams("Virat Kohli")) == 0.75
