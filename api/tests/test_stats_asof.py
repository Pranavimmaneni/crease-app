"""W-46 (AE-11): a real `as_of` in the agent SQL. With ToolContext.as_of set, no tool gives data from a match on or
after that date. Every allowed table is checked: the newest match a dated query can reach is before `as_of`, or the
table is refused. The check joins the dated query to the undated tables, so a leak cannot hide. No model."""
import pytest

from app.analyst import core
from app.data import allowlist, sqlguard
from app.tools import asof
from app.tools.base import ToolContext
from app.tools.stats_tools import check_coverage, get_balls, resolve_entities, run_sql
from tests.test_stats_agent import FakeProvider
from tests.warehouse_fixture import needs_warehouse, warehouse

pytestmark = needs_warehouse

AS_OF = "2025-06-01"  # IPL 2025 ends on 3 June: one season runs across the date
SURYAVANSHI = 1566
UNDATED = {"mart_batter_vs_bowler", "mart_matchup_style_venue", "mart_venue_profile", "mart_wagon_by_kind",
           "mart_player_form_current", "ref_research_principles", "ref_style_gap_players"}


def ctx(as_of=AS_OF):
    wh = warehouse()
    return ToolContext(warehouse=wh, pages=wh, as_of=as_of)


def _newest_reached(wh, table: str, as_of: str) -> str | None:
    """The newest match date that `SELECT * FROM table` reaches after the rewrite, read through undated tables."""
    scoped = asof.scope(sqlguard.check(f"SELECT * FROM {table}", dialect=wh.backend, row_cap=10**9).sql, as_of, wh,
                        wh.backend)
    cols = asof.columns(wh, table)
    if "match_date" in cols:
        q = f"SELECT MAX(x.match_date) FROM ({scoped}) x"
    elif "match_id" in cols:
        q = f"SELECT MAX(m.match_date) FROM ({scoped}) x JOIN matches m ON m.match_id = x.match_id"
    elif "delivery_id" in cols:
        q = f"SELECT MAX(c.match_date) FROM ({scoped}) x JOIN core_ball c ON c.delivery_id = x.delivery_id"
    elif {"competition_id", "season_key"} <= cols:
        q = (f"SELECT MAX(s.last_match_date) FROM ({scoped}) x JOIN core_season s "
             f"ON s.competition_id = x.competition_id AND s.season_key = x.season_key")
    elif table == "ref_rule_change_points":
        q = f"SELECT MAX(x.valid_from_date) FROM ({scoped}) x"
    elif table == "core_player":
        q = f"SELECT MAX(x.t20i_first_date) FROM ({scoped}) x"
    else:
        assert table in asof.STATIC or table == "core_venue", table
        assert not {"match_date", "match_id", "delivery_id", "season_key", "last_match_date"} & {
            c.lower() for c in wh.query(f"SELECT * FROM ({scoped}) x LIMIT 0").columns}
        return None
    value = wh.query(q).scalar()
    return None if value is None else str(value)[:10]


@pytest.mark.parametrize("as_of", [AS_OF, "2026-12-22"])
def test_no_allowed_table_reaches_a_match_on_or_after_as_of(as_of):
    wh = warehouse()
    refused, checked = set(), 0
    for table in sorted(allowlist.ask_tables()):
        try:
            newest = _newest_reached(wh, table, as_of)
        except asof.AsOfError as error:
            refused.add(table)
            assert "no match date" in str(error) or "not on this warehouse" in str(error)
            continue
        checked += 1
        assert newest is None or newest < as_of, (table, newest)
    assert UNDATED <= refused
    assert refused - UNDATED <= {"commentary_public"}  # not on the DuckDB snapshot
    assert checked >= 50


def test_the_rewrite_keeps_aliases_ctes_and_the_limit():
    wh = warehouse()
    sql = sqlguard.check("WITH x AS (SELECT b.match_id FROM core_ball b WHERE b.batter_id = 1566) "
                         "SELECT COUNT(DISTINCT x.match_id) AS n FROM x JOIN matches m ON m.match_id = x.match_id",
                         dialect=wh.backend).sql
    out = asof.scope(sql, AS_OF, wh, wh.backend)
    assert out.count("match_date < '2025-06-01'") == 2 and "AS b" in out and "AS m" in out and "LIMIT" in out
    with pytest.raises(asof.AsOfError):
        asof.scope(sql, "1 June", wh, wh.backend)
    with pytest.raises(asof.AsOfError):
        asof.check_date("2025-13-01")


def test_run_sql_with_as_of_equals_hand_sql():
    c = ctx()
    out = run_sql(c, f"SELECT SUM(runs_batter) AS runs, COUNT(*) AS balls, MAX(match_date) AS last FROM core_ball "
                     f"WHERE batter_id = {SURYAVANSHI} AND NOT is_super_over AND wides = 0", "runs")
    hand = warehouse().query("SELECT SUM(runs_batter), COUNT(*), MAX(match_date) FROM core_ball WHERE batter_id = :p "
                             "AND NOT is_super_over AND wides = 0 AND match_date < :d",
                             {"p": SURYAVANSHI, "d": AS_OF}).rows[0]
    assert out["rows"][0][:2] == list(hand[:2]) and str(out["rows"][0][2]) < AS_OF
    assert "match_date < '2025-06-01'" in c.queries[out["query_id"]]["sql"]  # the SQL that ran is kept
    no_date = run_sql(ctx(None), f"SELECT COUNT(*) AS balls FROM core_ball WHERE batter_id = {SURYAVANSHI}", "x")
    assert no_date["rows"][0][0] > out["rows"][0][1]  # he has balls after the date: the cut is real


def test_an_undated_mart_is_refused_with_a_hint():
    out = run_sql(ctx(), f"SELECT * FROM mart_batter_vs_bowler WHERE batter_id = {SURYAVANSHI}", "x")
    assert "no match date" in out["error"] and "core_ball" in out["error"]
    assert "rows" in run_sql(ctx(None), f"SELECT * FROM mart_batter_vs_bowler WHERE batter_id = {SURYAVANSHI}", "x")


def test_get_balls_resolve_and_coverage_stop_at_as_of():
    c = ctx()
    out = get_balls(c, f"SELECT delivery_id FROM core_ball WHERE batter_id = {SURYAVANSHI}", limit=10_000)
    assert out["balls"] and all(str(b["date"]) < AS_OF for b in out["balls"])
    hand = warehouse().query("SELECT COUNT(*) FROM core_ball WHERE batter_id = :p AND match_date < :d",
                             {"p": SURYAVANSHI, "d": AS_OF}).scalar()
    assert out["ball_count"] == hand

    found = resolve_entities(c, ["Vaibhav Suryavanshi"])
    rows = [m for r in found["results"] for m in r["matches"] if m["entity_id"] == SURYAVANSHI]
    assert rows and all(r.get("last_match") is None or str(r["last_match"]) < AS_OF for r in rows)

    cov = check_coverage(c, "line_length", "IPL")
    assert "before 2025-06-01" in cov["scope"]
    assert all(s["season_key"] != "2025" for p in cov["parts"] for s in p["below_90"])


def test_the_agent_is_told_the_date_and_the_analyst_passes_it(monkeypatch):
    from app.agents import stats_agent

    p = FakeProvider([])
    stats_agent.answer("Runs of Vaibhav Suryavanshi", p, ctx=ctx())
    assert "only matches before 2025-06-01" in p.chats[0]["user"]

    seen = {}

    def fake_answer(question, provider, *, ctx):
        seen["as_of"], seen["q"] = ctx.as_of, question
        raise RuntimeError("stop")
    monkeypatch.setattr(stats_agent, "answer", fake_answer)
    out = core.run_question("Runs of Vaibhav Suryavanshi", p, as_of="2026-12-22")
    assert seen == {"as_of": "2026-12-22", "q": "Runs of Vaibhav Suryavanshi Use only matches before 2026-12-22."}
    assert out["status"] == "failed"
