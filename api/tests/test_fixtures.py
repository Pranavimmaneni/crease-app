"""PRD test fixtures (docs/PRD.md, "Test fixtures", IPL 2021-24). The API must return them exactly."""
from tests.conftest import IPL_2021_24, needs_db

pytestmark = needs_db

BUMRAH, SURYAKUMAR, KOHLI, WANKHEDE = 1238, 669, 3374, 64


def test_bumrah_economy(client):
    s = client.get(f"/api/players/{BUMRAH}/bowling", params=IPL_2021_24).json()["summary"]
    assert (s["economy"], s["balls"]) == (7.05, 961)


def test_bumrah_death_overs(client):
    phases = client.get(f"/api/players/{BUMRAH}/bowling", params=IPL_2021_24).json()["by_phase"]
    death = next(p for p in phases if p["phase"] == 3)
    assert (death["economy"], death["balls"]) == (7.26, 361)


def test_suryakumar_batting(client):
    s = client.get(f"/api/players/{SURYAKUMAR}/batting", params=IPL_2021_24).json()["summary"]
    assert (s["runs"], s["balls"], s["strike_rate"], s["sixes"]) == (1570, 969, 162.0, 72)


def test_kohli_batting(client):
    s = client.get(f"/api/players/{KOHLI}/batting", params=IPL_2021_24).json()["summary"]
    assert (s["runs"], s["balls"], s["strike_rate"]) == (2126, 1569, 135.5)


def test_wankhede_chasing(client):
    h = client.get(f"/api/venues/{WANKHEDE}", params=IPL_2021_24).json()["headline"]
    assert (h["matches"], h["chase_wins"]) == (45, 27)
