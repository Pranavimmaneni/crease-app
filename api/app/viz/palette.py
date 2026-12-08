"""Chart colours for Crease (plan v4 V3). One palette for the whole app, light and dark.

The categorical slots are the dataviz skill's validated reference palette. They were checked with its
validator on the Crease surfaces (dark card #161922, light paper #F4F5F7):
- dark: all checks pass (worst adjacent CVD delta E 10.1, normal vision 21.1, all >= 3:1 contrast);
- light: checks pass, but 4 slots are under 3:1 on paper, so a light chart must have labels or the
  table view (Chart.tsx always has "Show table").
Use the slots in order and never cycle them. A 9th series is not allowed (rules.py refuses it).

The sequential ramp is the Crease heat-grid purple (docs/design.md). In dark mode it goes from dark
(near the surface, small values) to light (big values).

`web/src/charts/theme.ts` has the same values for the browser. test_viz.py checks that they are equal.
"""
from __future__ import annotations

MODES = ("dark", "light")

SURFACE = {"dark": "#161922", "light": "#f4f5f7"}

CATEGORICAL = {
    "dark": ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"],
    "light": ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"],
}

# Small value -> big value.
SEQUENTIAL = {
    "dark": ["#2e2366", "#b9a4ff"],
    "light": ["#f1ecff", "#4f22d1"],
}

# Text on a heat-map cell: index 0 = on a cell in the low half of the ramp, 1 = in the high half.
CELL_TEXT = {
    "dark": ["#f4f5f7", "#0b0d12"],
    "light": ["#0b0d12", "#ffffff"],
}

INK = {
    "dark": {"text": "#f4f5f7", "muted": "#a9afbd", "grid": "#22262f", "axis": "#3a3f4b"},
    "light": {"text": "#0b0d12", "muted": "#5b6270", "grid": "#e1e3e8", "axis": "#a9afbd"},
}

# One highlight (e.g. the weakest cell). Never a series colour.
HIGHLIGHT = {"dark": "#d4ff3a", "light": "#0b0d12"}

FONT = "Archivo, system-ui, sans-serif"


def series_count_ok(n: int) -> bool:
    return 0 < n <= len(CATEGORICAL["dark"])


def config(mode: str = "dark") -> dict:
    """Vega-Lite `config` for a mode. The browser uses the copy in theme.ts; this one is for tests and
    for a PNG made in Python."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    ink = INK[mode]
    axis = {
        "labelColor": ink["muted"], "titleColor": ink["muted"], "gridColor": ink["grid"],
        "domainColor": ink["axis"], "tickColor": ink["axis"], "labelFont": FONT, "titleFont": FONT,
        "labelFontSize": 11, "titleFontSize": 11, "titleFontWeight": 700,
    }
    return {
        "background": SURFACE[mode],
        "font": FONT,
        "view": {"stroke": None},
        "axis": axis,
        "legend": {"labelColor": ink["text"], "titleColor": ink["muted"], "labelFont": FONT,
                   "titleFont": FONT, "orient": "top", "labelFontSize": 11, "titleFontSize": 11},
        "range": {"category": CATEGORICAL[mode], "heatmap": SEQUENTIAL[mode], "ramp": SEQUENTIAL[mode],
                  "ordinal": CELL_TEXT[mode]},
        "text": {"color": ink["text"], "font": FONT, "fontSize": 11},
        "mark": {"color": CATEGORICAL[mode][0]},
    }
