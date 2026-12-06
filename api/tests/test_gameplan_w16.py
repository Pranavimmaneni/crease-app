"""W-16 (plan v3): a T20I plan has no IPL frame; pitch facts and field templates carry their labels; the likely XI of
a national opponent comes from the announced squad; the pickers list national teams and upcoming fixtures."""
import datetime
import json

import pytest

from app.gameplan import agent as ga
from app.gameplan import context
from app.gameplan import inputs as gi
from app.gameplan import rules_plan as rp
from tests.test_gameplan import _plan_for
from tests.test_stats_agent import FakeProvider
from tests.warehouse_fixture import needs_warehouse, warehouse

pytestmark = needs_warehouse

INDIA, SRI_LANKA, RAJKOT, DATE = 157, 168, 77, "2026-12-22"


def sl_announced():
    """Stand-in announced squad: the 15 Sri Lanka players with the most T20I balls in 2026 (from SQL)."""
    rows = warehouse().query("""
SELECT pm.player_id FROM core_player_match pm WHERE pm.team_id = :t AND pm.competition_id = 1
  AND pm.match_date >= '2026-01-01' AND pm.match_date < :d
GROUP BY pm.player_id ORDER BY COUNT(*) DESC, pm.player_id LIMIT 15""", {"t": SRI_LANKA, "d": DATE}).rows
    return {"ids": {r[0] for r in rows}, "size": 16, "unmapped": ["Unmapped Player"], "file": "test.csv"}


@pytest.fixture(scope="module")
def t20i_inputs():
    return gi.get_gameplan_inputs(INDIA, RAJKOT, DATE, own_team_id=SRI_LANKA, wh=warehouse())


def test_rules_text_has_no_ipl_frame_for_a_t20i():
    t20i = ga.rules_text("T20I", "Sri Lanka")
    assert "IPL team" not in t20i and "analyst of Sri Lanka" in t20i and "T20 International" in t20i
    assert "IPL team" in ga.rules_text("IPL") and ga.RULES == ga.rules_text("IPL")
    assert "IPL team" not in ga.rules_text("T20I")


def test_frame_of_a_national_team_is_t20i():
    assert context.frame(warehouse(), INDIA, SRI_LANKA) == {"competition": "T20I", "opponent_international": True}
    assert context.frame(warehouse(), 22, 32)["competition"] == "IPL"  # CSK v MI


def test_t20i_plan_prompt_and_payload(t20i_inputs):
    x = t20i_inputs
    assert x["frame"]["competition"] == "T20I"
    p = FakeProvider([[("submit_plan", _plan_for(x))]])
    r = ga.make_plan(INDIA, RAJKOT, DATE, p, inputs=x, labels={"opponent": "India", "own_team": "Sri Lanka"})
    system = " ".join(p.chats[0]["system"])
    assert "IPL team" not in system and "T20 International" in system
    payload = json.loads(p.chats[0]["user"].split("\n", 1)[1])
    assert payload["match"]["competition"] == "T20I"
    assert payload["venue"]["past_reports"]["label"] == context.PAST_REPORTS_LABEL
    assert payload["field_templates"] and all(f["label"] == context.FIELD_TEMPLATE_LABEL
                                              for f in payload["field_templates"])
    assert r.status == "ok"
    assert "IPL team" not in json.dumps(r.plan)


def _conditions(x):
    body = _plan_for(x)
    return body, next(i for i in body["items"] if i["type"] == "conditions")


def test_pitch_fact_and_field_template_need_their_labels(t20i_inputs):
    x = t20i_inputs
    rules = rp.build_rules_plan(x)
    field_id = x["field_templates"][0]["evidence_id"]
    cases = [
        (["venue:reports"], "The pitch was rated very good.", "past reports at this venue"),
        (["venue:reports"], "Past reports at this venue rate the pitch very good.", None),
        ([field_id], "Set a deep square leg for the pull.", "field template"),
        ([field_id], "Use the field template with a deep square leg.", None),
        (["venue:ground"], "This ground suits an IPL team that bats deep.", "no IPL team frame"),
    ]
    for cites, text, problem in cases:
        body, cond = _conditions(x)
        cond["evidence_ids"] = ["venue:ground"] + [c for c in cites if c != "venue:ground"]
        cond["text"] = text
        r = ga.review_plan(body, x, rules)
        why = " ".join(" ".join(k["problems"]) for k in r.rejected if "conditions" in k["id"])
        if problem:
            assert problem in why, (text, why)
        else:
            assert not why, (text, why)


def test_ipl_frame_words_are_fine_in_an_ipl_plan():
    x = gi.get_gameplan_inputs(22, 70, "2026-05-01", wh=warehouse())
    assert x["frame"]["competition"] == "IPL"
    body, cond = _conditions(x)
    cond["text"] = "This ground suits an IPL team that bats deep."
    r = ga.review_plan(body, x, rp.build_rules_plan(x))
    assert not [k for k in r.rejected if "conditions" in k["id"]]


def test_likely_xi_of_a_national_side_comes_from_the_announced_squad():
    sq = sl_announced()
    xi = gi.get_likely_xi(SRI_LANKA, DATE, wh=warehouse(), announced=sq)
    assert xi["squad_source"] == "announced squad (test.csv)"
    assert len(xi["players"]) == 11 and all(p["player_id"] in sq["ids"] for p in xi["players"] + xi["bench"])
    assert xi["squad_unmatched"] == 1 and "no data in our sources" in xi["note"]


def test_past_reports_are_before_the_date():
    r = context.past_reports(warehouse(), RAJKOT, "2023-01-01")
    assert r["label"] == "past reports at this venue"
    assert r["icc_ratings"] and all(x["date"] < "2023-01-01" for x in r["icc_ratings"])


def test_pickers_list_national_teams_and_upcoming_fixtures():
    from app.routers.gameplan import picker_options

    o = picker_options(warehouse())
    groups = {t["name"]: t.get("group") for t in o["teams"]}
    assert groups.get("Sri Lanka") == "T20I" and groups.get("India") == "T20I"
    assert "IPL" in groups.values()
    venue_ids = {v["venue_id"] for v in o["venues"]}
    today = datetime.date.today().isoformat()
    for f in o["fixtures"]:
        assert f["team1_id"] and f["team2_id"] and f["venue_id"] in venue_ids and f["date"] >= today
