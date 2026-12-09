"""A-1 Ask answer charts: SQL columns and rows -> chart data, or None when no rule fits.

Decision V2: the model never sends chart data. Every value in a chart comes from a SQL row (check() proves it).
The chart data is neutral (roles, not Vega-Lite). The viz layer of P-1 (api/app/viz) turns it into a spec.

Rules (P-1, plan v4):
- 1 category + 1 number -> bar (ranked, at most MAX_BARS bars).
- date/season/year + number -> line (more than 1 series only when a short series column repeats).
- 2 categories + 1 number, in a grid (each category repeats) -> heatmap.
- floor/mid/ceiling (or p10/p50/p90) -> range.
- Under 2 rows, all values equal, or no number column: no chart (the table only).
Sample marks: a row with fewer than LOW_SAMPLE balls gets low_sample = True (a hollow mark and "low sample").
"""
from __future__ import annotations

import datetime
import decimal
import re

LOW_SAMPLE = 30
MAX_BARS = 25  # the same as app/viz/rules.py (P-1)
MAX_SERIES = 4

# number columns that give the sample size, not the answer (used only when no other number column exists)
_SAMPLE_COLS = re.compile(r"^(legal_)?balls(_faced|_bowled)?$|^(innings|matches|played|n_balls|deliveries)$")
_BALLS_COLS = re.compile(r"^(legal_)?balls(_faced|_bowled)?$|^deliveries$")
_RATE_COLS = re.compile(r"(strike_rate|^sr$|economy|^econ$|average|^avg|_avg$|_pct$|^pct$|percent|per_over|rate$)")
_TIME_COLS = re.compile(r"^(season|season_key|year|match_date|date|month|season_year)$")
_ID_COLS = re.compile(r"(^|_)id$")
_RANGE = (("floor", "mid", "ceiling"), ("p10", "p50", "p90"), ("low", "mid", "high"))
_ORDER_BY = re.compile(r"\border\s+by\s+(.+?)(?:\blimit\b|\boffset\b|$)", re.I | re.S)


def _is_number(v) -> bool:
    return isinstance(v, (int, float, decimal.Decimal)) and not isinstance(v, bool)


def _is_time_value(v) -> bool:
    if isinstance(v, (datetime.date, datetime.datetime)):
        return True
    return isinstance(v, (str, int)) and re.fullmatch(r"(19|20)\d\d([-/]\d\d)?([-/]\d\d)?", str(v)) is not None


def _title(col: str) -> str:
    t = col.replace("_", " ").strip()
    return {"sr": "Strike rate", "strike rate": "Strike rate", "pct": "%"}.get(t, t[:1].upper() + t[1:])


def _column_kinds(columns: list[str], rows: list[list]) -> dict[str, str]:
    """number, time, text, flag or empty, for each column (from the values, not only the name)."""
    kinds = {}
    for i, c in enumerate(columns):
        vals = [r[i] for r in rows if r[i] is not None]
        if not vals:
            kinds[c] = "empty"
        elif all(isinstance(v, bool) for v in vals):
            kinds[c] = "flag"
        elif _TIME_COLS.match(c.lower()) and all(_is_time_value(v) for v in vals):
            kinds[c] = "time"
        elif all(_is_number(v) for v in vals):
            kinds[c] = "id" if _ID_COLS.search(c.lower()) else "number"
        else:
            kinds[c] = "text"
    return kinds


def _order_column(sql: str | None, numbers: list[str]) -> str | None:
    """The first ORDER BY term of the outer query, when it is a number column of the result."""
    if not sql:
        return None
    found = _ORDER_BY.findall(sql)
    if not found:
        return None
    first = found[-1].split(",")[0].strip()
    first = re.sub(r"\s+(asc|desc)\b.*$", "", first, flags=re.I).strip().strip('"').lower()
    first = first.split(".")[-1]
    for c in numbers:
        if c.lower() == first:
            return c
    return None


def _measure(numbers: list[str], sql: str | None) -> str | None:
    """The number column the chart shows: the ORDER BY column, else a rate, else the first count that is not
    a sample size, else the first number."""
    if not numbers:
        return None
    by_order = _order_column(sql, numbers)
    if by_order:
        return by_order
    rates = [c for c in numbers if _RATE_COLS.search(c.lower())]
    if rates:
        return rates[0]
    counts = [c for c in numbers if not _SAMPLE_COLS.match(c.lower())]
    return (counts or numbers)[0]


def _sample_column(numbers: list[str], measure: str) -> str | None:
    for c in numbers:
        if c != measure and _BALLS_COLS.match(c.lower()):
            return c
    return None


def _field(col: str, typ: str) -> dict:
    return {"field": col, "title": _title(col), "type": typ}


def _rows(columns: list[str], rows: list[list], keep: list[str], sample: str | None) -> list[dict]:
    idx = [columns.index(c) for c in keep]
    out = []
    for r in rows:
        d = {c: r[i] for c, i in zip(keep, idx)}
        if sample:
            d["low_sample"] = r[columns.index(sample)] is not None and r[columns.index(sample)] < LOW_SAMPLE
        out.append(d)
    return out


def _unique(values: list) -> bool:
    return len(set(values)) == len(values)


def chart_for(columns: list[str], rows: list[list], *, sql: str | None = None, title: str = "") -> dict | None:
    """Chart data for an Ask result, or None (the answer shows the table only)."""
    rows = [list(r) for r in rows or []]
    if len(rows) < 2 or not columns:
        return None
    kinds = _column_kinds(columns, rows)
    numbers = [c for c in columns if kinds[c] == "number"]
    times = [c for c in columns if kinds[c] == "time"]
    texts = [c for c in columns if kinds[c] == "text"]
    if not numbers:
        return None
    lower = {c.lower(): c for c in numbers}
    for names in _RANGE:  # floor / mid / ceiling -> range
        if all(n in lower for n in names) and texts:
            cat = texts[0]
            if not _unique([r[columns.index(cat)] for r in rows]):
                return None
            keep = [cat, *(lower[n] for n in names)]
            return _chart("range", title, rows[:MAX_BARS], columns, keep, None, len(rows),
                          roles={"category": _field(cat, "nominal"), "low": _field(lower[names[0]], "quantitative"),
                                 "mid": _field(lower[names[1]], "quantitative"),
                                 "high": _field(lower[names[2]], "quantitative")})
    measure = _measure(numbers, sql)
    values = [r[columns.index(measure)] for r in rows]
    if all(v is None for v in values) or len({v for v in values if v is not None}) < 2:
        return None  # all bars the same height say nothing
    sample = _sample_column(numbers, measure)
    extra = [sample] if sample else []

    # a time column and no record label (a text column with all-unique values) -> line
    labels = [c for c in texts if _unique([r[columns.index(c)] for r in rows])]
    if times and not labels:
        t = times[0]
        series = [c for c in texts if len({r[columns.index(c)] for r in rows}) <= MAX_SERIES]
        if len(texts) > len(series) or len(series) > 1:
            return None
        keys = [(r[columns.index(series[0])] if series else None, r[columns.index(t)]) for r in rows]
        if not _unique(keys):
            return None  # 2 values for one point: no line
        rows_sorted = sorted(rows, key=lambda r: str(r[columns.index(t)]))
        roles = {"time": _field(t, "ordinal" if t.lower() in ("season", "season_key", "year", "season_year")
                                else "temporal"), "value": _field(measure, "quantitative")}
        if series:
            roles["series"] = _field(series[0], "nominal")
        return _chart("line", title, rows_sorted, columns, [t, *series, measure, *extra], sample, len(rows), roles)

    # 2 categories in a grid -> heatmap
    grid = [c for c in texts if len({r[columns.index(c)] for r in rows}) < len(rows)]
    if len(texts) == 2 and len(grid) == 2 and len(rows) >= 4:
        a, b = texts
        if _unique([(r[columns.index(a)], r[columns.index(b)]) for r in rows]):
            roles = {"x": _field(b, "nominal"), "y": _field(a, "nominal"), "value": _field(measure, "quantitative")}
            return _chart("heatmap", title, rows, columns, [a, b, measure, *extra], sample, len(rows), roles)

    # 1 category -> bar. The label: the first record label, else the text columns joined.
    if labels:
        cat = labels[0]
    elif texts and _unique([" · ".join(str(r[columns.index(c)]) for c in texts) for r in rows]):
        cat = None
    else:
        return None
    shown = rows[:MAX_BARS]
    if cat is None:
        joined = " · ".join(texts)
        out = _chart("bar", title, shown, columns, [measure, *extra], sample, len(rows),
                     {"category": {"field": "label", "title": _title(joined), "type": "nominal"},
                      "value": _field(measure, "quantitative")})
        for d, r in zip(out["rows"], shown):
            d["label"] = " · ".join(str(r[columns.index(c)]) for c in texts)
        return out
    return _chart("bar", title, shown, columns, [cat, measure, *extra], sample, len(rows),
                  {"category": _field(cat, "nominal"), "value": _field(measure, "quantitative")})


def _chart(kind, title, rows, columns, keep, sample, total, roles) -> dict:
    keep = list(dict.fromkeys(keep))
    out = {"kind": kind, "title": title, "roles": roles, "rows": _rows(columns, rows, keep, sample),
           "source": "sql_rows"}
    if sample:
        out["sample"] = {"field": sample, "below": LOW_SAMPLE,
                         "label": f"low sample: under {LOW_SAMPLE} balls (hollow mark)"}
    if len(rows) < total:
        out["note"] = f"first {len(rows)} of {total} rows"
    return out


def check(chart: dict, columns: list[str], rows: list[list]) -> list[str]:
    """Problems when a chart value is not in the SQL rows (empty list = every value comes from a row).
    Each chart row must match one SQL row on every SQL column it has; code-made keys are only low_sample and
    label (the text columns joined)."""
    problems = []
    sql_rows = [dict(zip(columns, r)) for r in rows]
    for i, d in enumerate(chart.get("rows") or []):
        own = {k: v for k, v in d.items() if k not in ("low_sample", "label")}
        unknown = [k for k in own if k not in columns]
        if unknown:
            problems.append(f"row {i}: keys not in the SQL columns: {unknown}")
            continue
        match = [s for s in sql_rows if all(s[k] == v for k, v in own.items())]
        if not match:
            problems.append(f"row {i}: no SQL row has {own}")
            continue
        if "label" in d:
            texts = [c for c in columns if isinstance(match[0].get(c), str)]
            if not any(" · ".join(str(s[c]) for c in texts) == d["label"] for s in match):
                problems.append(f"row {i}: label {d['label']!r} is not made from the SQL row")
        if "low_sample" in d:
            f = (chart.get("sample") or {}).get("field")
            if f is None or d["low_sample"] != (match[0][f] is not None and match[0][f] < LOW_SAMPLE):
                problems.append(f"row {i}: low_sample does not follow the {f} column")
    return problems


def viz_fields(chart: dict) -> list[str]:
    """The columns to give the P-1 spec builder (app.viz.spec.make(rows, kind=..., fields=...)): the labels, the
    one number (or the band) and the ball count. Its rules need exactly 1 number column besides the sample."""
    roles = chart["roles"]
    order = ("category", "time", "y", "x", "series", "value", "low", "mid", "high")
    out = [roles[r]["field"] for r in order if r in roles]
    sample = (chart.get("sample") or {}).get("field")
    if sample:
        out.append(sample)
    return list(dict.fromkeys(out))


def spec_for(columns: list[str], rows: list[list], *, sql: str | None = None, title: str | None = None,
             as_of=None, value_name: str | None = None) -> dict | None:
    """A-1: the Vega-Lite spec for an Ask answer (P-1 app.viz.spec), or None (the page shows the table only).
    2 checks: every chart value is in a SQL row (check above), and P's check.py on the spec."""
    chart = chart_for(columns, rows, sql=sql)
    if chart is None or check(chart, columns, rows):
        return None
    from app.viz import spec  # Altair loads only when a chart is made

    from app.viz.rules import SAMPLE_COLUMNS

    fields = viz_fields(chart)
    records = [{f: r.get(f) for f in fields} for r in chart["rows"]]
    labels = None
    value = (chart["roles"].get("value") or {}).get("field")
    if value and value.lower() in SAMPLE_COLUMNS:  # "fastest fifty": balls is the answer, not the sample size
        shown = f"{value}_value"
        records = [{(shown if k == value else k): v for k, v in r.items()} for r in records]
        fields = [shown if f == value else f for f in fields]
        labels = {shown: _title(value)}
    elif value and value.lower() == "value" and value_name:  # templates name the number "value": say what it is
        labels = {value: value_name.strip()[:1].upper() + value_name.strip()[1:].lower()}
    out, _why = spec.make(records, kind=chart["kind"], title=title, fields=fields, labels=labels, as_of=as_of)
    if out is None:
        return None
    if chart.get("note"):
        meta = out["usermeta"]["crease"]
        meta["caption"] = " · ".join(p for p in (meta["caption"], chart["note"].capitalize() + ".") if p)
    return out
