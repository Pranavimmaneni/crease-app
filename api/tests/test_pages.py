"""Page endpoints: shapes, filters, errors and safety."""
import pytest

from tests.conftest import IPL_2021_24, needs_db, one

pytestmark = needs_db


@pytest.mark.parametrize("url", [
    "/api/meta", "/api/home", "/api/featured", "/api/venues", "/api/venues/64", "/api/players/669",
    "/api/players/669/batting", "/api/players/669/batting/wagon", "/api/players/669/batting/pitch-map",
    "/api/players/1238/bowling", "/api/players/1238/bowling/pitch-map", "/api/players/1238/bowling/vs-batters",
    "/api/matchups/3374",
])
def test_endpoints_answer(client, url):
    assert client.get(url).status_code == 200


def test_bad_filters_are_refused(client):
    assert client.get("/api/players/669/batting", params={"comp": "XYZ"}).status_code == 422
    assert client.get("/api/players/669/batting", params={"from": 2024, "to": 2021}).status_code == 422
    assert client.get("/api/players/1238/bowling/pitch-map", params={"hand": "X"}).status_code == 422


def test_unknown_ids_are_404(client, db):
    missing = one(db, "SELECT MAX(player_id) + 1 FROM players")
    assert client.get(f"/api/players/{missing}/batting").status_code == 404
    assert client.get("/api/venues/999999").status_code == 404


def test_search_text_is_never_sql(client, db):
    before = one(db, "SELECT COUNT(*) FROM players")
    r = client.get("/api/search", params={"q": "'; DROP TABLE players; --"})
    assert r.status_code == 200
    assert one(db, "SELECT COUNT(*) FROM players") == before


def test_filters_narrow_the_data(client):
    everything = client.get("/api/players/669/batting").json()["summary"]["balls"]
    ipl = client.get("/api/players/669/batting", params=IPL_2021_24).json()["summary"]["balls"]
    assert 0 < ipl < everything


def test_season_range_adds_up(client):
    # Views store sums, so two season ranges add up to the joined range.
    a = client.get("/api/players/669/batting", params={"comp": "IPL", "from": 2021, "to": 2022}).json()["summary"]
    b = client.get("/api/players/669/batting", params={"comp": "IPL", "from": 2023, "to": 2024}).json()["summary"]
    both = client.get("/api/players/669/batting", params=IPL_2021_24).json()["summary"]
    assert (a["runs"] + b["runs"], a["balls"] + b["balls"]) == (both["runs"], both["balls"])


def test_home_has_four_cards(client):
    cards = client.get("/api/home", params=IPL_2021_24).json()["cards"]
    assert [c["kind"] for c in cards] == ["form", "weak_spot", "bowler_edge", "venue"]


def test_home_card_empty_state(client):
    # Kohli has never played in the BBL, so the weak-spot card has no value.
    cards = client.get("/api/home", params={"comp": "BBL"}).json()["cards"]
    weak = next(c for c in cards if c["kind"] == "weak_spot")
    assert weak["value"] is None and weak["compare_balls"] == 0


def test_venue_list_is_grouped_by_competition(client):
    groups = client.get("/api/venues").json()["competitions"]
    assert [g["comp"] for g in groups] == ["T20I", "IPL", "SMAT", "BBL", "CPL", "VB"]
    assert all(g["venues"] for g in groups)
