"""Plan v4 F-1 (prep): chart rows for the fantasy page. Every number in a chart row comes from SQL rows.

The data tests check the chart values against a separate SQL path (core_player_match + match_points), not against
the pool code that made them.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.fantasy import charts as ch
from app.fantasy import pool as fp
from app.fantasy import team as tm
from app.fantasy.points import match_points
from app.routers import fantasy as fantasy_router
from tests.warehouse_fixture import has_warehouse, warehouse


def _has_squads() -> bool:
    try:
        from app.fantasy.squads import squad_file
        return squad_file().exists()
    except Exception:
        return False


needs_data = pytest.mark.skipif(not (has_warehouse() and _has_squads()),
                                reason="needs the DuckDB snapshot and squads_upcoming_mapped.csv")
needs_wh = pytest.mark.skipif(not has_warehouse(), reason="needs the DuckDB snapshot")
OPENER = 75
NOT_VALUES = {"order", "player_id", "match_id", "n_matches"}  # ids and the drawing order, not chart values


def numbers(rows: list[dict]) -> set:
    return {v for r in rows for k, v in r.items()
            if k not in NOT_VALUES and isinstance(v, (int, float)) and not isinstance(v, bool)}


# ---------------------------------------------------------------- no data needed

def _p(pid, proj, n, side="team1"):
    return {"player_id": pid, "name": f"P{pid}", "team": "T", "role": "BAT", "side": side, "projection": proj,
            "floor": None if proj is None else proj - 10, "ceiling": None if proj is None else proj + 20,
            "n_matches": n}


def test_xi_range_rows_copy_values_and_mark_low_sample():
    players = [_p(1, 40.0, 10), _p(2, 55.5, 5), _p(3, None, 1), _p(4, 30.0, 6)]
    out = ch.xi_range_rows(players, [1, 2, 3, 4], captain=2, vice=1)
    rows = out["rows"]
    assert [r["player_id"] for r in rows] == [2, 1, 4] and [r["order"] for r in rows] == [1, 2, 3]
    assert out["no_data"] == ["P3"]
    by = {r["player_id"]: r for r in rows}
    assert by[2]["low_sample"] and not by[4]["low_sample"] and not by[1]["low_sample"]  # under 6 matches only
    assert (by[2]["tag"], by[1]["tag"], by[4]["tag"]) == ("C", "VC", None)
    for p in players[:2] + players[3:]:
        r = by[p["player_id"]]
        assert (r["floor"], r["projection"], r["ceiling"]) == (p["floor"], p["projection"], p["ceiling"])
    assert numbers(rows) <= {v for p in players for v in (p["floor"], p["projection"], p["ceiling"])}


def test_last10_rows_oldest_first():
    panel = [{"match_id": 3, "match_date": "2026-03-01", "total": 50},
             {"match_id": 2, "match_date": "2026-02-01", "total": -2},
             {"match_id": 1, "match_date": "2026-01-01", "total": 70}]
    out = ch.last10_rows(panel)
    assert [(r["order"], r["match_id"], r["total"]) for r in out["rows"]] == [(1, 1, 70), (2, 2, -2), (3, 3, 50)]
    assert out["low_sample"] is True
    assert ch.last10_rows([])["rows"] == []


def test_backtest_rows_full_and_short_forms_and_floor():
    summary = {k: {"mean": m, "median": m + 1} for k, m in (("ours", 600.0), ("hindsight", 900.0),
                                                           ("career_xi", 560.0))}
    full = {"summary": summary, "matches": [
        {"match_id": 9, "match_date": "2026-01-25", "team1": "A", "team2": "B", "usable": True,
         "ours": {"actual_points": 630.5}, "hindsight": {"actual_points": 810.5},
         "career_xi": {"actual_points": 677.0}},
        {"match_id": 8, "match_date": "2026-01-24", "team1": "A", "team2": "C", "usable": False}]}
    short = {"summary": summary, "matches": [
        {"match_id": 9, "match_date": "2026-01-25", "team1": "A", "team2": "B", "usable": True,
         "ours_points": 630.5, "hindsight_points": 810.5, "career_xi_points": 677.0}]}
    for bt in (full, short):
        out = ch.backtest_rows(bt)
        assert [(r["key"], r["mean"], r["median"]) for r in out["summary"]] == [
            ("ours", 600.0, 601.0), ("hindsight", 900.0, 901.0), ("career_xi", 560.0, 561.0)]
        assert [(r["key"], r["points"]) for r in out["matches"]] == [
            ("ours", 630.5), ("hindsight", 810.5), ("career_xi", 677.0)]
    assert ch.backtest_rows({"summary": None, "matches": []}) == {"chart": "backtest", "summary": [], "matches": []}


# ---------------------------------------------------------------- with data

def _last10_totals(pid: int, before: str, wh) -> list[int]:
    ids = [r[0] for r in wh.query("""SELECT match_id FROM core_player_match WHERE player_id = :p AND match_date < :d
        ORDER BY match_date DESC, match_id DESC LIMIT 10""", {"p": pid, "d": before}).rows]
    by_match = {r["match_id"]: r["total"] for r in match_points(ids, wh=wh) if r["player_id"] == pid}
    return [by_match[i] for i in ids]


@needs_data
def test_xi_range_values_equal_sql():
    d = fp.default_teams(OPENER)
    wh = warehouse()
    for key in ("h2h", "gl"):
        cr = d["chart_rows"][key]
        team = d[key]
        drawn = {r["player_id"] for r in cr["rows"]}
        assert len(drawn) + len(cr["no_data"]) == 11 and drawn <= set(team["player_ids"])
        assert {r["tag"] for r in cr["rows"] if r["tag"]} <= {"C", "VC"}
    for r in d["chart_rows"]["h2h"]["rows"][:4]:
        totals = _last10_totals(r["player_id"], d["as_of"], wh)
        want = tm.projection(totals, r["n_matches"])
        assert (r["floor"], r["projection"], r["ceiling"]) == (want["floor"], want["projection"], want["ceiling"])
        assert r["floor"] <= r["projection"] <= r["ceiling"]


@needs_data
def test_last10_sparkline_values_equal_sql():
    d = fp.default_teams(OPENER)
    pid = d["h2h"]["captain"]
    panel = fp.player_last10(OPENER, pid)
    rows = panel["chart_rows"]["last10"]["rows"]
    totals = _last10_totals(pid, d["as_of"], warehouse())  # newest first
    assert [r["total"] for r in rows] == list(reversed(totals))
    assert all(r["match_date"] < d["as_of"] for r in rows)


@needs_data
def test_swap_answer_has_chart_rows_of_the_new_team():
    d = fp.default_teams(OPENER)
    ids = d["h2h"]["player_ids"]
    by_id = {p["player_id"]: p for p in d["players"] if p["player_id"] is not None}
    out_p = next(by_id[i] for i in ids if i not in (d["h2h"]["captain"], d["h2h"]["vice_captain"]))
    in_p = next(p for p in by_id.values() if p["player_id"] not in ids and p["role"] == out_p["role"]
                and p["side"] == out_p["side"] and p["projection"] is not None)
    r = fp.swap_team(OPENER, ids, out_p["player_id"], in_p["player_id"], d["h2h"]["captain"],
                     d["h2h"]["vice_captain"])
    drawn = {x["player_id"] for x in r["chart_rows"]["xi"]["rows"]}
    assert in_p["player_id"] in drawn and out_p["player_id"] not in drawn


@needs_wh
def test_backtest_chart_rows_from_the_route():
    app = FastAPI()
    app.include_router(fantasy_router.router)
    c = TestClient(app)
    d = c.get("/api/fantasy/backtest").json()
    cr = d["chart_rows"]["backtest"]
    assert [(r["key"], r["mean"]) for r in cr["summary"]] == [
        (k, d["summary"][k]["mean"]) for k in ("ours", "hindsight", "career_xi")]
    used = [m for m in d["matches"] if m["usable"]]
    assert len(cr["matches"]) == 3 * len(used)
    source = {m[f"{k}_points"] for m in used for k in ("ours", "hindsight", "career_xi")}
    assert numbers(cr["matches"]) <= source
    assert "chart_rows" not in fantasy_router.fb.backtest_result()  # the cached result is not changed


# ---------------------------------------------------------------- specs (P-1 chart core): drawn values = SQL rows

def _values(spec: dict) -> list[dict]:
    return spec["data"]["values"]


def test_specs_copy_rows_and_pass_the_chart_check():
    players = [_p(1, 40.0, 10), _p(2, 55.5, 5), _p(4, 30.0, 6)]
    rows = ch.xi_range_rows(players, [1, 2, 4], captain=2, vice=1)
    s = ch.xi_range_spec(rows, "2026-12-04")
    assert s is not None and s["usermeta"]["crease"]["kind"] == "range"
    assert [(v["player"], v["floor"], v["mid"], v["ceiling"]) for v in _values(s)] == [
        ("P2 (C) · low sample", 45.5, 55.5, 75.5), ("P1 (VC)", 30.0, 40.0, 60.0), ("P4", 20.0, 30.0, 50.0)]
    last = ch.last10_rows([{"match_id": 2, "match_date": "2026-02-01", "total": 12},
                           {"match_id": 1, "match_date": "2026-01-01", "total": 70}])
    s = ch.last10_spec(last, "2026-12-04")
    assert s is not None and [(v["match_date"], v["points"]) for v in _values(s)] == [
        ("2026-01-01", 70), ("2026-02-01", 12)]
    bt = ch.backtest_rows({"summary": {"ours": {"mean": 600.0, "median": 1}, "hindsight": {"mean": 900.0, "median": 1},
                                       "career_xi": {"mean": 560.0, "median": 1}}, "matches": []})
    s = ch.backtest_spec(bt)
    assert s is not None and [v["mean_points"] for v in _values(s)] == [600.0, 900.0, 560.0]


@needs_data
def test_page_specs_equal_the_sql_chart_rows():
    d = fp.default_teams(OPENER)
    for key in ("h2h", "gl"):
        s = d["charts"][key]
        assert s is not None, key
        assert [(v["floor"], v["mid"], v["ceiling"]) for v in _values(s)] == [
            (r["floor"], r["projection"], r["ceiling"]) for r in d["chart_rows"][key]["rows"]]
    pid = d["h2h"]["captain"]
    panel = fp.player_last10(OPENER, pid)
    totals = _last10_totals(pid, d["as_of"], warehouse())
    assert [v["points"] for v in _values(panel["charts"]["last10"])] == list(reversed(totals))


@needs_wh
def test_backtest_spec_from_the_route():
    app = FastAPI()
    app.include_router(fantasy_router.router)
    d = TestClient(app).get("/api/fantasy/backtest").json()
    s = d["charts"]["backtest"]
    assert s is not None and s["usermeta"]["crease"]["kind"] == "bar"
    assert [v["mean_points"] for v in _values(s)] == [d["summary"][k]["mean"] for k in ("ours", "hindsight", "career_xi")]
