"""A-2 player plan charts: the Suryavanshi pack gives 4 main charts, and every chart number is its pack cell.
No model."""
import copy

import pytest

from app.gameplan import plan_charts as pc
from app.gameplan.player_plan import build_player_pack
from app.gameplan.player_writer import model_payload
from tests.warehouse_fixture import needs_warehouse

pytestmark = needs_warehouse


@pytest.fixture(scope="module")
def pack():
    return build_player_pack(1566, 168, 77, "2026-12-22")  # Suryavanshi v Sri Lanka at Rajkot


def test_four_main_charts_and_values_equal_pack_cells(pack):
    out = pc.plan_charts(pack)
    assert [c["kind"] for c in out["charts"]] == ["heatmap", "bar", "heatmap", "line"]
    assert [c["id"] for c in out["more"]] == ["pp_chart:length"]
    for c in out["charts"] + out["more"]:
        assert c["rows"], c["id"]
        assert pc.check(c, pack) == [], c["id"]


def test_heatmap_hollow_cells_have_no_rate(pack):
    heat = pc.kind_phase_heatmap(pack)
    low = [r for r in heat["rows"] if r["balls"] < pc.LOW_SAMPLE]
    assert low and all(r["low_sample"] and r["sr"] is None for r in low)
    assert all(r["sr"] is not None for r in heat["rows"] if r["balls"] >= pc.LOW_SAMPLE)
    assert "unknown" not in {r["kind"] for r in heat["rows"]}  # 0 balls: no row
    assert len(heat["rows"]) == 3 * len(heat["order"]["kind"])  # a full grid


def test_dismissal_counts_add_up_to_his_outs(pack):
    bar = pc.dismissal_bar(pack)
    assert sum(r["outs"] for r in bar["rows"]) == pack["sections"]["3_dismissals"]["outs"]
    assert [r["outs"] for r in bar["rows"]] == sorted((r["outs"] for r in bar["rows"]), reverse=True)


def test_zones_say_how_many_balls_have_location_data(pack):
    z = pc.zones_bar(pack)
    assert {r["bowling"] for r in z["rows"]} == {"pace", "spin"}
    assert "balls with location data" in z["caption"]


def test_venue_par_points_match_the_innings(pack):
    line = pc.venue_par_line(pack)
    v = pack["sections"]["7_venue"]
    t20i = [r for r in line["rows"] if r["series"] == "T20I"]
    assert sum(r["innings"] for r in t20i) == v["par_t20i"]["innings"]
    assert [r["year"] for r in t20i] == v["par_t20i"]["years"]


def test_model_payload_does_not_get_the_by_year_rows(pack):
    payload = model_payload(pack, [], "T20I")
    assert "by_year" not in str(payload)


def test_check_finds_a_changed_value(pack):
    heat = copy.deepcopy(pc.kind_phase_heatmap(pack))
    i = next(i for i, r in enumerate(heat["rows"]) if r["sr"] is not None)
    heat["rows"][i]["sr"] += 1
    assert pc.check(heat, pack)
    bar = copy.deepcopy(pc.dismissal_bar(pack))
    bar["rows"][0]["extra"] = 5  # a number with no pack source
    assert pc.check(bar, pack)


def test_no_location_data_gives_no_zone_chart(pack):
    p = copy.deepcopy(pack)
    for g in ("pace", "spin"):
        p["sections"]["4_zones"][g] = {"balls": 0, "zones": []}
    assert pc.zones_bar(p) is None
    assert len(pc.plan_charts(p)["charts"]) == 3


def test_viz_fields_for_the_plan_charts(pack):
    from app.ask.chart_data import viz_fields
    out = pc.plan_charts(pack)
    assert [viz_fields(c) for c in out["charts"]] == [
        ["kind", "phase", "sr", "balls"], ["kind", "outs"], ["zone", "bowling", "run_share_pct"],
        ["year", "series", "average"]]


def test_specs_pass_p1_checks_and_keep_the_pack_values(pack):
    out = pc.specs(pack)
    assert [c["spec"]["usermeta"]["crease"]["kind"] for c in out["charts"]] == ["heatmap", "bar", "heatmap", "line"]
    heat = out["charts"][0]["spec"]
    values = heat["data"]["values"]
    cells = {(r["kind"], r["phase"]): r for r in pc.kind_phase_heatmap(pack)["rows"]}
    for v in values:
        assert v["sr"] == cells[(v["kind"], v["phase"])]["sr"] and v["_low"] == (v["balls"] < 30)
    assert "under 30 balls" in heat["usermeta"]["crease"]["caption"]
    assert [c["id"] for c in out["more"]] == ["pp_chart:length"]


def test_heatmap_spec_keeps_phase_order_and_hides_low_values(pack):
    from app.viz import check as viz_check
    heat = pc.specs(pack)["charts"][0]["spec"]
    text = next(layer["encoding"]["text"] for layer in heat["layer"] if "text" in layer["encoding"])
    assert text["condition"]["test"] == "!datum._low" and text["value"] == ""
    assert all(layer["encoding"]["x"]["sort"] == ["powerplay", "middle", "death"] for layer in heat["layer"])
    records = [{k: v for k, v in r.items() if not k.startswith("_")} for r in heat["data"]["values"]]
    chart = pc.kind_phase_heatmap(pack)
    assert viz_check.check(heat, records, extra_numbers=pc.caption_numbers(chart)) == []
    assert viz_check.check(heat, records)  # without the pack caption numbers the check refuses the date


def test_heatmap_text_is_not_wrapped_twice():
    """W-v4-1: when P's spec.py already makes the low-sample condition (5b1e00f), keep it as it is.
    A condition in a condition draws no value on any cell."""
    chart = {"kind": "heatmap", "sample": "balls", "order": {}}
    inner = {"condition": {"test": "!datum._low", "field": "sr", "type": "quantitative"}, "value": ""}
    spec = {"layer": [{"encoding": {"x": {"field": "phase"}}}, {"encoding": {"text": copy.deepcopy(inner)}}]}
    pc._order_and_hide_low(spec, chart)
    assert spec["layer"][1]["encoding"]["text"] == inner
    plain = {"layer": [{"encoding": {"text": {"field": "sr", "type": "quantitative"}}}]}
    pc._order_and_hide_low(plain, chart)
    assert plain["layer"][0]["encoding"]["text"] == {
        "condition": {"test": "!datum._low", "field": "sr", "type": "quantitative"}, "value": ""}
