"""SQL rows -> a Vega-Lite chart spec, made with Altair (plan v4 V1, P-1).

    from app.viz import spec
    chart = spec.build(rows, title="Strike rate by bowling type", as_of=date(2026, 10, 25))
    # chart is a dict (send it as JSON; the browser draws it with <Chart spec={...} />), or None.

- Code picks the chart type from the row shape (rules.py). A model may ask for one type from
  rules.ALLOWED_KINDS and give a short title. It never gives a value.
- The data in the spec is the SQL rows (only the columns that the chart uses), plus 2 code-made fields:
  `_low` (the ball count is under the low-sample limit: hollow or dashed mark) and `_shade` (the text
  colour on a heat-map cell).
- No colour is in the spec: the browser gives the theme (light or dark) from theme.ts.
- check.py checks every spec before it goes out. When the check fails, build() gives None.
- usermeta.crease has what Chart.tsx needs: title, caption, the table columns and the low-sample count.
"""
from __future__ import annotations

import datetime as dt
import logging
from decimal import Decimal

import altair as alt

from app.viz import check, rules
from app.viz.check import plain

alt.data_transformers.consolidate_datasets = False  # inline data.values, which check.py reads

log = logging.getLogger(__name__)

SAMPLE_MIN = 30  # balls; docs/CRICKET_RULES.md, "Low sample"
BAR_LABELS_MAX = 12  # value labels on each bar up to this many bars
ROW_STEP = 28  # px per bar or heat-map row (above the 24 px tap size with the gap)
LINE_HEIGHT = 220
TITLE_MAX = 80


def label(name: str, labels: dict[str, str] | None = None) -> str:
    if labels and name in labels:
        return labels[name]
    text = name.replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def fmt_for(rows: list[dict], col: str) -> str:
    values = [plain(r.get(col)) for r in rows if r.get(col) is not None]
    if values and all(isinstance(v, int) or (isinstance(v, float) and v.is_integer()) for v in values):
        return ",d"
    return ",.2~f"


def show(value, f: str) -> str:
    """The number as the chart shows it (same rounding as the d3 format)."""
    v = plain(value)
    if v is None:
        return "–"
    if f == ",d":
        return f"{round(v):,d}"
    return f"{v:,.2f}".rstrip("0").rstrip(".")


def date_caption(as_of: dt.date | None) -> str:
    return f"Data to {as_of.day} {as_of:%b %Y}" if as_of else ""


def _records(rows: list[dict], fields: list[str], sample: str | None, y: str | None, heat: bool) -> list[dict]:
    ys = [plain(r.get(y)) for r in rows if y and r.get(y) is not None]
    lo, hi = (min(ys), max(ys)) if ys else (None, None)
    out = []
    for r in rows:
        rec = {f: plain(r.get(f)) for f in fields}
        low = bool(sample) and check.low_flag(r.get(sample), SAMPLE_MIN)
        if sample:
            rec["_low"] = low
        if heat:
            rec["_shade"] = check.shade(r.get(y), lo, hi, low)
        out.append(rec)
    return out


def _tooltips(fields: list[str], rows: list[dict], labels, types: dict[str, str]) -> list:
    tips = []
    for f in fields:
        t = types.get(f, "N")
        if t == "Q":
            tips.append(alt.Tooltip(f"{f}:Q", title=label(f, labels), format=fmt_for(rows, f)))
        else:
            tips.append(alt.Tooltip(f"{f}:{t}", title=label(f, labels)))
    return tips


def _low_fill():
    return alt.condition("datum._low", alt.value(0), alt.value(1))


def _low_dash():
    return alt.condition("datum._low", alt.value([4, 3]), alt.value([1, 0]))


def _bar(s: rules.Shape, rows, labels):
    x, y = s.x, s.y
    f = fmt_for(rows, y)
    fields = [x, y] + ([s.sample] if s.sample else [])
    data = alt.Data(values=_records(rows, fields, s.sample, y, heat=False))
    types = {y: "Q", s.sample: "Q"}
    base = alt.Chart(data).encode(
        y=alt.Y(f"{x}:N", sort="-x", title=None, axis=alt.Axis(labelLimit=140, ticks=False, domain=False)),
        x=alt.X(f"{y}:Q", title=label(y, labels), axis=alt.Axis(tickCount=4, format=f)),
        tooltip=_tooltips(fields, rows, labels, types),
    )
    enc = {"fillOpacity": _low_fill(), "strokeDash": _low_dash()} if s.sample else {}
    bars = base.mark_bar(cornerRadiusEnd=2, height={"band": 0.7}, strokeWidth=1.5).encode(**enc)
    layers = [bars]
    if len(rows) <= BAR_LABELS_MAX:
        layers.append(base.mark_text(align="left", baseline="middle", dx=4).encode(
            text=alt.Text(f"{y}:Q", format=f)))
    top = max(rows, key=lambda r: plain(r.get(y)) if r.get(y) is not None else float("-inf"))
    desc = (f"Bar chart of {label(y, labels).lower()} by {label(x, labels).lower()}. "
            f"Highest: {top[x]}, {show(top[y], f)}.")
    # Room on the right for the value label of the longest bar.
    chart = alt.layer(*layers).properties(width="container", height=alt.Step(ROW_STEP),
                                          padding={"left": 0, "top": 4, "bottom": 4, "right": 52})
    return chart, desc, [(x, "N"), (y, f)] + ([(s.sample, ",d")] if s.sample else [])


def _line(s: rules.Shape, rows, labels):
    x, y, series = s.x, s.y, s.series
    f = fmt_for(rows, y)
    xs = [r.get(x) for r in rows]
    xtype = "T" if all(isinstance(v, dt.date) for v in xs if v is not None) else "O"
    fields = [x, y] + ([series] if series else []) + ([s.sample] if s.sample else [])
    data = alt.Data(values=_records(rows, fields, s.sample, y, heat=False))
    types = {y: "Q", s.sample: "Q", x: xtype}
    base = alt.Chart(data).encode(
        x=alt.X(f"{x}:{xtype}", title=label(x, labels), axis=alt.Axis(labelAngle=0, labelOverlap=True)),
        y=alt.Y(f"{y}:Q", title=label(y, labels), axis=alt.Axis(tickCount=4, format=f)),
    )
    line_enc, point_enc = {}, {"tooltip": _tooltips(fields, rows, labels, types)}
    if series:
        line_enc["color"] = alt.Color(f"{series}:N", title=None, legend=alt.Legend(orient="top"))
        point_enc["color"] = alt.Color(f"{series}:N", legend=None)
        point_enc["stroke"] = alt.Stroke(f"{series}:N", legend=None)
    if s.sample:
        point_enc["fillOpacity"] = _low_fill()
    line = base.mark_line(strokeWidth=2).encode(**line_enc)
    points = base.mark_point(filled=True, size=64, strokeWidth=1.5).encode(**point_enc)
    ordered = sorted((r for r in rows if r.get(x) is not None), key=lambda r: plain(r[x]))
    first, last = ordered[0], ordered[-1]
    desc = (f"Line chart of {label(y, labels).lower()} by {label(x, labels).lower()}, "
            f"{plain(first[x])} to {plain(last[x])}. Last value: {show(last[y], f)}.")
    chart = alt.layer(line, points).properties(width="container", height=LINE_HEIGHT)
    cols = [(x, xtype)] + ([(series, "N")] if series else []) + [(y, f)] + \
        ([(s.sample, ",d")] if s.sample else [])
    return chart, desc, cols


def _heatmap(s: rules.Shape, rows, labels):
    x, cols_field, y = s.x, s.series, s.y  # x = rows of the grid, series = columns of the grid
    f = fmt_for(rows, y)
    fields = [x, cols_field, y] + ([s.sample] if s.sample else [])
    data = alt.Data(values=_records(rows, fields, s.sample, y, heat=True))
    types = {y: "Q", s.sample: "Q"}
    base = alt.Chart(data).encode(
        y=alt.Y(f"{x}:N", title=None, axis=alt.Axis(labelLimit=140, ticks=False, domain=False)),
        x=alt.X(f"{cols_field}:N", title=label(cols_field, labels),
                axis=alt.Axis(orient="top", labelAngle=0, ticks=False, domain=False)),
    )
    enc = {"color": alt.Color(f"{y}:Q", title=label(y, labels), legend=None, scale=alt.Scale(range="heatmap")),
           "tooltip": _tooltips(fields, rows, labels, types)}
    if s.sample:
        enc["strokeWidth"] = alt.condition("datum._low", alt.value(1.5), alt.value(0))
        enc["fillOpacity"] = alt.condition("datum._low", alt.value(0.45), alt.value(1))
    # Vega-Lite drops a strokeDash encoding on rect; as a mark property it stays. The stroke shows only on a
    # low-sample cell (strokeWidth 0 on the others), so only those cells are dashed.
    cells = base.mark_rect(strokeDash=[4, 3]).encode(**enc)
    text = base.mark_text(baseline="middle").encode(
        # No value text on a low-sample cell (its value may be None, and it is not a fair rate).
        text=alt.condition("!datum._low", alt.Text(f"{y}:Q", format=f), alt.value("")) if s.sample
        else alt.Text(f"{y}:Q", format=f),
        color=alt.Color("_shade:N", scale=alt.Scale(domain=["lo", "hi"], range="ordinal"), legend=None),
    )
    top = max((r for r in rows if r.get(y) is not None), key=lambda r: plain(r[y]))
    desc = (f"Heat map of {label(y, labels).lower()} by {label(x, labels).lower()} and "
            f"{label(cols_field, labels).lower()}. Highest: {top[x]}, {top[cols_field]}, {show(top[y], f)}.")
    chart = alt.layer(cells, text).properties(width="container", height=alt.Step(ROW_STEP + 8))
    return chart, desc, [(x, "N"), (cols_field, "N"), (y, f)] + ([(s.sample, ",d")] if s.sample else [])


def _range(s: rules.Shape, rows, labels):
    x = s.x
    lo_f, mid_f, hi_f = s.band
    f = fmt_for(rows, mid_f)
    fields = [x, lo_f, mid_f, hi_f] + ([s.sample] if s.sample else [])
    data = alt.Data(values=_records(rows, fields, s.sample, None, heat=False))
    types = {lo_f: "Q", mid_f: "Q", hi_f: "Q", s.sample: "Q"}
    tips = _tooltips(fields, rows, labels, types)
    y_enc = alt.Y(f"{x}:N", sort=None, title=None, axis=alt.Axis(labelLimit=140, ticks=False, domain=False))
    span = alt.Chart(data).mark_bar(height={"band": 0.45}, opacity=0.45, cornerRadius=2).encode(
        y=y_enc, x=alt.X(f"{lo_f}:Q", title=f"{label(lo_f, labels)} – {label(hi_f, labels)}",
                         axis=alt.Axis(tickCount=4, format=f)),
        x2=alt.X2(f"{hi_f}:Q"), tooltip=tips)
    enc = {"fillOpacity": _low_fill()} if s.sample else {}
    mid = alt.Chart(data).mark_tick(thickness=3, size=ROW_STEP - 6).encode(
        y=y_enc, x=alt.X(f"{mid_f}:Q"), tooltip=tips, **enc)
    top = max(rows, key=lambda r: plain(r.get(mid_f)) if r.get(mid_f) is not None else float("-inf"))
    desc = (f"Range chart of {label(mid_f, labels).lower()} with {label(lo_f, labels).lower()} and "
            f"{label(hi_f, labels).lower()} by {label(x, labels).lower()}. Highest {label(mid_f, labels).lower()}: "
            f"{top[x]}, {show(top[mid_f], f)}.")
    chart = alt.layer(span, mid).properties(width="container", height=alt.Step(ROW_STEP))
    return chart, desc, [(x, "N"), (lo_f, f), (mid_f, f), (hi_f, f)] + ([(s.sample, ",d")] if s.sample else [])


def _scatter(s: rules.Shape, rows, labels):
    x, y = s.x, s.y
    fx, fy = fmt_for(rows, x), fmt_for(rows, y)
    fields = [x, y] + ([s.label] if s.label else []) + ([s.sample] if s.sample else [])
    data = alt.Data(values=_records(rows, fields, s.sample, None, heat=False))
    types = {x: "Q", y: "Q", s.sample: "Q"}
    enc = {"fillOpacity": _low_fill()} if s.sample else {}
    chart = alt.Chart(data).mark_point(filled=True, size=64, strokeWidth=1.5).encode(
        x=alt.X(f"{x}:Q", title=label(x, labels), scale=alt.Scale(zero=False), axis=alt.Axis(tickCount=4, format=fx)),
        y=alt.Y(f"{y}:Q", title=label(y, labels), scale=alt.Scale(zero=False), axis=alt.Axis(tickCount=4, format=fy)),
        tooltip=_tooltips(fields, rows, labels, types), **enc,
    ).properties(width="container", height=LINE_HEIGHT + 40)
    desc = f"Scatter chart of {label(y, labels).lower()} against {label(x, labels).lower()}."
    cols = ([(s.label, "N")] if s.label else []) + [(x, fx), (y, fy)] + ([(s.sample, ",d")] if s.sample else [])
    return chart, desc, cols


BUILDERS = {"bar": _bar, "line": _line, "heatmap": _heatmap, "range": _range, "scatter": _scatter}


def make(rows: list[dict], *, kind: str | None = None, title: str | None = None, fields: list[str] | None = None,
         labels: dict[str, str] | None = None, as_of: dt.date | None = None,
         sort: dict[str, list] | None = None) -> tuple[dict | None, str]:
    """(spec, "") or (None, why). `fields` keeps only these columns (in this order) before the rules run.
    `sort` = {category field: its values in the order to show} (e.g. phase: powerplay, middle, death). It replaces
    the order that code picks (a bar chart is sorted by value)."""
    if not rows:
        return None, "no rows"
    if fields:
        missing = [f for f in fields if f not in rows[0]]
        if missing:
            return None, f"no column {missing}"
        rows = [{f: r.get(f) for f in fields} for r in rows]
    rows = [{k: (float(v) if isinstance(v, Decimal) else v) for k, v in r.items()} for r in rows]
    s = rules.shape(rows, kind=kind)
    if s.kind is None:
        return None, s.why
    title = (title or "").strip()[:TITLE_MAX] or None
    chart, desc, cols = BUILDERS[s.kind](s, rows, labels)
    out = chart.to_dict()
    out.pop("config", None)  # the theme comes from the browser (theme.ts)
    out.pop("$schema", None)
    for layer in out.get("layer") or [out]:
        enc = layer.get("encoding") or {}
        for ch in ("x", "y"):
            field = (enc.get(ch) or {}).get("field")
            if sort and field in sort:
                enc[ch]["sort"] = list(sort[field])
    out["description"] = desc
    low_count = sum(1 for r in rows if s.sample and check.low_flag(r.get(s.sample), SAMPLE_MIN))
    note = ""
    if low_count:
        mark = "Dashed cells" if s.kind == "heatmap" else "Hollow marks"
        note = f"{mark}: under {SAMPLE_MIN} balls (low sample)."
    caption = " · ".join(p for p in (date_caption(as_of), note) if p)
    out["usermeta"] = {"crease": {
        "kind": s.kind, "title": title, "caption": caption, "y": s.y or (s.band[1] if s.band else None),
        "sample": s.sample, "sample_min": SAMPLE_MIN, "low_count": low_count, "rows": len(rows),
        "columns": [{"field": c, "label": label(c, labels), "format": t} for c, t in cols],
    }}
    extra = (as_of.day, as_of.year) if as_of else ()
    problems = check.check(out, rows, extra_numbers=extra)
    if problems:
        log.warning("chart refused: %s", problems[:3])
        return None, "check: " + "; ".join(problems[:3])
    return out, ""


def build(rows: list[dict], **kw) -> dict | None:
    return make(rows, **kw)[0]
