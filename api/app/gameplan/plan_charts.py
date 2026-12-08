"""A-2 player plan charts: chart data from the player pack (build_player_pack), no model and no new numbers.

4 main charts (plan v4, A-2):
1. heatmap: strike rate by bowler kind x phase (all T20 column). Under 30 balls the pack has no rate: the cell is
   hollow and shows counts only.
2. bar: his outs by bowler kind (counts, never rates).
3. heatmap: his run share by wagon zone, pace v spin ("from N balls with location data").
4. line: first-innings par at the venue by year (T20I and all T20 in the last 5 years).
1 more chart for Details: strike rate by length.

The chart data is neutral (roles, not Vega-Lite); P-1 (api/app/viz) makes the spec. Each chart has "sources": one
dict per row, field -> the path in the pack that holds the value. check() proves every value equals its pack cell.
"""
from __future__ import annotations

import re

LOW_SAMPLE = 30

_KIND_ORDER = ("right-arm pace", "left-arm pace", "off-spin", "leg-spin", "left-arm orthodox",
               "left-arm wrist-spin", "unknown")


def _field(name: str, title: str, typ: str) -> dict:
    return {"field": name, "title": title, "type": typ}


def kind_phase_heatmap(pack: dict) -> dict | None:
    m = pack["sections"]["2_matchups"]
    rows, sources = [], []
    for i, r in enumerate(m["rows"]):
        if not any((ph["all"].get("balls") or 0) for ph in r["phases"]):
            continue  # a kind he never faced: no row
        for j, ph in enumerate(r["phases"]):
            cell = ph["all"]
            base = ["sections", "2_matchups", "rows", i, "phases", j, "all"]
            rows.append({"kind": r["kind"], "phase": ph["phase_name"], "sr": cell.get("sr"),
                         "balls": cell.get("balls"), "runs": cell.get("runs"), "outs": cell.get("outs"),
                         "low_sample": bool(cell.get("low_sample")), "evidence_id": cell.get("evidence_id")})
            sources.append({k: base + [k] for k in ("sr", "balls", "runs", "outs")})
    if not rows:
        return None
    return {"id": "pp_chart:kind_phase", "kind": "heatmap", "title": "Strike rate v bowler kind, by phase",
            "roles": {"x": _field("phase", "Phase", "ordinal"), "y": _field("kind", "Bowler kind", "nominal"),
                      "value": _field("sr", "Strike rate", "quantitative")},
            "order": {"phase": ["powerplay", "middle", "death"],
                      "kind": [k for k in _KIND_ORDER if any(r["kind"] == k for r in rows)]},
            "tooltip": ["balls", "runs", "outs"],
            "sample": {"field": "balls", "below": LOW_SAMPLE,
                       "label": f"under {LOW_SAMPLE} balls: counts only (hollow cell)"},
            "caption": m["columns"]["all"], "evidence_id": m["evidence_id"],
            "rows": rows, "sources": sources}


def dismissal_bar(pack: dict) -> dict | None:
    d = pack["sections"]["3_dismissals"]
    by_kind = d.get("by_kind") or {}
    if not by_kind:
        return None
    rows = [{"kind": k, "outs": n} for k, n in sorted(by_kind.items(), key=lambda kv: -kv[1])]
    sources = [{"outs": ["sections", "3_dismissals", "by_kind", r["kind"]]} for r in rows]
    return {"id": "pp_chart:outs_by_kind", "kind": "bar", "title": "His outs by bowler kind",
            "roles": {"category": _field("kind", "Bowler kind", "nominal"),
                      "value": _field("outs", "Outs", "quantitative")},
            "caption": f"{d['outs']} outs. {d.get('note') or ''}".strip(), "evidence_id": d["evidence_id"],
            "rows": rows, "sources": sources}


def zones_bar(pack: dict) -> dict | None:
    z = pack["sections"]["4_zones"]
    rows, sources, labels = [], [], []
    for group in ("pace", "spin"):
        g = z.get(group) or {}
        if not g.get("balls"):
            continue
        labels.append(f"{group}: {g['label']}")
        for i, zone in enumerate(g.get("zones") or []):
            base = ["sections", "4_zones", group, "zones", i]
            rows.append({"zone": zone["name"], "bowling": group, "run_share_pct": zone["run_share_pct"],
                         "balls": zone["balls"], "runs": zone["runs"],
                         "low_sample": g["balls"] < LOW_SAMPLE})
            sources.append({k: base + [k] for k in ("run_share_pct", "balls", "runs")})
    if not rows:
        return None  # 0 balls with location data: the page shows the empty state
    return {"id": "pp_chart:zones", "kind": "heatmap", "title": "Where his runs go: pace v spin",
            "roles": {"y": _field("zone", "Zone", "nominal"), "x": _field("bowling", "Bowling", "nominal"),
                      "value": _field("run_share_pct", "Share of his runs (%)", "quantitative")},
            "order": {"zone": [zone["name"] for zone in (z.get("pace") or z.get("spin") or {}).get("zones", [])]},
            "tooltip": ["balls", "runs"],
            "caption": "; ".join(labels), "evidence_id": z["evidence_id"], "rows": rows, "sources": sources}


def venue_par_line(pack: dict) -> dict | None:
    v = pack["sections"]["7_venue"]
    rows, sources = [], []
    for key, name in (("par_t20i", "T20I"), ("par_recent", "All T20, last 5 years")):
        points = (v.get(key) or {}).get("by_year") or []
        if len(points) < 2:
            continue  # 1 point is not a line
        for i, p in enumerate(points):
            rows.append({"year": p["year"], "series": name, "average": p["average"], "innings": p["innings"],
                         "evidence_id": p["evidence_id"]})
            sources.append({k: ["sections", "7_venue", key, "by_year", i, k] for k in ("average", "innings")})
    if not rows:
        return None
    return {"id": "pp_chart:venue_par", "kind": "line", "title": f"First-innings score at {v.get('name')}, by year",
            "roles": {"time": _field("year", "Year", "ordinal"),
                      "value": _field("average", "Average first-innings score", "quantitative"),
                      "series": _field("series", "Matches", "nominal")},
            "tooltip": ["innings"],
            "caption": "Each point is the average of the first innings that year (no D/L, no no-result).",
            "evidence_id": v["evidence_id"], "rows": rows, "sources": sources}


def length_bar(pack: dict) -> dict | None:
    bl = pack["sections"]["4_zones"].get("by_length") or {}
    rows, sources = [], []
    for i, r in enumerate(bl.get("rows") or []):
        rows.append({"length": r["length"].replace("_", " ").lower(), "sr": r["sr"], "balls": r["balls"],
                     "runs": r["runs"], "dots": r["dots"], "low_sample": bool(r["low_sample"]),
                     "evidence_id": r["evidence_id"]})
        sources.append({k: ["sections", "4_zones", "by_length", "rows", i, k] for k in ("sr", "balls", "runs",
                                                                                       "dots")})
    if not rows:
        return None
    return {"id": "pp_chart:length", "kind": "bar", "title": "Strike rate by length",
            "roles": {"category": _field("length", "Length", "ordinal"),
                      "value": _field("sr", "Strike rate", "quantitative")},
            "tooltip": ["balls", "runs", "dots"],
            "sample": {"field": "balls", "below": LOW_SAMPLE,
                       "label": f"under {LOW_SAMPLE} balls: counts only (hollow mark)"},
            "caption": f"from {bl.get('balls')} balls with location data", "evidence_id": "pp:by_length",
            "rows": rows, "sources": sources}


def plan_charts(pack: dict) -> dict:
    """{"charts": the 4 main charts that have data, "more": charts for Details}."""
    main = [c for c in (kind_phase_heatmap(pack), dismissal_bar(pack), zones_bar(pack), venue_par_line(pack)) if c]
    more = [c for c in (length_bar(pack),) if c]
    return {"charts": main, "more": more}


def _at(pack, path):
    x = pack
    for k in path:
        x = x[k]
    return x


def check(chart: dict, pack: dict) -> list[str]:
    """Problems when a chart number is not its pack cell (empty list = every number comes from the pack)."""
    problems = []
    rows, sources = chart.get("rows") or [], chart.get("sources") or []
    if len(rows) != len(sources):
        return [f"{chart.get('id')}: {len(rows)} rows but {len(sources)} sources"]
    for i, (row, src) in enumerate(zip(rows, sources)):
        for k, v in row.items():
            if k == "low_sample" or isinstance(v, str):
                continue
            if k not in src:
                problems.append(f"{chart['id']} row {i}: {k}={v!r} has no pack source")
                continue
            try:
                cell = _at(pack, src[k])
            except (KeyError, IndexError, TypeError):
                problems.append(f"{chart['id']} row {i}: no pack cell at {src[k]}")
                continue
            if cell != v:
                problems.append(f"{chart['id']} row {i}: {k}={v!r} but the pack has {cell!r}")
        sample = (chart.get("sample") or {}).get("field")
        if sample and "low_sample" in row and row.get(sample) is not None \
                and row["low_sample"] != (row[sample] < LOW_SAMPLE):
            problems.append(f"{chart['id']} row {i}: low_sample does not follow {sample}")
    return problems


def caption_numbers(chart: dict) -> tuple[float, ...]:
    """The numbers in a chart caption made here (window date, "from N balls with location data", outs). They come
    from pack cells, so P's text check may allow them."""
    return tuple(float(x) for x in re.findall(r"\d+(?:\.\d+)?", chart.get("caption") or ""))


def _order_and_hide_low(spec: dict, chart: dict) -> None:
    """2 changes that P's check allows: the fixed order of the categories (powerplay, middle, death; the bowler
    kinds in the usual order), and on a heat map no value text on a low-sample cell (the pack has no rate there:
    the cell shows a dashed outline and the counts are in the tooltip and the table)."""
    order = chart.get("order") or {}
    for layer in spec.get("layer") or [spec]:
        enc = layer.get("encoding") or {}
        for ch in ("x", "y"):
            f = (enc.get(ch) or {}).get("field")
            if f in order:
                enc[ch]["sort"] = list(order[f])
        # W-v4-1: P's spec.py (5b1e00f) can make this condition itself; a condition in a condition shows no value.
        if chart["kind"] == "heatmap" and chart.get("sample") and "text" in enc and "condition" not in enc["text"]:
            enc["text"] = {"condition": {"test": "!datum._low", **enc["text"]}, "value": ""}


def specs(pack: dict) -> dict:
    """A-2: Vega-Lite specs (P-1 app.viz.spec) for the charts that pass both checks: every number is its pack cell
    (check above) and P's check.py on the spec. {"charts": [{"id", "title", "caption", "spec"}], "more": [...]}."""
    from app.ask.chart_data import viz_fields
    from app.viz import check as viz_check
    from app.viz import spec as viz

    def one(chart: dict) -> dict | None:
        if check(chart, pack):
            return None
        fields = viz_fields(chart)
        records = [{f: r.get(f) for f in fields} for r in chart["rows"]]
        labels = {f: chart["roles"][r]["title"] for r in chart["roles"] for f in [chart["roles"][r]["field"]]}
        out, _why = viz.make(records, kind=chart["kind"], fields=fields, labels=labels)
        if out is None:
            return None
        _order_and_hide_low(out, chart)
        if viz_check.check(out, records):  # the changed spec must still pass P's check
            out, _why = viz.make(records, kind=chart["kind"], fields=fields, labels=labels)
        meta = out["usermeta"]["crease"]
        meta["caption"] = " · ".join(p for p in (chart.get("caption"), meta["caption"]) if p)
        if viz_check.check(out, records, extra_numbers=caption_numbers(chart)):
            return None
        return {"id": chart["id"], "title": chart["title"], "spec": out}

    data = plan_charts(pack)
    return {k: [s for s in (one(c) for c in data[k]) if s] for k in ("charts", "more")}
