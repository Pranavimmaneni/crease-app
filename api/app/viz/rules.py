"""Row shape -> chart type (plan v4 P-1). Code decides; a model may only pick from ALLOWED_KINDS.

Column roles:
- id: a name that ends in `_id` (never drawn);
- sample: the ball count used for "low sample" marks (balls, balls_faced, legal_balls);
- time: season, year, a `*_date` column, or date values;
- band: floor/mid/ceiling (or p10/p50/p90, lo/mid/hi, low/mid/high);
- category: also phase, innings, over and batting position (numbers that name a group);
- number: int or float values;
- category: text values.

Rules (rows >= 2):
1. band columns + 1 category          -> range
2. 1 time + 1 number (+ 1 category)    -> line (the category is the series, at most 8)
3. 2 categories + 1 number            -> heatmap
4. 1 category + 1 number              -> bar
Anything else -> no chart. scatter (2 numbers + 1 category) is made only when it is asked for.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal

from app.viz import palette

ALLOWED_KINDS = ("bar", "line", "heatmap", "range", "scatter")

SAMPLE_COLUMNS = ("balls", "balls_faced", "legal_balls", "n_balls")
TIME_COLUMNS = ("season", "year", "season_key", "season_label")
# Small whole numbers that name a group, not an amount.
CATEGORY_COLUMNS = ("phase", "innings_no", "innings", "over_no", "over", "batting_position", "position", "set_no")
BANDS = (("floor", "mid", "ceiling"), ("p10", "p50", "p90"), ("lo", "mid", "hi"), ("low", "mid", "high"))

MAX_BARS = 25
MAX_CELLS_SIDE = 12
MAX_LINE_POINTS = 400
MIN_ROWS = 2


@dataclass
class Shape:
    """What the columns are. `kind` is None when no rule fits; `why` then says why."""
    kind: str | None
    x: str | None = None  # category (bar, range, heatmap rows), time (line), number (scatter)
    y: str | None = None  # the number (bar, line, heatmap, scatter)
    series: str | None = None  # line series, or heatmap columns
    band: tuple[str, str, str] | None = None
    sample: str | None = None
    label: str | None = None  # scatter point names
    roles: dict[str, str] = field(default_factory=dict)
    why: str = ""


def is_number(v) -> bool:
    return isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)


def role(name: str, values: list) -> str:
    low = name.lower()
    present = [v for v in values if v is not None]
    if low.endswith("_id") or low == "id":
        return "id"
    if low in SAMPLE_COLUMNS:
        return "sample"
    if low in TIME_COLUMNS or low.endswith("_date") or (present and all(isinstance(v, dt.date) for v in present)):
        return "time"
    if any(low in b for b in BANDS):
        return "band"
    if low in CATEGORY_COLUMNS:
        return "category"
    if present and all(is_number(v) for v in present):
        return "number"
    return "category"


def _band(columns: list[str]) -> tuple[str, str, str] | None:
    low = {c.lower(): c for c in columns}
    for names in BANDS:
        if all(n in low for n in names):
            return tuple(low[n] for n in names)  # type: ignore[return-value]
    return None


def _distinct(rows: list[dict], col: str) -> int:
    return len({r.get(col) for r in rows})


def shape(rows: list[dict], *, kind: str | None = None) -> Shape:
    """Pick a chart for the rows. `kind` (from the allowed list) asks for one chart type; it is used only
    when the rows fit it."""
    if kind is not None and kind not in ALLOWED_KINDS:
        return Shape(None, why=f"kind {kind!r} is not allowed")
    if len(rows) < MIN_ROWS:
        return Shape(None, why="fewer than 2 rows")
    columns = list(rows[0].keys())
    roles = {c: role(c, [r.get(c) for r in rows]) for c in columns}
    by = {k: [c for c in columns if roles[c] == k] for k in ("time", "number", "category", "sample")}
    sample = by["sample"][0] if by["sample"] else None
    band = _band(columns)
    cats, nums, times = by["category"], by["number"], by["time"]
    # A time column with text values (season "2024/25") is also a category for bar and heatmap rules.
    s = Shape(None, sample=sample, roles=roles)

    def done(k: str, **kw) -> Shape:
        for key, value in kw.items():
            setattr(s, key, value)
        s.kind = k
        return s

    if kind == "scatter":
        if len(nums) == 2 and len(cats) <= 1:
            return done("scatter", x=nums[0], y=nums[1], label=cats[0] if cats else None)
        return Shape(None, roles=roles, why="scatter needs 2 number columns")
    if band and len(cats + times) == 1 and kind in (None, "range"):
        if len(rows) > MAX_BARS:
            return Shape(None, roles=roles, why=f"more than {MAX_BARS} rows for a range chart")
        return done("range", x=(cats + times)[0], band=band)
    if len(times) == 1 and len(nums) == 1 and len(cats) <= 1 and kind in (None, "line"):
        series = cats[0] if cats else None
        if series and not palette.series_count_ok(_distinct(rows, series)):
            return Shape(None, roles=roles, why="more than 8 series")
        if len(rows) > MAX_LINE_POINTS:
            return Shape(None, roles=roles, why="too many points")
        return done("line", x=times[0], y=nums[0], series=series)
    labels = cats + times
    if len(labels) == 2 and len(nums) == 1 and kind in (None, "heatmap"):
        a, b = labels
        if max(_distinct(rows, a), _distinct(rows, b)) > MAX_CELLS_SIDE:
            return Shape(None, roles=roles, why=f"more than {MAX_CELLS_SIDE} rows or columns")
        # Rows = the side with more values; columns = the other (phase, season...).
        x, series = (a, b) if _distinct(rows, a) >= _distinct(rows, b) else (b, a)
        return done("heatmap", x=x, y=nums[0], series=series)
    if len(labels) == 1 and len(nums) == 1 and kind in (None, "bar"):
        if len(rows) > MAX_BARS:
            return Shape(None, roles=roles, why=f"more than {MAX_BARS} bars")
        if _distinct(rows, labels[0]) != len(rows):
            return Shape(None, roles=roles, why="the category has repeated values")
        return done("bar", x=labels[0], y=nums[0])
    return Shape(None, roles=roles, why="no chart rule fits these columns")
