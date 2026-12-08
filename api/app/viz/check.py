"""Number check for a chart spec (plan v4 V2): no chart is better than a wrong chart.

A spec passes only when:
1. all its data is inline (`data.values`), and every record is one SQL row (the same values for the
   same fields), plus code-made fields that this check computes again (`_low`, `_shade`);
2. the spec does no maths in the browser: no transform, aggregate, bin, datum, expression or url;
3. a number literal is only in a visual property (size, width, opacity, font size, ...);
4. every number in a text (title, caption, aria description, axis titles) is a value of the rows
   (rounded as shown), the low-sample limit or a number of the data date.
check() returns a list of problems; an empty list = the spec is safe to show.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from decimal import Decimal

CODE_FIELDS = ("_low", "_shade")
FORBIDDEN_KEYS = {"transform", "aggregate", "bin", "datum", "url", "expr", "calculate", "impute", "sequence",
                  "sphere", "graticule", "params", "selection", "timeUnit", "datasets", "scheme"}
# Keys whose number value draws nothing from the data.
VISUAL_NUMBER_KEYS = {
    "width", "height", "step", "size", "opacity", "fillOpacity", "strokeOpacity", "strokeWidth",
    "cornerRadius", "cornerRadiusEnd", "thickness", "fontSize", "labelFontSize", "titleFontSize", "padding",
    "dx", "dy", "offset", "labelLimit", "labelPadding", "tickCount", "labelAngle", "titlePadding", "band",
    "paddingInner", "paddingOuter", "zindex", "minExtent", "maxExtent", "labelFontWeight", "titleFontWeight",
    "fontWeight", "tickSize", "limit", "symbolSize", "strokeDash", "labelOverlap", "labelSeparation",
    "sample_min", "rows", "low_count", "domainWidth", "tickWidth", "gridWidth", "labelBound",
    "left", "right", "top", "bottom",  # padding
}
VISUAL_CHANNELS = {"opacity", "fillOpacity", "strokeOpacity", "strokeWidth", "strokeDash", "size", "fill",
                   "stroke", "color", "shape"}
ALLOWED_TESTS = {"datum._low", "!datum._low"}
TEXT_KEYS = {"title", "description", "caption", "label", "subtitle"}
_NUM = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?")


def plain(v):
    """The JSON form of a SQL value (the form a spec holds)."""
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, dt.datetime):
        return v.isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    return v


def _key(v):
    v = plain(v)
    if isinstance(v, bool) or v is None:
        return ("o", v)
    if isinstance(v, (int, float)):
        return ("n", round(float(v), 9))
    return ("s", str(v))


def low_flag(sample_value, sample_min: int) -> bool:
    return sample_value is not None and plain(sample_value) < sample_min


def shade(value, lo, hi, low: bool = False) -> str:
    """'hi' when the value is in the top half of the colour ramp (the text on the cell changes colour).
    A low-sample cell is pale (part see-through), so it is always 'lo'."""
    if low or value is None or lo is None or hi is None or hi == lo:
        return "lo"
    return "hi" if (float(value) - float(lo)) / (float(hi) - float(lo)) >= 0.5 else "lo"


def _walk(node, path=()):
    yield path, node
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _walk(v, path + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, path + (i,))


def _row_numbers(rows: list[dict]) -> list[float]:
    out = []
    for r in rows:
        for v in r.values():
            v = plain(v)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out.append(float(v))
            elif isinstance(v, str):
                out += [float(t.replace(",", "")) for t in _NUM.findall(v)]
    return out


def text_numbers_ok(text: str, rows: list[dict], extra: tuple[float, ...] = ()) -> list[str]:
    """Numbers in a text that are not a row value (to the shown precision) or an allowed extra."""
    known = _row_numbers(rows) + [float(x) for x in extra]
    bad = []
    for tok in _NUM.findall(text or ""):
        n = float(tok.replace(",", ""))
        decimals = len(tok.split(".")[1]) if "." in tok else 0
        tol = 0.5 * 10 ** (-decimals) + 1e-9
        if not any(abs(n - k) <= tol for k in known):
            bad.append(tok)
    return bad


def check(spec: dict, rows: list[dict], *, extra_numbers: tuple[float, ...] = ()) -> list[str]:
    if not isinstance(spec, dict):
        return ["the spec is not an object"]
    meta = (spec.get("usermeta") or {}).get("crease") or {}
    sample, sample_min, y = meta.get("sample"), meta.get("sample_min", 30), meta.get("y")
    problems: list[str] = []
    datas = []
    for path, node in _walk(spec):
        key = path[-1] if path else None
        if isinstance(key, str) and key in FORBIDDEN_KEYS:
            problems.append(f"forbidden key {key!r} at {'/'.join(map(str, path))}")
        if key == "test" and node not in ALLOWED_TESTS:
            problems.append(f"test {node!r} is not allowed")
        if key == "data" and isinstance(node, dict):
            if set(node) != {"values"} or not isinstance(node["values"], list):
                problems.append("data must be inline values only")
            else:
                datas.append(node["values"])
        if key == "sort" and isinstance(node, list):
            # A fixed order: each number must be a row value; each text is checked like a title.
            known = {_key(v) for r in rows for v in r.values()}
            for item in node:
                if isinstance(item, bool) or not isinstance(item, (int, float, str)):
                    problems.append(f"sort value {item!r} is not allowed")
                elif isinstance(item, str):
                    if text_numbers_ok(item, rows, (sample_min, *extra_numbers)):
                        problems.append(f"sort value {item!r} has numbers not in the rows")
                elif _key(item) not in known:
                    problems.append(f"sort value {item} is not in the rows")
        if isinstance(node, (int, float)) and not isinstance(node, bool) and "values" not in path \
                and "usermeta" not in path and "sort" not in path:
            k = path[-1] if path else None
            # A number in a list (strokeDash [4, 3]) belongs to the key above it.
            owner = next((p for p in reversed(path) if isinstance(p, str)), None)
            if owner == "value":
                channel = next((p for p in reversed(path[:-1]) if isinstance(p, str) and p not in
                                ("value", "condition")), None)
                if channel not in VISUAL_CHANNELS:
                    problems.append(f"number {node} for channel {channel!r}")
            elif owner not in VISUAL_NUMBER_KEYS:
                problems.append(f"number {node} at {'/'.join(map(str, path))} ({k})")
        if isinstance(key, str) and key in TEXT_KEYS and isinstance(node, str):
            bad = text_numbers_ok(node, rows, (sample_min, *extra_numbers))
            if bad:
                problems.append(f"text {key!r} has numbers not in the rows: {bad}")
    if not datas:
        problems.append("no data")
    meta_text = [meta.get("title") or "", meta.get("caption") or ""]
    for t in meta_text:
        bad = text_numbers_ok(t, rows, (sample_min, *extra_numbers))
        if bad:
            problems.append(f"title or caption has numbers not in the rows: {bad}")
    # Every record = one SQL row; code-made fields are computed again.
    ys = [plain(r.get(y)) for r in rows if y and r.get(y) is not None]
    lo, hi = (min(ys), max(ys)) if ys else (None, None)
    index: dict[tuple, set] = {}
    for values in datas:
        for rec in values:
            if not isinstance(rec, dict):
                problems.append("a record is not an object")
                continue
            fields = tuple(sorted(k for k in rec if k not in CODE_FIELDS))
            if fields not in index:
                index[fields] = {tuple(_key(r.get(f)) for f in fields) for r in rows
                                 if all(f in r for f in fields)}
            if tuple(_key(rec[f]) for f in fields) not in index[fields]:
                problems.append(f"record {rec} is not a SQL row")
                continue
            if "_low" in rec and rec["_low"] != low_flag(rec.get(sample), sample_min):
                problems.append(f"record {rec}: _low is wrong")
            if "_shade" in rec and rec["_shade"] != shade(rec.get(y), lo, hi, low_flag(rec.get(sample), sample_min)):
                problems.append(f"record {rec}: _shade is wrong")
    return problems
