"""W-52: the frozen forecast file and the accuracy code, on made-up data (no database, no model, no node)."""
import json
import math
import os
import stat

import pytest

from app.auction import accuracy, freeze


def _forecast():
    """3 teams, 6 players, numbers made by hand."""
    def pl(i, sr, p_sold, p50, buyers, overseas=False, capped=True, role="batter", base=0.5, last=None):
        return {"id": i, "player_id": 100 + i, "name": f"Player {chr(64 + i)}", "list_sr_no": sr, "role": role,
                "overseas": overseas, "capped": capped, "base_cr": base, "last_price_cr": last,
                "engine": {"p_sold": p_sold, "price_p10": p50 and p50 * 0.7, "price_p50": p50,
                           "price_p90": p50 and p50 * 1.4, "buyers": buyers},
                "b0": {"p_sell": p_sold, "p10": 0.5, "p50": 2.0, "p90": 4.0}}
    return {"slots": 3,
            "teams": [{"team": "AAA", "spend_cr_mean": 10.0, "bought_mean": 1.0, "slots": 1, "purse_cr": 20},
                      {"team": "BBB", "spend_cr_mean": 4.0, "bought_mean": 1.0, "slots": 1, "purse_cr": 20},
                      {"team": "CCC", "spend_cr_mean": 0.0, "bought_mean": 0.0, "slots": 1, "purse_cr": 20}],
            "players": [pl(1, 1, 0.9, 10.0, {"AAA": 0.6, "BBB": 0.3}, overseas=True, base=2.0, last=8.0),
                        pl(2, 2, 0.8, 4.0, {"BBB": 0.5, "AAA": 0.2, "CCC": 0.1}, role="bowler"),
                        pl(3, 3, 0.4, 1.0, {"CCC": 0.4}, capped=False),
                        pl(4, 4, 0.1, 0.5, {"AAA": 0.1}),
                        pl(5, 5, 0.0, None, {}),
                        pl(6, 6, 0.6, 2.0, {"CCC": 0.6}, role="keeper")]}


RESULTS = """list_sr_no,name,status,team,price_cr
1,Player A,sold,AAA,10
2,Player B,sold,CCC,8
3,Player C,unsold,,
4,Player D,not called,,
5,Player E,not called,,
6,Player F,sold,BBB,1
"""


def test_read_results_not_called_is_unsold():
    r = accuracy.read_results(RESULTS, _forecast())
    assert r[4] == {"sold": False, "team": None, "price": None}
    assert r[1] == {"sold": True, "team": "AAA", "price": 10.0}


@pytest.mark.parametrize("bad,msg", [
    (RESULTS.replace("2,Player B,sold,CCC,8", "2,Player B,gone,,"), "status"),
    (RESULTS.replace("2,Player B,sold,CCC,8", "2,Player B,sold,ZZZ,8"), "team code"),
    (RESULTS.replace("2,Player B,sold,CCC,8", "2,Player B,sold,CCC,"), "price_cr"),
    (RESULTS.replace("2,Player B,sold,CCC,8", "2,Player B,sold,CCC,99"), "0.1 to 50"),
    (RESULTS.replace("6,Player F,sold,BBB,1\n", ""), "1 missing"),
    (RESULTS + "1,Player A,sold,AAA,10\n", "twice"),
])
def test_read_results_rejects_bad_rows(bad, msg):
    with pytest.raises(accuracy.ResultsError, match=msg):
        accuracy.read_results(bad, _forecast())


def test_evaluate_hand_checked():
    fc = _forecast()
    rep = accuracy.evaluate(fc, accuracy.read_results(RESULTS, fc))
    assert rep["sold_real"] == 3
    # engine: forecast sold (>= 0.5) = 1, 2, 6; real sold = 1, 2, 6 -> F1 1.0; top 3 chances = 1, 2, 6 -> 1.0
    assert rep["sold_class"]["engine"]["f1"] == 1.0
    assert rep["sold_class"]["engine"]["precision_at_slots"] == 1.0
    brier = (0.1**2 + 0.2**2 + 0.4**2 + 0.1**2 + 0 + 0.4**2) / 6
    assert rep["sold_class"]["engine"]["brier"] == round(brier, 4)
    # price: engine 10 vs 10, 4 vs 8, 2 vs 1
    le = rep["price_log_error"]["engine"]
    assert le["n"] == 3 and le["median"] == round(math.log(2), 3)
    assert rep["price_cr_error"]["engine"]["mean"] == round((0 + 4 + 1) / 3, 3)
    # base price for player 1 is 2.0; last price falls back to base for the others
    assert rep["price_cr_error"]["last"]["n"] == 3
    assert rep["price_log_error"]["last"]["mean"] == round((abs(math.log(8 / 10)) + abs(math.log(0.5 / 8))
                                                            + abs(math.log(0.5 / 1))) / 3, 3)
    assert "overseas capped" in rep["price_log_error_by_segment"]
    assert "role: keeper" in rep["price_log_error_by_segment"]
    # buyer: 1 -> AAA first (top-1); 2 -> CCC third (top-3); 6 -> BBB not in the list
    assert rep["buyer"]["top1"] == round(1 / 3, 3) and rep["buyer"]["top3"] == round(2 / 3, 3)
    assert rep["buyer"]["probability_mean"] == round((0.6 / 0.9 + 0.1 / 0.8 + 0) / 3, 3)
    # teams: AAA 10 real, BBB 1, CCC 8
    t = {x["team"]: x for x in rep["teams"]}
    assert (t["AAA"]["spend_real_cr"], t["BBB"]["buys_real"], t["CCC"]["spend_real_cr"]) == (10, 1, 8)
    assert rep["team_spend_error_cr"] == round((0 + 3 + 8) / 3, 2)
    assert rep["top10_recall"]["engine"] == 1.0  # only 3 sold, all inside a top 10 of 6 players
    md = accuracy.report_md(rep, "Test")
    assert "| engine |" in md and "'Not called' counts as unsold" in md


def test_dummy_results_parse_and_respect_slots():
    fc = _forecast()
    text = accuracy.dummy_results(fc, seed=3)
    r = accuracy.read_results(text, fc)
    per_team = {}
    for v in r.values():
        if v["sold"]:
            per_team[v["team"]] = per_team.get(v["team"], 0) + 1
    assert all(n <= 1 for n in per_team.values())  # every team has 1 slot
    assert accuracy.dummy_results(fc, seed=3) == text  # same seed, same file


def _state():
    players = [{"id": i, "player_id": 100 + i, "name": f"Player {chr(64 + i)}", "list_sr_no": i, "set_code": "BA1",
                "role": "batter", "overseas": False, "capped": True, "base_cr": 0.5, "last_price_cr": None,
                "p_sell": 0.5, "p10": 0.5, "p50": 1.0, "p90": 2.0} for i in (1, 2)]
    return {"pool": {"pool_version": 9, "label": "t", "source": "official", "players": players, "model_card": {"a": 1}},
            "players": players, "teams": [{"team": "AAA", "slots": 2, "purse_cr": 10.0, "plan": None}],
            "rules": {"squad_max": 25}}


def test_build_joins_engine_and_b0(monkeypatch):
    def fake_engine(state, runs, first_seed):
        return {"runs": runs, "first_seed": first_seed, "violations": 0,
                "players": [{"id": p["id"], "p_sold": 0.5, "price_p10": 0.5, "price_p50": 1.2, "price_p90": 2.0,
                             "buyers": {"AAA": 0.5}} for p in state["players"]],
                "teams": [{"team": "AAA", "spend_cr_mean": 1.2, "bought_mean": 1.0}]}
    monkeypatch.setattr(freeze, "run_engine", fake_engine)
    fc = freeze.build(_state(), runs=5, first_seed=11)
    assert fc["seeds"] == {"runs": 5, "first_seed": 11}
    assert fc["slots"] == 2 and fc["teams"][0]["purse_cr"] == 10.0
    assert fc["players"][0]["engine"]["price_p50"] == 1.2 and fc["players"][0]["b0"]["p50"] == 1.0
    assert fc["metrics"] == accuracy.METRICS and set(fc["baselines"]) == {"B0", "base", "last"}
    assert len(fc["pool"]["sha256"]) == 64 and len(fc["inputs"]["plans_sha256"]) == 64


def test_build_refuses_derived_pool(monkeypatch):
    s = _state()
    s["pool"]["source"] = "derived"
    with pytest.raises(ValueError, match="official list only"):
        freeze.build(s)


def test_write_is_read_only_and_never_overwrites(tmp_path):
    fc = {"made_at": "2026-12-06T10:00:00+00:00", "players": []}
    path = freeze.write(fc, tmp_path)
    assert json.loads(path.read_text(encoding="utf-8")) == fc
    assert not os.stat(path).st_mode & stat.S_IWRITE
    with pytest.raises(FileExistsError):
        freeze.write(fc, tmp_path)
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD)  # let pytest clean up
