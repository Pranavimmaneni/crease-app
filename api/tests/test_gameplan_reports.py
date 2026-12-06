"""W-61: player plan section 9, match reports from the text index (no model).

The checks: every report is dated before the match; at most 1 quote, 14 words or fewer, no digit, and the quote is
in the story text; the empty case shows the label "no relevant report found"; section 9 never goes to the model.
The test text below is written by Crease; no ESPN text is in this file."""
import json

import pytest

from app.gameplan import player_plan as pp
from app.gameplan import reports
from app.gameplan.player_writer import model_payload
from app.rag.lean_index import index_dir
from tests.warehouse_fixture import needs_warehouse, warehouse

TARGET, SRI_LANKA, RAJKOT, AS_OF = 1566, 168, 77, "2026-12-22"  # Vaibhav Suryavanshi, 1st T20I v SL
EARLY = "2026-04-05"
has_index = pytest.mark.skipif(not (index_dir() / "manifest.json").exists(), reason="lean index not built")

TEXT = ("Rain fell in the morning. Suryavanshi drove the first ball through the covers and then pulled a short one "
        "for four more. He made 52 from 20 balls. The bowlers had no answer to the young left-hander at the top.")


def test_the_quote_check():
    assert reports.quote_problems("drove the first ball through the covers", TEXT) == []
    assert "not in the story text" in reports.quote_problems("drove the last ball over the covers", TEXT)
    assert any("digit" in p for p in reports.quote_problems("He made 52 from 20 balls", TEXT))
    long = "Suryavanshi drove the first ball through the covers and then pulled a short one for four more"
    assert any("words" in p for p in reports.quote_problems(long, TEXT))


def test_the_quote_names_him_has_no_digit_and_is_short():
    q = reports.pick_quote(TEXT, {"suryavanshi", "vaibhav"})
    assert q and "Suryavanshi" in q
    assert reports.quote_problems(q, TEXT) == []
    assert len(reports.words(q)) <= reports.QUOTE_WORDS
    # a near spelling of the name also counts; a sentence with a number never gives the quote
    assert reports.pick_quote("Sooryavanshi made 52 from 20 balls in the chase tonight.", {"suryavanshi"}) is None
    assert reports.pick_quote("Sooryavanshi hit the spinners hard and often in the chase tonight.",
                              {"suryavanshi"}).startswith("Sooryavanshi")
    assert reports.pick_quote("The match was washed out without a ball bowled.", {"suryavanshi"}) is None
    # a heading is its own sentence: the quote never runs from a heading into the next line (story text has no
    # line breaks, so "through In" marks the join)
    q = reports.pick_quote("Young Suryavanshi finds a way through In hard conditions the rest of the side failed.",
                           {"suryavanshi"})
    assert q == "Young Suryavanshi finds a way through"


def test_no_index_gives_a_label(monkeypatch):
    import app.rag.lean_index as li

    def missing():
        raise FileNotFoundError("no index")
    monkeypatch.setattr(li, "get_index", missing)
    s9 = reports.match_reports(None, TARGET, SRI_LANKA, "Sri Lanka", RAJKOT, "Rajkot", AS_OF)
    assert s9["status"] == "no_index" and s9["label"] == reports.NO_INDEX
    assert s9["items"] == [] and s9["quote"] is None


@pytest.fixture(scope="module")
def pack():
    return pp.build_player_pack(TARGET, SRI_LANKA, RAJKOT, AS_OF, squad={"status": "missing", "rows": [], "note": "test"})


@needs_warehouse
@has_index
class TestOnTheIndex:

    def _story_text(self, url):
        from app.rag.lean_index import get_index
        rows = get_index()._db().execute("SELECT text FROM chunk WHERE url = ?", (url,)).fetchall()
        return [r[0] for r in rows]

    def test_section_9_is_in_the_pack_and_cut_at_as_of(self, pack):
        s9 = pack["sections"]["9_reports"]
        assert s9["status"] in ("found", "none") and s9["label"]
        assert len(s9["items"]) <= reports.MAX_REPORTS and len(s9["background"]) <= reports.MAX_REPORTS
        for it in s9["items"] + s9["background"]:
            assert it["date"] < AS_OF
            assert it["url"].startswith("https://www.espncricinfo.com/") and it["source"] == "ESPNcricinfo"
            assert it["kind"] in ("report", "preview")
        assert all(it["why"] for it in s9["items"])

    def test_the_one_quote_passes_the_check(self, pack):
        q = pack["sections"]["9_reports"]["quote"]
        if q is None:
            pytest.skip("no quote for this player")
        assert q["words"] == len(reports.words(q["text"])) <= reports.QUOTE_WORDS
        assert q["url"].startswith("https://www.espncricinfo.com/")
        assert any(reports.quote_problems(q["text"], t) == [] for t in self._story_text(q["url"]))

    def test_a_past_as_of_shows_no_later_story(self):
        from app.rag.lean_index import get_index
        s9 = reports.match_reports(warehouse(), TARGET, SRI_LANKA, "Sri Lanka", RAJKOT, "Rajkot", EARLY)
        assert all(it["date"] < EARLY for it in s9["items"] + s9["background"])
        ix = get_index()
        import numpy as np
        rows = np.nonzero(ix._contains("player_ids", TARGET))[0]
        urls = {r[0] for i in rows for r in ix._db().execute(
            "SELECT url FROM chunk WHERE row = ? AND doc_type = 'story' AND date <> '' AND date < ?", (int(i), EARLY))}
        assert s9["stories_found"] == len(urls)

    def test_the_empty_case_shows_the_label(self):
        s9 = reports.match_reports(warehouse(), TARGET, SRI_LANKA, "Sri Lanka", RAJKOT, "Rajkot", "2010-01-01")
        assert s9["status"] == "none" and s9["label"] == reports.NO_REPORT == "no relevant report found"
        assert s9["items"] == [] and s9["background"] == [] and s9["quote"] is None and s9["stories_found"] == 0

    def test_no_report_with_the_opponent_shows_background_with_a_label(self):
        wh = warehouse()
        team = wh.query("SELECT team_id, name FROM teams WHERE name = 'Mongolia'").dicts()[0]
        venue = 1_000_000  # no venue has this ID
        s9 = reports.match_reports(wh, TARGET, team["team_id"], team["name"], venue, "nowhere", AS_OF)
        assert s9["status"] == "none" and s9["label"] == reports.NO_REPORT and s9["items"] == []
        assert s9["background"] and s9["background_label"].startswith("his newest match reports (background")

    def test_the_match_itself_comes_first(self):
        wh = warehouse()
        m = wh.query("SELECT m.match_id, m.venue_id, m.team1_id, m.team2_id FROM matches m "
                     "WHERE m.match_id = 5576").dicts()[0]  # IPL 2026, his team v Chennai
        opp = next(t for t in (m["team1_id"], m["team2_id"])
                   if wh.query("SELECT COUNT(*) FROM core_ball WHERE match_id = 5576 AND batter_id = :p "
                               "AND bowling_team_id = :t", {"p": TARGET, "t": t}).scalar())
        s9 = reports.match_reports(wh, TARGET, opp, "the opponent", m["venue_id"], "the venue", AS_OF)
        assert s9["status"] == "found"
        assert s9["items"][0]["why"] == ["match v the opponent", "at the venue"]

    def test_section_9_never_goes_to_the_model(self, pack):
        payload = json.dumps(model_payload(pack, [], "T20I"), default=str)
        s9 = pack["sections"]["9_reports"]
        assert "9_reports" not in payload and "espncricinfo" not in payload
        if s9["quote"]:
            assert s9["quote"]["text"] not in payload
