"""Charts made by code from SQL rows (plan v4 V1-V3).

- `rules.py`: row shape -> chart type (bar, line, heat map, range; scatter only when asked).
- `spec.py`: rows -> Vega-Lite spec (Altair). The browser draws it (web/src/charts/Chart.tsx).
- `check.py`: every value in a spec is in the SQL rows; else no chart.
- `palette.py`: the one palette, light and dark (same values as web/src/charts/theme.ts).
- `samples.py` + `router.py`: 4 sample charts from the warehouse for the /dev/ui page (admin only).
"""
