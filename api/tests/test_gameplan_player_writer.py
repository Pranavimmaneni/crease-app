"""W-17 (plan v3): the player plan section 6 writer. One model call (fake here), and the code check of every line:
30 valid lines give 0 alarms, 10 bad lines give 10 alarms. Route POST /api/gameplan/player: the pack, then section 6;
the spend slot (kind player_plan), the run cache, and the pack as the fallback."""
import json
import re

import pytest

from app.gameplan import context
from app.gameplan import player_plan as pp
from app.gameplan import player_writer as pw
from app.llm.base import ModelError
from tests.test_gameplan import fake_plan_api  # noqa: F401 - the fixture is used by name
from tests.test_stats_agent import FakeProvider
from tests.warehouse_fixture import needs_warehouse, warehouse

pytestmark = needs_warehouse

TARGET, SRI_LANKA, RAJKOT, AS_OF = 1566, 168, 77, "2026-12-22"


def sl_squad():
    """Stand-in squad: the 6 Sri Lanka bowlers with the most T20I balls in 2026 (from SQL), with real names."""
    rows = warehouse().query("""
SELECT b.bowler_id, COALESCE(p.full_name, p.scorecard_name) AS name FROM core_ball b
JOIN core_player p ON p.player_id = b.bowler_id
WHERE b.bowling_team_id = :t AND b.competition_id = 1 AND b.match_date >= '2026-01-01' AND b.match_date < :d
GROUP BY b.bowler_id, name ORDER BY COUNT(*) DESC, b.bowler_id LIMIT 6""", {"t": SRI_LANKA, "d": AS_OF}).rows
    squad = [{"player": r[1], "player_id": r[0], "label": None} for r in rows]
    return {"status": "ok", "team": "Sri Lanka", "size": len(squad), "mapped": len(squad), "rows": squad}


@pytest.fixture(scope="module")
def pack():
    return pp.build_player_pack(TARGET, SRI_LANKA, RAJKOT, AS_OF, squad=sl_squad())


@pytest.fixture(scope="module")
def templates(pack):
    return context.field_templates(warehouse(), {pack["sections"]["1_snapshot"]["batting_hand"]})


@pytest.fixture(scope="module")
def checker(pack, templates):
    return pw.PlayerChecker(pack, templates, "T20I")


def _cells(pack):
    s = pack["sections"]
    for row in s["2_matchups"]["rows"]:
        for ph in row["phases"]:
            for scope in ("all", "t20i", "ipl"):
                c = ph[scope]
                if c["balls"]:
                    yield row["kind"], ph["phase_name"], c


def valid_lines(pack, templates) -> list[dict]:
    """Lines a careful writer could send: every number from the cited cell, no rate under 30 balls."""
    s = pack["sections"]
    snap = s["1_snapshot"]
    t, m12, f10, bd = snap["total"], snap["last_12_months"], snap["first_10_balls"], snap["boundary_dot"]
    death = next(p for p in snap["by_phase"] if p["phase"] == 3)
    out = [
        ("plan_a", f"He has faced {t['balls']} balls for {t['runs']} runs, with {t['outs']} outs, in the last 3 years.",
         ["pp:snap:total"]),
        ("plan_a", f"In the last 12 months he made {m12['runs']} runs from {m12['balls']} balls.", ["pp:snap:12m"]),
        ("plan_a", f"In the first 10 balls of an innings he has {f10['outs']} outs in {f10['innings']} innings.",
         ["pp:snap:first10"]),
        ("plan_b", f"He hits {bd['fours']} fours and {bd['sixes']} sixes in {bd['balls']} balls.", ["pp:snap:bdry"]),
        ("death", f"He has {death['balls']} death balls: not enough data.", ["pp:snap:phase:3"]),
    ]
    if t["balls"] >= pp.LOW_SAMPLE:
        out.append(("plan_a", f"His strike rate is {t['sr']} from {t['balls']} balls.", ["pp:snap:total"]))
    for kind, phase, c in _cells(pack):
        if c["balls"] >= pp.LOW_SAMPLE and c.get("sr_shrunk") is not None:
            out.append(("plan_a", f"Against {kind} in the {phase} his adjusted strike rate is {c['sr_shrunk']} "
                                  f"v {c['expected_sr']} expected, from {c['balls']} balls.", [c["evidence_id"]]))
        out.append(("plan_b", f"Against {kind} in the {phase}: {c['balls']} balls, {c['runs']} runs, {c['outs']} "
                              f"outs.", [c["evidence_id"]]))
    o = s["3_dismissals"]
    for how, n in (o.get("by_how") or {}).items():
        out.append(("plan_a", f"{n} of his {o['outs']} outs were {how}.", ["pp:outs"]))
    for b in s["5_options"]["bowlers"]:
        out.append(("first_over", f"{b['name']} bowls the first over at him: {b['balls']} balls and {b['wickets']} "
                                  f"wickets in the last 3 years.", [b["evidence_id"]], {"bowler_id": b["player_id"]}))
    f = templates[0]
    out.append(("field", "Use the field template and keep a fielder deep for his top zone.",
                [f["evidence_id"], "pp:zones"]))
    lines = []
    for x in out:
        kind, text, ids = x[:3]
        lines.append({"type": kind, "text": text, "evidence_ids": ids, **(x[3] if len(x) > 3 else {})})
    return lines


def bad_lines(pack, templates) -> list[dict]:
    """10 lines, each with one fault the check must find."""
    s = pack["sections"]
    t, m12 = s["1_snapshot"]["total"], s["1_snapshot"]["last_12_months"]
    low = next(c for _, _, c in _cells(pack) if 0 < c["balls"] < pp.LOW_SAMPLE)
    other = next(n for n in (t["balls"], t["runs"]) if n not in (m12["balls"], m12["runs"], m12["outs"]))
    f = templates[0]
    return [
        {"type": "plan_a", "text": f"He has faced {t['balls'] + 1} balls.", "evidence_ids": ["pp:snap:total"]},
        {"type": "plan_a", "text": f"In the last 12 months he has {other} of them.", "evidence_ids": ["pp:snap:12m"]},
        {"type": "plan_a", "text": f"Since 2024 he has faced {t['balls']} balls.", "evidence_ids": ["pp:snap:total"]},
        {"type": "plan_a", "text": "He struggles against pace.", "evidence_ids": ["pp:kind:nonsense:1:all"]},
        {"type": "plan_a", "text": "He struggles against pace.", "evidence_ids": []},
        {"type": "plan_a", "text": f"On 12 May he made {t['runs']} runs.", "evidence_ids": ["pp:snap:total"]},
        {"type": "field", "text": "Keep a deep midwicket and a long-on.", "evidence_ids": [f["evidence_id"]]},
        {"type": "plan_a", "text": "An IPL team would open with pace at him.", "evidence_ids": ["pp:snap:total"]},
        {"type": "plan_a", "text": "Bowl at 140 kph into the pitch.", "evidence_ids": ["pp:snap:total"]},
        {"type": "plan_b", "text": f"His strike rate is high in these {low['balls']} balls.",
         "evidence_ids": [low["evidence_id"]]},
    ]


def test_30_valid_lines_give_no_alarm(pack, templates, checker):
    lines = valid_lines(pack, templates)
    assert len(lines) >= 30
    alarms = {ln["text"]: checker.item(ln)[1] for ln in lines}  # all of them (61 on v2), not only 30
    assert {k: v for k, v in alarms.items() if v} == {}


def test_10_bad_lines_give_10_alarms(pack, templates, checker):
    lines = bad_lines(pack, templates)
    alarms = [checker.item(ln)[1] for ln in lines]
    assert len(lines) == 10 and all(alarms), list(zip([ln["text"] for ln in lines], alarms))
    said = " | ".join("; ".join(a) for a in alarms)
    for part in ("not in the cited cells", "no years", "unknown evidence ID", "no evidence_ids", "has a date",
                 "field template", "no IPL team frame", "no bowling speeds", "counts, not a rate"):
        assert part in said, part


def test_death_plan_and_first_over_rules(pack, checker):
    death = next(p for p in pack["sections"]["1_snapshot"]["by_phase"] if p["phase"] == 3)
    assert death["balls"] < pw.DEATH_MIN_BALLS
    assert "not enough data" in " ".join(checker.alarms("Bowl yorkers at him at the death.", ["pp:snap:phase:3"],
                                                        "death"))
    b = pack["sections"]["5_options"]["bowlers"][0]
    assert "announced squad" in " ".join(checker.alarms(f"{b['name']} bowls first.", [b["evidence_id"]],
                                                        "first_over", bowler_id=999999))
    assert "must name" in " ".join(checker.alarms("He bowls first.", [b["evidence_id"]], "first_over",
                                                  bowler_id=b["player_id"]))


def _body(pack, templates, extra=None):
    good = {ln["type"]: ln for ln in reversed(valid_lines(pack, templates))}
    t = pack["sections"]["1_snapshot"]["total"]
    return {"summary": {"text": f"He has {t['balls']} balls in the last 3 years.", "evidence_ids": ["pp:snap:total"]},
            "items": [good[k] for k in pw.TYPES] + (extra or [])}


def test_one_call_writes_a_checked_section(pack, templates):
    bad = bad_lines(pack, templates)[0]
    p = FakeProvider([[("submit_plan", _body(pack, templates, [bad]))]])
    w = pw.write_section6(pack, p, field_templates=templates, team="Sri Lanka")
    assert w.status == "ok" and w.turns == 1 and len(p.chats) == 1
    assert [it["type"] for it in w.section["items"]] == list(pw.TYPES) and w.section["missing"] == []
    assert w.rejected == [{"id": "item 6 (plan_a)", "problems": w.rejected[0]["problems"]}]
    system, user = " ".join(p.chats[0]["system"]), p.chats[0]["user"]
    assert "No years" in system and "IPL team" in system and "analyst of Sri Lanka" in system
    assert p.chats[0]["role"] == pw.ROLE and [t["name"] for t in p.chats[0]["tools"]] == ["submit_plan"]
    payload = json.loads(user.split("\n", 1)[1])
    text = json.dumps(payload)
    assert '"evidence_id"' not in text and '"player_id"' not in text and str(TARGET) not in text
    assert not re.search(r"(19|20)[0-9][0-9]-[0-9][0-9]", text)  # no dates or seasons in the payload
    assert payload["5_options"]["bowlers"][0]["bowler_id"] == pack["sections"]["5_options"]["bowlers"][0]["player_id"]


def test_too_few_good_items_gives_no_section(pack, templates):
    body = {"summary": {"text": "x", "evidence_ids": ["pp:snap:total"]}, "items": bad_lines(pack, templates)}
    w = pw.write_section6(pack, FakeProvider([[("submit_plan", body)]]), field_templates=templates)
    # 8 items are checked (MAX_ITEMS), all fail; the last 2 get one "at most 8 items" row; the summary passes
    assert w.status == "rejected" and w.section is None and len(w.rejected) == pw.MAX_ITEMS + 1
    assert w.rejected[-1]["problems"] == [f"at most {pw.MAX_ITEMS} items"]


def test_no_submit_and_model_error(pack, templates):
    w = pw.write_section6(pack, FakeProvider([]), field_templates=templates)
    assert w.status == "no_submit" and w.section is None

    class Broken:
        def __init__(self):
            self.roles = []

        def chat(self, role, **kw):
            self.roles.append(role)

            class Chat:
                def step(self):
                    raise ModelError("busy", kind="server", retryable=True)
            return Chat()
    b = Broken()
    w = pw.write_section6(pack, b, field_templates=templates)
    assert w.status == "model_error" and w.error_kind == "server" and b.roles == [pw.ROLE, pw.FALLBACK_ROLE]


# ---------------------------------------------------------------- the route

def _post_player(api, **extra):
    r = api.post("/api/gameplan/player", json={"player": str(TARGET), "opponent": str(SRI_LANKA),
                                               "venue": str(RAJKOT), "date": AS_OF, **extra},
                 headers={"X-Requested-With": "crease"})
    assert r.status_code == 200, r.text
    return [json.loads(line) for line in r.text.splitlines() if line.strip()]


@pytest.fixture
def route_api(fake_plan_api, monkeypatch, pack):
    api = fake_plan_api
    monkeypatch.setattr(api.route, "build_player_pack", lambda *a, **k: pack)
    return api


def test_route_streams_the_pack_then_a_counted_section(route_api, monkeypatch, pack, templates):
    api = route_api
    monkeypatch.setattr(api.route, "LazyProvider",
                        lambda: FakeProvider([[("submit_plan", _body(pack, templates))]]))
    events = [e for e in _post_player(api) if e["stage"] != "wait"]
    assert [e["stage"] for e in events] == ["pack", "writing", "plan"]
    assert [c["id"] for c in events[0]["charts"]["charts"]] == [  # A-2: 4 code-made charts with the pack
        "pp_chart:kind_phase", "pp_chart:outs_by_kind", "pp_chart:zones", "pp_chart:venue_par"]
    assert events[0]["competition"] == "T20I" and events[0]["pack"]["sections"]["1_snapshot"]["total"]["balls"]
    plan = events[-1]
    assert plan["counted"] is True and plan["model_used"] is True and len(plan["section6"]["items"]) == 5
    assert api.pipeline.quota_used(api.conn, 7, kind="game_plan") == 1
    assert len(api.slots) == 1 and api.slots[0].kind == "player_plan" and api.slots[0].settled
    assert api.runs[-1]["agent"] == "player_plan" and api.runs[-1]["stop"] == "ok"
    # the same plan again: from the run cache, no model, no quota, no slot
    monkeypatch.setattr(api.route, "LazyProvider", lambda: pytest.fail("a cached plan calls no model"))
    again = _post_player(api)[-1]
    assert again["cached"] is True and again["counted"] is False and again["section6"] == plan["section6"]
    assert api.pipeline.quota_used(api.conn, 7, kind="game_plan") == 1 and len(api.slots) == 1


def test_route_gives_the_pack_alone_when_the_model_fails(route_api, monkeypatch, pack, templates):
    api = route_api
    body = {"summary": {"text": "x", "evidence_ids": ["pp:snap:total"]}, "items": bad_lines(pack, templates)}
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider([[("submit_plan", body)]]))
    plan = _post_player(api)[-1]
    assert plan["section6"] is None and plan["counted"] is False and plan["reason"] == "rejected"
    assert "data pack above is complete" in plan["message"] and "not counted" in plan["message"]
    assert api.pipeline.quota_used(api.conn, 7, kind="game_plan") == 0 and api.ledger.open_slots() == 0
    # data only: no model, no slot
    monkeypatch.setattr(api.route, "LazyProvider", lambda: pytest.fail("no model call"))
    events = _post_player(api, data_only=True)
    assert [e["stage"] for e in events] == ["pack", "plan"] and events[-1]["reason"] == "data_only"
    assert len(api.slots) == 1


# plan v4 U1 / A-2: section 6 is at most 6 bullets (summary + 5 item types) of at most 20 words


def test_short_text_keeps_whole_sentences_up_to_20_words():
    two = "Open with right-arm pace at him. " + " ".join(["word"] * 12) + "."
    assert pw.short_text("Bowl short at him.") == "Bowl short at him."
    assert pw.short_text(two + " Then go wide.") == two  # 7 + 13 = 20 words; the third sentence goes
    long_first = " ".join(["word"] * 25) + "."
    assert pw.short_text(long_first) == long_first  # cannot cut: the check refuses it


def test_items_over_20_words_are_cut_or_refused(pack, checker):
    t = pack["sections"]["1_snapshot"]["total"]
    first = f"He has faced {t['balls']} balls in the last 3 years."
    card, problems = checker.item({"type": "plan_a", "evidence_ids": ["pp:snap:total"],
                                   "text": first + " " + " ".join(["Keep"] * 15) + " going."})
    assert problems == [] and card["text"] == first
    card, problems = checker.item({"type": "plan_a", "evidence_ids": ["pp:snap:total"],
                                   "text": f"He has faced {t['balls']} balls " + "and more " * 10 + "."})
    assert card is None and any("20 words" in p for p in problems)


def test_a_label_in_a_cut_sentence_is_missing(pack, templates, checker):
    f = templates[0]
    text = "Keep a fielder deep for his top zone in the first six overs of the match today. Use the field template now."
    card, problems = checker.item({"type": "field", "text": text, "evidence_ids": [f["evidence_id"], "pp:zones"]})
    assert card is None and any("field template" in p for p in problems)


def test_valid_lines_fit_20_words(pack, templates):
    assert all(len(ln["text"].split()) <= pw.MAX_WORDS for ln in valid_lines(pack, templates))


def test_rules_say_20_words():
    text = pw.RULES.format(team="Sri Lanka", player="X", death_min=30, low=30, max_words=pw.MAX_WORDS)
    assert "at most 20 words" in text and len(pw.TYPES) + 1 <= 6  # summary + one item per type
