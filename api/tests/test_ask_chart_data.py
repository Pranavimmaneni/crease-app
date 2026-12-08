"""A-1 chart data for Ask answers: the chart kind follows the rules, and every chart value is in the SQL rows.
No model. The gate part uses only dev questions (rule 9: held-out questions stay out of test sets)."""
import csv
from pathlib import Path

import pytest

from app.ask import chart_data as cd
from tests.warehouse_fixture import needs_warehouse, warehouse

GATE = Path(__file__).resolve().parents[2] / "eval" / "gate_30.csv"

# dev gate questions and the chart kind each must get (None = table only)
GATE_KINDS = {
    "Q007": "bar", "Q012": "bar", "Q020": "bar", "Q029": "bar", "Q041": "bar",
    "Q056": "bar", "Q065": "bar", "Q140": "bar", "Q145": "bar",
    "Q027": None,  # best figures: all 3 rows have 6 wickets, so bars say nothing
    "Q042": None, "Q092": None,  # 1 row
    "Q084": None,  # 0 rows
}


def _dev_rows():
    with GATE.open(encoding="utf-8") as f:
        return {r["qid"]: r for r in csv.DictReader(f) if r["split"] == "dev"}


def test_gate_kinds_use_only_dev_questions():
    dev = _dev_rows()
    assert set(GATE_KINDS) <= set(dev)
    assert len(GATE_KINDS) >= 10


@needs_warehouse
@pytest.mark.parametrize("qid", sorted(GATE_KINDS))
def test_gate_question_gets_the_right_chart_and_values_from_rows(qid):
    row = _dev_rows()[qid]
    res = warehouse().query(row["expected_sql"], max_rows=200)
    chart = cd.chart_for(res.columns, res.rows, sql=row["expected_sql"])
    kind = chart["kind"] if chart else None
    assert kind == GATE_KINDS[qid]
    if chart:
        assert cd.check(chart, res.columns, res.rows) == []
        assert len(chart["rows"]) == min(len(res.rows), cd.MAX_BARS)


@needs_warehouse
def test_gate_measures_follow_order_by():
    dev = _dev_rows()
    want = {"Q007": "runs", "Q012": "wickets", "Q056": "avg_first_innings", "Q065": "economy", "Q140": "strike_rate"}
    for qid, measure in want.items():
        res = warehouse().query(dev[qid]["expected_sql"], max_rows=200)
        chart = cd.chart_for(res.columns, res.rows, sql=dev[qid]["expected_sql"])
        assert chart["roles"]["value"]["field"] == measure, qid


def test_bar_low_sample_marks_follow_balls():
    cols = ["bowling_team", "legal_balls", "runs", "economy"]
    rows = [["A", 21, 12, 3.43], ["B", 79, 53, 4.03], ["C", 30, 25, 5.0]]
    chart = cd.chart_for(cols, rows, sql="SELECT ... ORDER BY economy")
    assert chart["kind"] == "bar" and chart["sample"]["field"] == "legal_balls"
    assert [r["low_sample"] for r in chart["rows"]] == [True, False, False]  # 30 balls is not low
    assert cd.check(chart, cols, rows) == []


def test_line_for_season_and_number():
    cols = ["season", "runs", "balls"]
    rows = [["2024", 741, 500], ["2022", 341, 290], ["2023", 639, 460]]
    chart = cd.chart_for(cols, rows)
    assert chart["kind"] == "line"
    assert [r["season"] for r in chart["rows"]] == ["2022", "2023", "2024"]  # time order
    assert chart["roles"]["time"]["type"] == "ordinal" and "series" not in chart["roles"]
    assert cd.check(chart, cols, rows) == []


def test_line_with_a_short_series_column():
    cols = ["team", "season", "wins"]
    rows = [[t, s, w] for t, s, w in [("CSK", "2023", 10), ("CSK", "2024", 7), ("MI", "2023", 9), ("MI", "2024", 4)]]
    chart = cd.chart_for(cols, rows)
    assert chart["kind"] == "line" and chart["roles"]["series"]["field"] == "team"
    assert cd.check(chart, cols, rows) == []


def test_heatmap_for_two_categories_in_a_grid():
    cols = ["pitch_line", "pitch_length", "wickets"]
    rows = [[a, b, n] for a, b, n in [("OFF", "GOOD", 141), ("OFF", "FULL", 60), ("STUMPS", "GOOD", 118),
                                       ("STUMPS", "FULL", 70)]]
    chart = cd.chart_for(cols, rows)
    assert chart["kind"] == "heatmap"
    assert {chart["roles"]["x"]["field"], chart["roles"]["y"]["field"]} == {"pitch_line", "pitch_length"}
    assert cd.check(chart, cols, rows) == []


def test_two_unique_text_columns_are_a_record_list_not_a_heatmap():
    cols = ["team", "opponent", "match_date", "runs"]
    rows = [["Zimbabwe", "Gambia", "2024-10-23", 344], ["Austria", "Hungary", "2026-06-28", 322],
            ["Nepal", "Mongolia", "2023-09-27", 314], ["India", "Bangladesh", "2024-10-12", 297]]
    chart = cd.chart_for(cols, rows)
    assert chart["kind"] == "bar" and chart["roles"]["category"]["field"] == "team"


def test_joined_label_when_no_column_is_unique():
    cols = ["team", "opponent", "runs"]
    rows = [["A", "X", 200], ["A", "Y", 190], ["B", "X", 180]]
    chart = cd.chart_for(cols, rows)
    assert chart["kind"] == "bar" and [r["label"] for r in chart["rows"]] == ["A · X", "A · Y", "B · X"]
    assert cd.check(chart, cols, rows) == []


def test_range_for_floor_mid_ceiling():
    cols = ["player", "floor", "mid", "ceiling"]
    rows = [["P1", 20.5, 41.0, 77.5], ["P2", 12.0, 30.5, 60.0]]
    chart = cd.chart_for(cols, rows)
    assert chart["kind"] == "range" and chart["roles"]["high"]["field"] == "ceiling"
    assert cd.check(chart, cols, rows) == []


@pytest.mark.parametrize("cols,rows", [
    (["batter", "runs"], [["A", 10]]),  # 1 row
    (["batter", "name"], [["A", "x"], ["B", "y"]]),  # no number
    (["batter", "runs"], [["A", 10], ["B", 10]]),  # all equal
    (["season", "runs"], [["2024", 10], ["2024", 12]]),  # 2 values for one point
    (["player_id", "t20i_capped"], [[1, True], [2, False]]),  # ids and flags are not numbers to chart
])
def test_no_chart(cols, rows):
    assert cd.chart_for(cols, rows) is None


def test_check_finds_a_value_that_is_not_in_the_rows():
    cols = ["batter", "runs"]
    rows = [["A", 10], ["B", 20]]
    chart = cd.chart_for(cols, rows)
    chart["rows"][0]["runs"] = 11
    assert cd.check(chart, cols, rows)
    chart = cd.chart_for(cols, rows)
    chart["rows"][1]["made_up"] = 3
    assert cd.check(chart, cols, rows)


def test_many_rows_show_the_first_bars_and_say_so():
    cols = ["batter", "runs"]
    rows = [[f"B{i}", 100 - i] for i in range(30)]
    chart = cd.chart_for(cols, rows)
    assert len(chart["rows"]) == cd.MAX_BARS and chart["note"] == f"first {cd.MAX_BARS} of 30 rows"


def test_viz_fields_give_one_number_and_the_sample():
    cols = ["bowling_team", "legal_balls", "runs", "economy"]
    rows = [["A", 21, 12, 3.43], ["B", 79, 53, 4.03]]
    assert cd.viz_fields(cd.chart_for(cols, rows)) == ["bowling_team", "economy", "legal_balls"]
    heat = cd.chart_for(["a", "b", "n"], [["x", "p", 1], ["x", "q", 2], ["y", "p", 3], ["y", "q", 4]])
    assert cd.viz_fields(heat) == ["a", "b", "n"]


@needs_warehouse
@pytest.mark.parametrize("qid", ["Q007", "Q036", "Q065", "Q140", "Q145"])
def test_spec_for_gate_rows_passes_both_checks(qid):
    row = _dev_rows()[qid]
    res = warehouse().query(row["expected_sql"], max_rows=200)
    spec = cd.spec_for(res.columns, res.rows, sql=row["expected_sql"])
    meta = spec["usermeta"]["crease"]
    assert meta["kind"] == "bar" and meta["rows"] == min(len(res.rows), cd.MAX_BARS)
    if qid == "Q140":
        assert "First 25 of 81 rows." in meta["caption"]
    if qid == "Q065":
        assert meta["low_count"] > 0 and "low sample" in meta["caption"]


def test_spec_for_line_and_no_chart():
    spec = cd.spec_for(["season", "runs", "balls"], [["2022", 341, 290], ["2023", 639, 460], ["2024", 741, 500]])
    assert spec["usermeta"]["crease"]["kind"] == "line"
    assert cd.spec_for(["batter", "runs"], [["A", 10]]) is None


def test_route_adds_a_chart_only_for_ok_answers_with_rows(monkeypatch):
    from types import SimpleNamespace

    from app.routers import ask as route
    cols, rows = ["batter", "runs", "balls"], [["A", 50, 40], ["B", 30, 20]]
    ok = SimpleNamespace(status="ok", columns=cols, rows=rows, sql=None)
    assert route.answer_chart(ok)["usermeta"]["crease"]["kind"] == "bar"
    assert route.answer_chart(SimpleNamespace(status="refused", columns=cols, rows=rows, sql=None)) is None
    assert route.answer_chart(SimpleNamespace(status="ok", columns=cols, rows=rows[:1], sql=None)) is None

    def boom(*a, **k):
        raise RuntimeError("altair")
    monkeypatch.setattr(route.chart_data, "spec_for", boom)
    assert route.answer_chart(ok) is None  # the answer still goes out, with its table
