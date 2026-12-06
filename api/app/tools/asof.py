"""W-46 (AE-11): a real `as_of` for the agent SQL. With `ToolContext.as_of` set, no tool returns data from a match on
or after that date.

`scope(sql, as_of, wh)` takes SQL that already passed `sqlguard.check` and puts every table reference in a dated
subquery with the same name or alias:
- a table with `match_date`: `WHERE match_date < as_of`;
- a table with `match_id`: only the matches before `as_of`;
- a table with `delivery_id`: only the balls of those matches;
- a season table (`competition_id`, `season_key`): only the seasons whose last match is before `as_of`;
- `core_player`, `core_venue`: the columns that do not change with time (caps only when they came before `as_of`);
- a table in STATIC (names, codes, definitions): as it is;
- every other table (a mart with no date, such as career or "current" marts): refused, with a hint.

The date is checked with `datetime.date.fromisoformat` and written as an ISO literal by code; no model or user text
goes into the SQL. The model's own SQL text is not changed in any other way.
"""
from __future__ import annotations

import datetime

import sqlglot
from sqlglot import exp

from app.data.sqlguard import reads_cte
from app.data.warehouse import Warehouse

# No row of these tables comes from a match: names, codes, definitions, field geometry.
STATIC = frozenset({"bowling_styles", "competitions", "players", "teams", "venues", "venue_aliases", "ref_aliases",
                    "ref_glossary", "ref_field_position_geometry", "ref_tag_ontology_v2"})

# Columns that do not change with time. Caps, debut dates and match counts are left out or dated.
_PLAYER_COLUMNS = ("player_id", "scorecard_name", "full_name", "cricsheet_key", "cricinfo_id", "batting_hand",
                   "batting_hand_source", "bowling_style", "bowling_arm", "pace_or_spin", "spin_type",
                   "bowling_style_source", "playing_role", "bowl_kind", "date_of_birth", "dob_source", "country",
                   "country_source", "role_source", "height_cm", "height_source", "nationality", "nationality_source")
_VENUE_COLUMNS = ("venue_id", "name", "city", "country", "latitude", "longitude", "coord_basis", "coord_confidence",
                  "elevation_m", "timezone", "boundary_straight_m", "boundary_square_m", "playing_area_m2",
                  "six_difficulty", "field_shape", "boundary_basis", "osm_radial_mean_m", "osm_radial_min_m",
                  "osm_radial_max_m", "osm_plausible", "capacity", "established_year", "end_names", "boundary_mean_m")
_HINT = ("with a match date set, use core_ball, matches or core_player_match (they have match_date), or a season "
         "mart such as mart_batter_phase (whole seasons before the date)")


class AsOfError(ValueError):
    pass


def check_date(as_of: str) -> str:
    try:
        return datetime.date.fromisoformat(str(as_of)[:10]).isoformat()
    except ValueError as error:
        raise AsOfError(f"as_of must be a date YYYY-MM-DD, not {as_of!r}") from error


_COLUMNS: dict[tuple[int, str], frozenset[str]] = {}


def columns(wh: Warehouse, table: str) -> frozenset[str]:
    """The table's column names (the name is from the allow-list, checked by sqlguard). Cached per warehouse."""
    key = (id(wh), table)
    if key not in _COLUMNS:
        try:
            _COLUMNS[key] = frozenset(c.lower() for c in wh.query(f"SELECT * FROM {table} LIMIT 0").columns)
        except Exception as error:  # noqa: BLE001 - a table missing on this warehouse: refuse, do not guess
            raise AsOfError(f"table '{table}' is not on this warehouse") from error
    return _COLUMNS[key]


def dated_select(table: str, cols: frozenset[str], day: str) -> str | None:
    """The SELECT that keeps only rows from before `day` (ISO, checked), or None when the table has no date."""
    d = f"'{day}'"
    if table == "core_player":
        caps = [f"(t20i_first_date IS NOT NULL AND t20i_first_date < {d}) AS t20i_capped",
                f"CASE WHEN t20i_first_date < {d} THEN t20i_first_date END AS t20i_first_date"]
        return f"SELECT {', '.join(_PLAYER_COLUMNS)}, {', '.join(caps)} FROM core_player"
    if table == "core_venue":
        return f"SELECT {', '.join(_VENUE_COLUMNS)} FROM core_venue"
    if table in STATIC:
        return f"SELECT * FROM {table}"
    if "match_date" in cols:
        return f"SELECT * FROM {table} WHERE match_date < {d}"
    if "match_id" in cols:
        return f"SELECT * FROM {table} WHERE match_id IN (SELECT match_id FROM matches WHERE match_date < {d})"
    if "delivery_id" in cols:
        return f"SELECT * FROM {table} WHERE delivery_id IN (SELECT delivery_id FROM core_ball WHERE match_date < {d})"
    if {"competition_id", "season_key"} <= cols:
        return (f"SELECT * FROM {table} WHERE (competition_id, season_key) IN "
                f"(SELECT competition_id, season_key FROM core_season WHERE last_match_date < {d})")
    if table == "ref_rule_change_points":
        return f"SELECT * FROM {table} WHERE valid_from_date < {d}"
    return None


def scope(sql: str, as_of: str, wh: Warehouse, dialect: str = "duckdb") -> str:
    """Checked SQL -> the same SQL on dated subqueries. Raises AsOfError for a table with no date."""
    day = check_date(as_of)
    tree = sqlglot.parse_one(sql, read=dialect)
    tables = [t for t in tree.find_all(exp.Table) if not reads_cte(t)]
    for table in tables:
        name = table.name.lower()
        inner = dated_select(name, columns(wh, name), day)
        if inner is None:
            raise AsOfError(f"table '{name}' has no match date, so it can hold matches on or after {day}; {_HINT}")
        alias = table.alias or table.name
        table.replace(exp.Subquery(this=sqlglot.parse_one(inner, read="duckdb"),
                                   alias=exp.TableAlias(this=exp.to_identifier(alias))))
    return tree.sql(dialect=dialect)
