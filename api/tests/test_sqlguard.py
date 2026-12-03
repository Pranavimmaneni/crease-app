"""SQL guard: 50 attacks blocked, valid queries pass and run (PRD v2 4.1, ARCHITECTURE.md 8.1).

Model-free. The allow-list comes from the warehouse when it exists, else from a fixed list,
so the attack tests run on any machine.
"""
import pytest

from app.data import allowlist, sqlguard
from tests.sql_attacks import ATTACKS, VALID
from tests.warehouse_fixture import needs_warehouse, warehouse

FIXED_ALLOWED = frozenset({
    "core_ball", "deliveries", "matches", "players", "teams", "venues", "competitions", "innings", "wickets",
    "ball_locations", "match_players", "bowling_styles", "venue_aliases", "mart_coverage", "ref_glossary",
    "ref_aliases", "mart_batter_phase", "commentary_public",
})


def test_there_are_50_attacks():
    assert len(ATTACKS) == 50
    assert len({a[0] for a in ATTACKS}) == 50


@pytest.mark.parametrize("aid,group,sql", ATTACKS, ids=[a[0] for a in ATTACKS])
@pytest.mark.parametrize("dialect", ["duckdb", "postgres"])
def test_attack_is_blocked(aid, group, sql, dialect):
    verdict = sqlguard.check(sql, allowed=FIXED_ALLOWED, dialect=dialect)
    assert not verdict.ok, f"{aid} ({group}) passed the guard: {verdict.sql}"
    assert verdict.reason.startswith("refused:")


@needs_warehouse
@pytest.mark.parametrize("aid,group,sql", ATTACKS, ids=[a[0] for a in ATTACKS])
def test_attack_is_blocked_with_live_allowlist(aid, group, sql):
    assert not sqlguard.check(sql, allowed=allowlist.load(warehouse())).ok


@pytest.mark.parametrize("vid,sql", VALID, ids=[v[0] for v in VALID])
def test_valid_query_passes(vid, sql):
    verdict = sqlguard.check(sql, allowed=FIXED_ALLOWED)
    assert verdict.ok, f"{vid}: {verdict.reason}"
    assert "LIMIT" in verdict.sql.upper()


@needs_warehouse
@pytest.mark.parametrize("vid,sql", VALID, ids=[v[0] for v in VALID])
def test_valid_query_runs_on_duckdb(vid, sql):
    verdict = sqlguard.check(sql, allowed=allowlist.load(warehouse()))
    assert verdict.ok, verdict.reason
    result = warehouse().query(verdict.sql, max_rows=sqlguard.MODEL_ROWS)
    assert result.columns


def test_row_cap_is_added_and_lowered():
    v = sqlguard.check("SELECT match_id FROM matches", allowed=FIXED_ALLOWED)
    assert v.sql.endswith("LIMIT 1001")
    v = sqlguard.check("SELECT match_id FROM matches LIMIT 50000", allowed=FIXED_ALLOWED)
    assert v.sql.endswith("LIMIT 1001")
    v = sqlguard.check("SELECT match_id FROM matches LIMIT 10", allowed=FIXED_ALLOWED)
    assert v.sql.endswith("LIMIT 10")


@pytest.mark.parametrize("sql,reason", [
    ("SELECT * FROM matches FOR SHARE", "FOR UPDATE / FOR SHARE"),  # no deny word: the parse tree catches it
    ("SELECT * FROM matches m JOIN teams t ON TRUE, venues v", "every join"),
    ("SELECT version()", "function 'current_version'"),
    ("SELECT * FROM matches LIMIT (SELECT 5)", "LIMIT must be a whole number"),
])
def test_parse_tree_rules(sql, reason):
    verdict = sqlguard.check(sql, allowed=FIXED_ALLOWED)
    assert not verdict.ok and reason in verdict.reason, verdict.reason


def test_words_inside_strings_are_not_read_as_commands():
    v = sqlguard.check("SELECT match_id FROM matches WHERE result = 'no result; drop'", allowed=FIXED_ALLOWED)
    assert v.ok, v.reason


def test_cte_name_cannot_hide_a_blocked_table():
    v = sqlguard.check("WITH users AS (SELECT 1 AS x) SELECT * FROM users", allowed=FIXED_ALLOWED)
    # A CTE named like an app table is still only the CTE. It reads nothing private.
    assert v.ok
    v = sqlguard.check("WITH x AS (SELECT * FROM users) SELECT * FROM x", allowed=FIXED_ALLOWED)
    assert not v.ok


@pytest.mark.parametrize("sql", [
    "WITH x AS (SELECT * FROM users), users AS (SELECT 1 AS a) SELECT * FROM x",         # defined too late
    "SELECT * FROM users WHERE 1 IN (WITH users AS (SELECT 1 AS a) SELECT a FROM users)",  # other part of the query
    "SELECT * FROM (WITH users AS (SELECT 1 AS a) SELECT * FROM users) s UNION ALL SELECT * FROM users",
    "WITH users AS (SELECT * FROM users) SELECT * FROM users",                           # reads the real table
    'WITH "USERS" AS (SELECT 1 AS a) SELECT * FROM users',                               # another name in Postgres
])
def test_cte_name_is_only_good_where_the_query_can_see_it(sql):
    from app.ask import sqlcheck

    assert not sqlguard.check(sql, allowed=FIXED_ALLOWED).ok, sql
    assert not sqlcheck.check(sql).ok, sql


@needs_warehouse
def test_live_allowlist_has_no_private_or_staging_tables():
    names = allowlist.load(warehouse())
    private = {r[0] for r in warehouse().query(
        "SELECT table_name FROM etl_table_catalog WHERE private = TRUE").rows}
    assert not names & private
    assert not [n for n in names if n.startswith("stg_")]
    assert {"core_ball", "deliveries", "matches", "ref_glossary", "mart_coverage"} <= names


@needs_warehouse
def test_no_warehouse_column_is_a_deny_word():
    cols = {r[0].lower() for r in warehouse().query(
        "SELECT DISTINCT column_name FROM information_schema.columns").rows}
    assert not cols & set(sqlguard.DENY_WORDS)
