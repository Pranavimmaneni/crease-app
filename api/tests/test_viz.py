"""Plan v4 P-1: charts made by code from SQL rows. No model, no network.

- rules: the row shape picks the chart type;
- spec + check: the values in a spec are the SQL rows; a fake value, a fake number in a text, browser maths
  or outside data -> refused (no chart);
- low sample: `_low` marks rows under 30 balls, and a wrong `_low` is refused;
- the browser theme (theme.ts) has the same colours as palette.py;
- the 4 sample charts on the real warehouse: values = a second run of the same SQL.
"""
import copy
import datetime as dt
import re
from decimal import Decimal
from pathlib import Path

import pytest

from app.viz import check, palette, rules, samples, spec
from tests.warehouse_fixture import needs_warehouse, warehouse

ROOT = Path(__file__).resolve().parents[2]

# Shapes only: these rows test the rules and the check, not cricket numbers.
BAR = [{"bowling_type": "off-spin", "strike_rate": 131.5, "balls": 812},
       {"bowling_type": "leg-spin", "strike_rate": 118.25, "balls": 22},
       {"bowling_type": "right-arm pace", "strike_rate": 140.0, "balls": 3001}]
LINE = [{"season": "2023", "runs": 639, "balls": 460}, {"season": "2024", "runs": 741, "balls": 482},
        {"season": "2025", "runs": 657, "balls": 456}]
HEAT = [{"bowling_type": k, "phase": p, "strike_rate": sr, "balls": b}
        for k, p, sr, b in [("off-spin", 1, 120.0, 40), ("off-spin", 2, 110.5, 300), ("pace", 1, 150.0, 900),
                            ("pace", 2, 130.0, 12)]]
RANGE = [{"player": "A", "floor": 12.0, "mid": 31.5, "ceiling": 58.0},
         {"player": "B", "floor": 4.0, "mid": 18.0, "ceiling": 44.5}]


def datas(s: dict) -> list[list[dict]]:
    return [node["values"] for _, node in check._walk(s) if isinstance(node, dict) and set(node) == {"values"}]


def records(s: dict) -> list[dict]:
    return [rec for values in datas(s)[:1] for rec in values]  # every layer has the same data


# ---------------------------------------------------------------- rules

@pytest.mark.parametrize("rows,kind", [(BAR, "bar"), (LINE, "line"), (HEAT, "heatmap"), (RANGE, "range")])
def test_the_row_shape_picks_the_chart(rows, kind):
    assert rules.shape(rows).kind == kind


def test_rules_refuse_what_does_not_fit():
    assert rules.shape(BAR[:1]).kind is None  # 1 row
    assert rules.shape(BAR, kind="donut").kind is None  # not on the allowed list
    many = [{"season": "2024", "team": f"T{i}", "runs": i} for i in range(9)]
    assert "8 series" in rules.shape(many).why
    assert rules.shape([{"a": "x", "b": "y"}, {"a": "z", "b": "w"}]).kind is None  # no number
    assert rules.shape(BAR, kind="scatter").kind is None  # scatter needs 2 numbers
    pts = [{"player": "A", "average": 30.5, "strike_rate": 140.0}, {"player": "B", "average": 25.0, "strike_rate": 150.0}]
    assert rules.shape(pts).kind is None and rules.shape(pts, kind="scatter").kind == "scatter"


def test_ids_are_never_drawn_and_phase_is_a_group():
    rows = [dict(r, player_id=i) for i, r in enumerate(BAR)]
    assert rules.shape(rows).kind == "bar"
    assert rules.role("phase", [1, 2, 3]) == "category"


# ---------------------------------------------------------------- spec values = rows

@pytest.mark.parametrize("rows", [BAR, LINE, HEAT, RANGE])
def test_spec_values_are_the_rows(rows):
    s, why = spec.make(rows, as_of=dt.date(2026, 10, 25))
    assert s is not None, why
    assert check.check(s, rows, extra_numbers=(25, 2026)) == []
    used = [c["field"] for c in s["usermeta"]["crease"]["columns"]]
    for rec in records(s):
        plain = {k: v for k, v in rec.items() if not k.startswith("_")}
        assert set(plain) == set(used)
        assert any(all(r[k] == v for k, v in plain.items()) for r in rows)
    assert "Data to 25 Oct 2026" in s["usermeta"]["crease"]["caption"]
    assert "description" in s and "config" not in s  # aria text; the theme comes from the browser


def test_decimal_and_date_values_pass():
    rows = [{"match_date": dt.date(2026, 4, d), "runs": Decimal(f"{d}.5")} for d in (1, 5, 9)]
    s = spec.build(rows)
    assert s and s["usermeta"]["crease"]["kind"] == "line" and records(s)[0]["match_date"] == "2026-04-01"


@pytest.mark.parametrize("tamper,needle", [
    (lambda s: records(s)[0].update(strike_rate=999.0), "not a SQL row"),
    (lambda s: datas(s)[-1].append({"bowling_type": "off-spin", "strike_rate": 1.0, "balls": 5}), "not a SQL row"),
    (lambda s: s.update(description="Kohli made 973 runs."), "not in the rows"),
    (lambda s: s["usermeta"]["crease"].update(title="Best of 973"), "not in the rows"),
    (lambda s: s.update(transform=[{"calculate": "datum.strike_rate * 2", "as": "x"}]), "forbidden"),
    (lambda s: s["layer"][0]["encoding"].update(x={"datum": 200}), "forbidden"),
    (lambda s: s["layer"][0]["encoding"]["x"].update(scale={"domain": [0, 400]}), "number"),
    (lambda s: s["layer"][0].update(data={"url": "https://example.com/x.json"}), "forbidden"),
    (lambda s: records(s)[1].update(_low=False), "_low is wrong"),
])
def test_a_fake_value_is_refused(tamper, needle):
    s = spec.build(BAR)
    assert s is not None and check.check(s, BAR) == []
    bad = copy.deepcopy(s)
    tamper(bad)
    problems = check.check(bad, BAR)
    assert any(needle in p for p in problems), problems


def test_a_model_title_with_a_number_not_in_the_rows_gives_no_chart():
    s, why = spec.make(BAR, title="Top 3 bowling types")
    assert s is None and "not in the rows" in why
    assert spec.build(BAR, title="Strike rate 140 v right-arm pace") is not None  # 140.0 is a row value


def test_low_sample_rows_are_marked_and_named_in_the_caption():
    s = spec.build(BAR)
    low = {r["bowling_type"]: r["_low"] for r in records(s)}
    assert low == {"off-spin": False, "leg-spin": True, "right-arm pace": False}  # 22 balls < 30
    meta = s["usermeta"]["crease"]
    assert meta["low_count"] == 1 and "under 30 balls" in meta["caption"]
    heat = spec.build(HEAT)
    assert "Dashed cells" in heat["usermeta"]["crease"]["caption"]
    assert {r["_shade"] for r in records(heat)} == {"lo", "hi"}


# ---------------------------------------------------------------- one palette, two copies

def test_the_browser_theme_has_the_palette_colours():
    ts = (ROOT / "web" / "src" / "charts" / "theme.ts").read_text(encoding="utf-8").lower()
    for mode in palette.MODES:
        block = re.search(rf"{mode}: \{{(.*?)\n  \}}", ts, re.S)
        assert block, f"no {mode} block in theme.ts"
        text = block.group(1)
        want = palette.CATEGORICAL[mode] + palette.SEQUENTIAL[mode] + palette.CELL_TEXT[mode] + \
            [palette.SURFACE[mode], palette.HIGHLIGHT[mode]] + list(palette.INK[mode].values())
        for colour in want:
            assert colour in text, f"{mode}: {colour} is not in theme.ts"
    assert palette.config("dark")["range"]["category"][0] == "#338ced"


# ---------------------------------------------------------------- real warehouse

@needs_warehouse
def test_the_4_sample_charts_come_from_sql_rows():
    wh = warehouse()
    charts = samples.charts(wh)
    assert [c["kind"] for c in charts] == ["bar", "line", "heatmap", "range"]
    again = samples.rows(wh)
    for c in charts:
        assert c["spec"] is not None, c["why"]
        assert c["spec"]["usermeta"]["crease"]["kind"] == c["kind"]
        rows = again[c["kind"]]
        recs = records(c["spec"])
        assert len(recs) == len(rows)
        for rec, row in zip(recs, rows):
            for k, v in rec.items():
                if not k.startswith("_"):
                    assert v == check.plain(row[k])


# ---------------------------------------------------------------- A's lines (A-2): no "null" text, fixed order

def test_a_low_sample_heat_map_cell_shows_no_value_text():
    rows = HEAT + [{"bowling_type": "pace", "phase": 3, "strike_rate": None, "balls": 9}]
    s = spec.build(rows)
    assert s is not None
    text = next(layer["encoding"]["text"] for layer in s["layer"] if "text" in layer["encoding"])
    assert text["condition"]["test"] == "!datum._low" and text["condition"]["field"] == "strike_rate"
    assert text["value"] == ""
    assert next(r for r in records(s) if r["phase"] == 3)["_low"] is True


def test_sort_keeps_a_fixed_order_and_the_check_reads_it():
    s = spec.build(HEAT, sort={"phase": [2, 1]})
    sorts = [layer["encoding"]["x"].get("sort") for layer in s["layer"]]
    assert sorts == [[2, 1], [2, 1]]
    bar = spec.build(BAR, sort={"bowling_type": ["right-arm pace", "off-spin", "leg-spin"]})
    assert bar["layer"][0]["encoding"]["y"]["sort"] == ["right-arm pace", "off-spin", "leg-spin"]  # not "-x"
    bad = copy.deepcopy(s)
    bad["layer"][0]["encoding"]["x"]["sort"] = [2, 1, 7]
    assert any("sort value 7" in p for p in check.check(bad, HEAT))
    bad["layer"][0]["encoding"]["x"]["sort"] = ["top 973"]
    assert any("numbers not in the rows" in p for p in check.check(bad, HEAT))
