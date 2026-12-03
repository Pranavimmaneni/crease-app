"""The six stats tools on the DuckDB snapshot, plus a check that their fixed SQL also parses as Postgres."""
import pytest
import sqlglot

from app.data.warehouse import QueryResult
from app.tools.base import ToolContext, run_tool
from app.tools.stats_tools import STATS_TOOLS, TOOLS_BY_NAME
from tests.warehouse_fixture import needs_warehouse, warehouse

pytestmark = needs_warehouse

KOHLI = 4196
IPL = 2


class Recorder:
    """Wraps a warehouse and keeps every SQL text it runs."""
    def __init__(self, inner):
        self.inner, self.backend, self.seen = inner, inner.backend, []

    def query(self, sql, params=None, **kw) -> QueryResult:
        self.seen.append(sql)
        return self.inner.query(sql, params, **kw)

    def close(self):
        pass


def ctx() -> ToolContext:
    return ToolContext(warehouse=warehouse(), pages=warehouse())


def call(c, name, data):
    return run_tool(c, TOOLS_BY_NAME[name], data)


def test_tool_schemas_are_strict():
    assert [t.name for t in STATS_TOOLS] == ["resolve_entities", "lookup_glossary", "get_schema", "check_coverage",
                                            "run_sql", "get_balls"]
    for t in STATS_TOOLS:
        assert t.input_schema["type"] == "object"
        assert t.input_schema["additionalProperties"] is False
        assert set(t.input_schema["required"]) <= set(t.input_schema["properties"])


def test_resolve_entities_finds_ids_and_flags_ambiguity():
    r, err = call(ctx(), "resolve_entities", {"mentions": ["Virat Kohli", "Kohli", "RCB", "IPL", "Wankhede"]})
    assert not err
    by = {x["mention"]: x["matches"] for x in r["results"]}
    assert by["Virat Kohli"][0]["entity_id"] == KOHLI and not by["Virat Kohli"][0]["ambiguous"]
    assert by["Kohli"][0]["entity_id"] == KOHLI and by["Kohli"][0]["ambiguous"]  # most active first
    assert {m["canonical_team_id"] for m in by["RCB"]} == {39}
    assert by["IPL"][0] == {"entity_type": "competition", "entity_id": IPL, "name": "Indian Premier League",
                            "short_name": "IPL", "score": 1.0, "ambiguous": False}
    assert by["Wankhede"][0]["entity_type"] == "venue"


def test_lookup_glossary():
    r, _ = call(ctx(), "lookup_glossary", {"terms": ["death overs", "economy rate", "xyzzy"]})
    got = {t["query"]: t for t in r["terms"]}
    assert got["death overs"]["sql"].endswith("phase = 3")
    assert "wides" in got["economy rate"]["sql"] and "noballs" in got["economy rate"]["sql"]
    assert r["unmatched"] == ["xyzzy"]


def test_get_schema_refuses_tables_off_the_allow_list():
    r, _ = call(ctx(), "get_schema", {"tables": ["core_ball", "users", "stg_espn_story_facts"]})
    assert [t["name"] for t in r["tables"]] == ["core_ball"]
    assert set(r["not_allowed"]) == {"users", "stg_espn_story_facts"}
    cols = {c["name"]: c for c in r["tables"][0]["columns"]}
    assert "meaning" in cols["over_no"]


def test_check_coverage_gives_a_note_below_90_percent():
    r, _ = call(ctx(), "check_coverage", {"layer": "line_length", "competition": "IPL", "season_key": "2025"})
    assert r["pct"] == 1.5 and r["coverage_note"].startswith("Coverage note")  # freeze 2: 253 of 17,285 balls
    r, _ = call(ctx(), "check_coverage", {"layer": "balls", "competition": "IPL"})
    assert r["pct"] == 100.0 and r["coverage_note"] is None
    r, err = call(ctx(), "check_coverage", {"layer": "balls", "competition": "XYZ"})
    assert err


def test_run_sql_known_value_and_sample():
    c = ctx()
    r, err = call(c, "run_sql", {"purpose": "Kohli IPL 2016", "sql": (
        "SELECT SUM(runs_batter) AS runs, SUM(CASE WHEN is_ball_faced THEN 1 ELSE 0 END) AS balls, "
        "COUNT(DISTINCT match_id) AS matches FROM core_ball "
        f"WHERE batter_id = {KOHLI} AND competition_id = {IPL} AND season_key = '2016' AND is_super_over = FALSE")})
    assert not err
    assert r["rows"] == [[973, 640, 16]]  # ESPNcricinfo: 973 runs, 640 balls, 16 matches
    assert r["sample"] == {"balls": 640, "matches": 16}
    assert r["query_id"] in c.queries


def test_run_sql_refuses_and_logs():
    c = ctx()
    r, err = call(c, "run_sql", {"sql": "DELETE FROM matches", "purpose": "x"})
    assert err and r["error"].startswith("refused")
    assert c.calls[-1].is_error


def test_bad_input_is_an_error_not_a_crash():
    r, err = call(ctx(), "run_sql", {"sql": "SELECT 1", "purpose": "x", "extra": 1})
    assert err and "unknown field" in r["error"]
    r, err = call(ctx(), "get_balls", "{not json")
    assert err


def test_get_balls_count_equals_the_sample():
    sql = (f"SELECT delivery_id FROM core_ball WHERE batter_id = {KOHLI} AND competition_id = {IPL} "
           "AND season_key = '2016' AND is_super_over = FALSE AND is_ball_faced")
    r, err = call(ctx(), "get_balls", {"balls_sql": sql, "limit": 3})
    assert not err
    assert r["ball_count"] == 640 and r["sample"]["matches"] == 16 and len(r["balls"]) == 3
    assert r["balls"][0]["espn_url"].startswith("https://www.espncricinfo.com/")
    r, err = call(ctx(), "get_balls", {"balls_sql": "SELECT match_id FROM matches"})
    assert err and "delivery_id" in r["error"]


def test_fixed_tool_sql_parses_as_postgres():
    rec = Recorder(warehouse())
    c = ToolContext(warehouse=rec, pages=rec)
    call(c, "resolve_entities", {"mentions": ["Kohli", "RCB", "IPL"]})
    call(c, "lookup_glossary", {"terms": ["economy"]})
    call(c, "get_schema", {"tables": ["core_ball"]})
    call(c, "check_coverage", {"layer": "captain_keeper", "competition": "IPL", "season_key": "2024"})
    call(c, "get_balls", {"balls_sql": f"SELECT delivery_id FROM core_ball WHERE batter_id = {KOHLI} AND season_key = '2016'"})
    assert len(rec.seen) >= 8
    for sql in rec.seen:
        sqlglot.parse_one(sql, read="postgres")  # raises on syntax that Postgres does not have
        assert "GROUP BY ALL" not in sql.upper() and "ILIKE" not in sql.upper()


@pytest.mark.parametrize("layer", ["balls", "line_length", "wagon", "commentary", "styles", "batting_hand",
                                   "weather", "start_time", "captain_keeper"])
def test_every_coverage_layer_has_data(layer):
    r, err = call(ctx(), "check_coverage", {"layer": layer})
    assert not err and r["pct"] is not None
