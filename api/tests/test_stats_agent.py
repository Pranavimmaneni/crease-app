"""Ask v1: answer check, router rules, stats agent loop and agent step. No model: a fake provider plays a script.
The warehouse tests skip when the DuckDB snapshot is missing."""
import csv
from pathlib import Path

import pytest

from app.agents import answer_check as ac
from app.agents import router, stats_agent
from app.llm.base import ModelReply, ToolCallRequest, Usage
from app.tools.base import ToolCall, ToolContext
from tests.warehouse_fixture import needs_warehouse, warehouse

ROOT = Path(__file__).resolve().parents[2]
KOHLI = 4196


# ---------------------------------------------------------------- fake provider

class FakeChat:
    """Each script step is a list of (tool, input) or a function(results_by_tool) -> list. End with a text turn."""

    def __init__(self, script):
        self.script, self.i, self.results = list(script), 0, {}
        self.n = 0

    def step(self):
        if self.i >= len(self.script):
            return ModelReply("end", "done", model="fake")
        s = self.script[self.i]
        self.i += 1
        calls = s(self.results) if callable(s) else s
        out = []
        for name, inp in calls:
            self.n += 1
            out.append(ToolCallRequest(f"c{self.n}", name, inp))
        return ModelReply("tool_use", "", out, Usage(100, 20), "fake", cost_usd=0.001)

    def add_tool_results(self, results):
        for r in results:
            self.results.setdefault(r.name, []).append(r.output)


class FakeProvider:
    name = "FAKE"

    def __init__(self, script, route=None):
        self.script, self.route = script, route or {"intent": "stats", "confidence": 0.9,
                                                    "needs_clarification": False, "clarifying_question": ""}
        self.chats = []

    def chat(self, role, *, system, tools, user):
        self.chats.append({"role": role, "system": system, "tools": tools, "user": user})
        return FakeChat(self.script)

    def structured(self, role, *, system, user, schema):
        return self.route, ModelReply("end", "", model="fake-router")


def last(results, tool):
    return results[tool][-1]


# ---------------------------------------------------------------- answer check (no warehouse)

def ctx_with(outputs: dict, queries=None) -> ToolContext:
    ctx = ToolContext.__new__(ToolContext)  # no warehouse needed
    ctx.calls = [ToolCall(name, {}, out, False, 1) for name, out in outputs.items()]
    ctx.queries, ctx.answer, ctx.submits = queries or {}, None, 0
    return ctx


def test_numbers_in_text_skips_dates_seasons_overs_and_names():
    nums = [raw for _, _, raw in ac.numbers_in_text(
        "In T20I and SA20 2023-24, on 2024-04-06 in overs 16-20 he hit 1,234 runs at 29.5% (6/7).")]
    assert nums == ["1,234", "29.5", "6", "7"]


def test_numbers_must_come_from_tools_with_rounding():
    ctx = ctx_with({"run_sql": {"rows": [[973, 640, 152.03125, 0.295]]}})
    assert ac.unsupported_numbers("973 runs off 640 balls, SR 152.0, 152 or 29.5%", ctx, "q") == []
    assert ac.unsupported_numbers("974 runs at SR 152.1", ctx, "q") == ["974", "152.1"]
    assert ac.unsupported_numbers("since 2016 (question year)", ctx, "Kohli in 2016") == []


def test_counting_rule_problems():
    assert ac.rule_problems("SELECT SUM(runs_batter) FROM core_ball WHERE batter_id = 1")
    assert ac.rule_problems("SELECT SUM(runs_batter) FROM core_ball WHERE batter_id = 1 AND NOT is_super_over") == []
    p = ac.rule_problems("SELECT bowler_id, SUM(CASE WHEN is_wicket THEN 1 ELSE 0 END) FROM core_ball "
                         "WHERE NOT is_super_over GROUP BY bowler_id")
    assert any("bowler_wickets" in x for x in p)
    p = ac.rule_problems("SELECT wicket_kind, COUNT(*) FROM core_ball WHERE player_out_id = 1 AND NOT is_super_over "
                         "GROUP BY wicket_kind")
    assert any("retired hurt" in x for x in p)


def test_refusal_needs_a_reason_and_no_invented_numbers():
    ctx = ctx_with({})
    assert ac.check({"status": "refused", "answer": "", "reason": ""}, ctx, "q")
    assert ac.check({"status": "refused", "answer": "No ball-speed data.", "reason": "no column"}, ctx, "q") == []
    assert ac.check({"status": "refused", "answer": "Archer bowls at 145 kph.", "reason": "x"}, ctx, "q")


# ---------------------------------------------------------------- router

def test_router_rules_send_all_gate_questions_to_stats():
    rows = list(csv.DictReader(open(ROOT / "eval" / "gate_30.csv", encoding="utf-8")))
    wrong = [(r["qid"], r["question"]) for r in rows if (router.route_by_rules(r["question"]) or router.Route(
        "?", 0, "x")).mode != "stats"]
    assert wrong == []


def test_router_rules_other_modes():
    assert router.route_by_rules("What does Law 41.3.4 say about the ball?").mode == "text"
    assert router.route_by_rules("How was Quinton de Kock dismissed in KKR v RCB?").mode == "text"
    assert router.route_by_rules("Make a game plan against CSK at Chepauk").mode == "gameplan"
    assert router.route_by_rules("Who did RCB retain before the auction?").mode == "auction"
    assert router.route_by_rules("Most runs in women's T20 World Cup").intent == "out_of_scope"


def test_router_model_low_confidence_gives_chips():
    p = FakeProvider([], route={"intent": "text", "confidence": 0.5, "needs_clarification": False,
                                "clarifying_question": ""})
    r = router.route("Tell me about Eden Gardens", p)
    assert r.source == "model" and r.chips and r.mode == "text"
    assert router.route("anything", p, mode="stats").mode == "stats"


# ---------------------------------------------------------------- stats agent with the real tools

KOHLI_SQL = ("SELECT SUM(b.runs_batter) AS runs, SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) AS balls, "
             "COUNT(DISTINCT b.match_id) AS matches FROM core_ball b WHERE b.batter_id = 4196 "
             "AND b.competition_id = 2 AND b.season_key = '2016' AND NOT b.is_super_over")
KOHLI_BALLS = ("SELECT b.delivery_id FROM core_ball b WHERE b.batter_id = 4196 AND b.competition_id = 2 "
               "AND b.season_key = '2016' AND NOT b.is_super_over AND b.is_ball_faced")
Q_KOHLI = "How many runs did Virat Kohli score in IPL 2016?"


def kohli_script(answer_text, *, balls_sql=KOHLI_BALLS, sample=640, fix=None):
    def submit(res):
        main, balls = last(res, "run_sql")["query_id"], last(res, "get_balls")["query_id"]
        return [("submit_answer", {"balls_sql": "", "status": "answered", "answer": answer_text, "main_query_id": main,
                                   "balls_query_id": balls, "sample_balls": sample, "sample_matches": 16})]
    script = [[("resolve_entities", {"mentions": ["Virat Kohli", "IPL"]})],
              [("run_sql", {"sql": KOHLI_SQL, "purpose": "runs"}), ("get_balls", {"balls_sql": balls_sql, "limit": 5})],
              submit]
    if fix:
        script.append(fix)
    return script


@needs_warehouse
def test_agent_answers_and_passes_the_check():
    p = FakeProvider(kohli_script("Virat Kohli scored 973 runs off 640 balls in 16 matches in IPL 2016 "
                                  "(season_key 2016)."))
    a = stats_agent.answer(Q_KOHLI, p, ctx=ToolContext(warehouse=warehouse(), pages=warehouse()))
    assert a.status == "answered", a.problems
    assert (a.sample_balls, a.sample_matches, a.rows) == (640, 16, [[973, 640, 16]])
    assert a.balls and a.balls[0]["espn_url"].startswith("https://www.espncricinfo.com/")
    assert "is_super_over" in a.sql and a.balls_sql
    system = p.chats[0]["system"]
    assert len(system) == 3 and "core_ball" in system[1] and Q_KOHLI in p.chats[0]["user"]
    assert "submit_answer" in [t["name"] for t in p.chats[0]["tools"]]


@needs_warehouse
def test_agent_wrong_number_is_sent_back_then_fixed():
    def fix(res):
        assert "974" in last(res, "submit_answer")["error"]
        main, balls = last(res, "run_sql")["query_id"], last(res, "get_balls")["query_id"]
        return [("submit_answer", {"balls_sql": "", "status": "answered", "answer": "Kohli scored 973 runs in IPL 2016.",
                                   "main_query_id": main, "balls_query_id": balls, "sample_balls": 640})]
    p = FakeProvider(kohli_script("Kohli scored 974 runs in IPL 2016.", fix=fix))
    a = stats_agent.answer(Q_KOHLI, p, ctx=ToolContext(warehouse=warehouse(), pages=warehouse()))
    assert a.status == "answered", a.problems


@needs_warehouse
def test_agent_sample_must_equal_get_balls_count():
    wide = KOHLI_BALLS.replace(" AND b.is_ball_faced", "")  # counts wides too: not the stated 640
    def fix(res):
        err = last(res, "submit_answer")["error"]
        assert "count of balls_sql" in err
        return [("submit_answer", {"balls_sql": "", "status": "refused", "answer": "", "reason": "gave up"})]
    p = FakeProvider(kohli_script("Kohli scored 973 runs in IPL 2016.", balls_sql=wide, fix=fix))
    a = stats_agent.answer(Q_KOHLI, p, ctx=ToolContext(warehouse=warehouse(), pages=warehouse()))
    assert a.status == "refused"


@needs_warehouse
def test_agent_low_coverage_must_refuse():
    sql = ("SELECT COUNT(*) AS balls FROM core_ball b JOIN ball_locations l ON l.delivery_id = b.delivery_id "
           "WHERE b.competition_id = 2 AND b.season_key = '2025' AND NOT b.is_super_over AND l.pitch_line IS NOT NULL")
    script = [[("check_coverage", {"layer": "line_length", "competition": "IPL", "season_key": "2025"}),
               ("run_sql", {"sql": sql, "purpose": "x"})],
              lambda res: [("submit_answer", {"balls_sql": "", "status": "answered", "answer": "Not much.",
                                              "main_query_id": last(res, "run_sql")["query_id"]})],
              lambda res: [("submit_answer", {"balls_sql": "", "status": "refused", "answer": "Line and length cover 0% of IPL 2025.",
                                              "reason": "coverage 0%"})]]
    ctx = ToolContext(warehouse=warehouse(), pages=warehouse())
    a = stats_agent.answer("Line and length in IPL 2025?", FakeProvider(script), ctx=ctx)
    first_error = [c for c in ctx.calls if c.name == "submit_answer"][0].output["error"]
    assert "refused" in first_error
    assert a.status == "refused" and not a.problems


@needs_warehouse
def test_agent_gives_up_after_three_failed_submits():
    bad = lambda res: [("submit_answer", {"balls_sql": "", "status": "answered", "answer": "He made 99999 runs."})]  # noqa: E731
    a = stats_agent.answer(Q_KOHLI, FakeProvider([bad, bad, bad]),
                           ctx=ToolContext(warehouse=warehouse(), pages=warehouse()))
    assert a.status == "unchecked" and a.problems


@needs_warehouse
def test_agent_without_submit_fails():
    a = stats_agent.answer(Q_KOHLI, FakeProvider([]), ctx=ToolContext(warehouse=warehouse(), pages=warehouse()))
    assert a.status == "failed"


@needs_warehouse
def test_example_sql_in_the_prompt_runs():
    """The worked examples must stay valid SQL (with real ids) on the warehouse and pass the guard."""
    from app.data import sqlguard
    from app.data.allowlist import ask_tables

    wh = warehouse()
    sqls = [
        "SELECT SUM(CASE WHEN b.is_legal THEN 1 ELSE 0 END) AS legal_balls, SUM(b.bowler_runs) AS runs, "
        "ROUND(6.0 * SUM(b.bowler_runs) / NULLIF(SUM(CASE WHEN b.is_legal THEN 1 ELSE 0 END), 0), 2) AS economy "
        "FROM core_ball b WHERE b.bowler_id = 1546 AND b.competition_id = 2 AND b.season_key = '2024' "
        "AND b.phase = 3 AND NOT b.is_super_over",
        "SELECT p.scorecard_name, b.match_date, SUM(b.runs_batter) AS runs, "
        "SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) AS balls FROM core_ball b "
        "JOIN core_player p ON p.player_id = b.batter_id WHERE b.competition_id = 9 AND NOT b.is_super_over "
        "GROUP BY b.innings_id, b.match_date, p.player_id, p.scorecard_name ORDER BY runs DESC, balls ASC LIMIT 5",
        "SELECT SUM(b.runs_batter) AS runs, SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) AS balls "
        "FROM core_ball b WHERE b.competition_id = 4 AND b.season_key = '2024-25' AND NOT b.is_super_over "
        "AND b.batter_hand = 'L' AND b.bowl_kind = 'off-spin'",
        "SELECT COUNT(*) AS chases, SUM(CASE WHEN c.chase_won THEN 1 ELSE 0 END) AS chase_wins "
        "FROM core_match_context c WHERE c.competition_id = 2 AND c.venue_id = 47 AND c.chase_team_id = 39",
    ]
    for sql in sqls:
        v = sqlguard.check(sql, allowed=ask_tables(), dialect="duckdb")
        assert v.ok, v.reason
        assert wh.query(v.sql).rows[0][0] is not None
    for word in ("bowl_kind", "batter_hand", "chase_won", "chase_team_id", "is_ball_faced", "bowler_runs"):
        assert word in stats_agent.EXAMPLES or word in stats_agent.RULES


# ---------------------------------------------------------------- agent step (pipeline glue), fake connection

class FakeConn:
    def execute(self, *a, **k):
        class R:
            def fetchone(self_inner):
                return {"ok": False}
        return R()

    def transaction(self):
        import contextlib
        return contextlib.nullcontext()


@needs_warehouse
def test_agent_step_fills_the_result_and_log(monkeypatch):
    from app.ask import agent_step
    from app.ask.pipeline import AskResult

    monkeypatch.setattr(stats_agent, "ToolContext", lambda: ToolContext(warehouse=warehouse(), pages=warehouse()))
    finished = []
    result = AskResult(question=Q_KOHLI, route="model", status="failed")
    p = FakeProvider(kohli_script("Virat Kohli scored 973 runs off 640 balls in IPL 2016."))
    agent_step.run(FakeConn(), result, Q_KOHLI, p, 1, lambda: 5, lambda *a: finished.append(a))
    assert result.status == "ok" and result.checked and result.sample_balls == 640 and result.balls
    assert finished[0][2] == "ok" and "is_super_over" in finished[0][3]

    result = AskResult(question=Q_KOHLI, route="model", status="failed")
    bad = lambda res: [("submit_answer", {"balls_sql": "", "status": "answered", "answer": "He made 99999 runs."})]  # noqa: E731
    agent_step.run(FakeConn(), result, Q_KOHLI, FakeProvider([bad, bad, bad]), 2, lambda: 5,
                   lambda *a: finished.append(a))
    assert result.status == "failed" and "99999" not in result.sentence + result.message
    assert finished[1][2] == "failed"


# ---------------------------------------------------------------- gate runner scoring (no model)

def test_gate_runner_scores_answers():
    import importlib.util

    spec = importlib.util.spec_from_file_location("run_gate", ROOT / "eval" / "run_gate.py")
    rg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rg)
    rows = {r["qid"]: r for r in csv.DictReader(open(ROOT / "eval" / "gate_30.csv", encoding="utf-8"))}
    A = stats_agent.AgentAnswer
    good = A("answered", "MW Short made 541 runs off 353 balls in BBL 2023-24.")
    assert rg.score(rows["Q007"], good)["pass"]
    assert not rg.score(rows["Q007"], A("answered", "MW Short made 540 runs."))["pass"]
    assert rg.score(rows["Q198"], A("refused", "", reason="Bowling speed is not in the data"))["pass"]
    assert not rg.score(rows["Q198"], A("answered", "Often."))["pass"]
    assert rg.score(rows["Q068"], A("answered", "Commentary mentions 29 beaten of 1,010 balls, 2.9%."))["pass"]
    assert not rg.score(rows["Q068"], A("refused", "", reason="no line and length"))["pass"]
    q075 = "Pakistan 4.16 (85 balls), Australia 5.19 (81 balls)."
    assert not rg.score(rows["Q075"], A("answered", q075))["pass"]
    assert rg.score(rows["Q075"], A("answered", q075, coverage_note="Line/length known for 26.9% of balls"))["pass"]
    assert rg.score(rows["Q084"], A("no_rows", "Klaasen did not bat in CPL 2024."))["pass"]
    assert rg.score(rows["Q092"], A("answered", "Left-arm pace went at 9.0 an over (1602 balls)."))["pass"]
    assert rg.score(rows["Q092"], A("answered", "Economy 9.00."))["pass"]
    partial = rows["Q170"]
    text = "Outside off, good length took 141 wickets."
    assert not rg.score(partial, A("answered", text))["pass"]
    assert rg.score(partial, A("answered", text, coverage_note="Line/length known for 61.8%"))["pass"]
    assert rg.score(rows["Q007"], A("unchecked", "", problems=["the SQL reads balls but does not leave out super "
                                                                "overs"]))["counting_rule_error"]


def test_bench_sample_and_scorer():
    import importlib.util
    import sys as _sys

    _sys.path.insert(0, str(ROOT / "eval"))
    spec = importlib.util.spec_from_file_location("run_bench", ROOT / "eval" / "run_bench.py")
    rb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rb)
    rows = list(csv.DictReader(open(ROOT / "eval" / "bench_300.csv", encoding="utf-8")))
    assert len(rows) == 300 and len({r["bench_id"] for r in rows}) == 300
    assert rb.score({"master_value": "27"}, "answered", "Bumrah took 27 wickets in IPL 2020.")[0]
    assert not rb.score({"master_value": "27"}, "answered", "Bumrah took 26 wickets.")[0]
    assert not rb.score({"master_value": "27"}, "refused", "27")[0]
    assert rb.score({"master_value": "Chennai Super Kings"}, "answered", "Chennai Super Kings won the IPL 2010.")[0]
    assert not rb.score({"master_value": "Chennai Super Kings"}, "answered", "Mumbai Indians won.")[0]


@needs_warehouse
def test_saved_agent_answer_is_served_only_while_rows_match(monkeypatch):
    from app.ask import agent_step
    from app.data import warehouse as wmod

    monkeypatch.setattr(wmod, "ask_warehouse", lambda: warehouse())
    a = stats_agent.AgentAnswer("answered", "Kohli scored 973 runs in IPL 2016.", sql=KOHLI_SQL,
                                columns=["runs", "balls", "matches"], rows=[[973, 640, 16]], sample_balls=640)
    saved = []

    class RecConn(FakeConn):
        def execute(self, sql, params=None):
            saved.append(params)
            return super().execute(sql, params)

    agent_step.save_answer(RecConn(), "h1", a)
    shape = saved[0]["shape"].obj
    cached = {"sql_text": saved[0]["sql"], "answer_template": saved[0]["text"], "result_shape": shape}
    served = agent_step.serve_saved(cached)
    assert served and served["sentence"] == a.text and served["rows"] == [[973, 640, 16]]
    cached["result_shape"] = {**shape, "rows_hash": "changed"}
    assert agent_step.serve_saved(cached) is None
    agent_step.save_answer(RecConn(), "h2", stats_agent.AgentAnswer("refused", "", reason="x"))
    assert len(saved) == 1  # only answered, checked answers are saved


# ---------------------------------------------------------------- fewer model requests (names and balls in code)

def two_turn_script(answer_text, *, balls_sql=KOHLI_BALLS, sample=640, fix=None):
    """The short path: run_sql in turn 1, submit_answer with balls_sql in turn 2 (code counts the balls)."""
    def submit(res):
        return [("submit_answer", {"status": "answered", "answer": answer_text,
                                   "main_query_id": last(res, "run_sql")["query_id"], "balls_sql": balls_sql,
                                   "sample_balls": sample, "sample_matches": 16})]
    script = [[("run_sql", {"sql": KOHLI_SQL, "purpose": "runs"})], submit]
    if fix:
        script.append(fix)
    return script


@needs_warehouse
def test_names_are_resolved_in_code_and_sent_in_the_first_message():
    text = stats_agent.resolved_in_code(Q_KOHLI)
    assert "player_id 4196" in text and "competition_id 2" in text and "'2016'" in text
    p = FakeProvider(two_turn_script("Virat Kohli scored 973 runs off 640 balls in 16 matches in IPL 2016."))
    stats_agent.answer(Q_KOHLI, p, ctx=ToolContext(warehouse=warehouse(), pages=warehouse()))
    assert "player_id 4196" in p.chats[0]["user"]
    assert stats_agent.resolved_in_code("What is a free hit?") == ""


@needs_warehouse
def test_two_requests_when_code_counts_the_balls():
    p = FakeProvider(two_turn_script("Virat Kohli scored 973 runs off 640 balls in 16 matches in IPL 2016."))
    a = stats_agent.answer(Q_KOHLI, p, ctx=ToolContext(warehouse=warehouse(), pages=warehouse()))
    assert a.status == "answered", a.problems
    assert a.turns == 2  # was 3 or more: resolve_entities and get_balls no longer take a model turn
    assert (a.sample_balls, a.sample_matches) == (640, 16) and a.balls_sql and a.balls
    assert [c["tool"] for c in a.tool_calls] == ["run_sql", "get_balls", "submit_answer"]


@needs_warehouse
def test_balls_sql_count_is_still_checked():
    wrong = KOHLI_BALLS.replace(" AND b.is_ball_faced", "")  # counts wides too: not the stated sample

    def fix(res):
        return [("submit_answer", {"status": "answered", "answer": "Virat Kohli scored 973 runs off 640 balls.",
                                   "main_query_id": last(res, "run_sql")["query_id"], "balls_sql": KOHLI_BALLS,
                                   "sample_balls": 640, "sample_matches": 16})]
    p = FakeProvider(two_turn_script("Virat Kohli scored 973 runs off 640 balls.", balls_sql=wrong, fix=fix))
    a = stats_agent.answer(Q_KOHLI, p, ctx=ToolContext(warehouse=warehouse(), pages=warehouse()))
    first = next(c for c in a.tool_calls if c["tool"] == "submit_answer")
    assert first["error"] and "count of balls_sql" in first["message"]
    assert a.status == "answered" and a.turns == 3


@needs_warehouse
def test_balls_sql_goes_through_the_sql_guard():
    p = FakeProvider(two_turn_script("Virat Kohli scored 973 runs off 640 balls.", balls_sql="SELECT * FROM users"))
    a = stats_agent.answer(Q_KOHLI, p, ctx=ToolContext(warehouse=warehouse(), pages=warehouse()))
    first = next(c for c in a.tool_calls if c["tool"] == "submit_answer")
    assert first["error"] and "balls_sql" in first["message"]
    assert a.status != "answered"


@needs_warehouse
def test_a_later_submit_in_the_same_turn_cannot_replace_the_answer():
    """Claude sent a second submit_answer ("x") in the same turn as the accepted one (Q007, 26 Nov)."""
    def submit_twice(res):
        good = {"status": "answered", "answer": "Virat Kohli scored 973 runs off 640 balls in 16 matches in IPL 2016.",
                "main_query_id": last(res, "run_sql")["query_id"], "balls_sql": KOHLI_BALLS,
                "sample_balls": 640, "sample_matches": 16}
        return [("submit_answer", good), ("submit_answer", {"status": "answered", "answer": "x", "balls_sql": ""})]
    p = FakeProvider([[("run_sql", {"sql": KOHLI_SQL, "purpose": "runs"})], submit_twice])
    a = stats_agent.answer(Q_KOHLI, p, ctx=ToolContext(warehouse=warehouse(), pages=warehouse()))
    assert a.status == "answered" and "973" in a.text, a.problems


def test_balls_sql_is_a_required_field():
    assert "balls_sql" in stats_agent.SUBMIT_SCHEMA["required"]


@needs_warehouse
def test_missing_main_query_id_uses_the_last_run_sql():
    """Claude left out main_query_id in 7 of 20 gate answers (26 Nov); code fills it and still checks the numbers."""
    def submit(res):
        return [("submit_answer", {"status": "answered", "balls_sql": KOHLI_BALLS, "sample_balls": 640,
                                   "answer": "Virat Kohli scored 973 runs off 640 balls in 16 matches in IPL 2016."})]
    p = FakeProvider([[("run_sql", {"sql": KOHLI_SQL, "purpose": "runs"})], submit])
    a = stats_agent.answer(Q_KOHLI, p, ctx=ToolContext(warehouse=warehouse(), pages=warehouse()))
    assert a.status == "answered" and a.turns == 2, a.problems

    def wrong(res):  # a number that is in no tool result still fails
        return [("submit_answer", {"status": "answered", "balls_sql": "", "answer": "Virat Kohli scored 99999 runs."})]
    p = FakeProvider([[("run_sql", {"sql": KOHLI_SQL, "purpose": "runs"})], wrong, wrong, wrong])
    a = stats_agent.answer(Q_KOHLI, p, ctx=ToolContext(warehouse=warehouse(), pages=warehouse()))
    assert a.status == "unchecked"


def test_first_innings_average_must_leave_out_no_result_matches():
    """Q056 (26 Nov): Claude averaged first innings with the no-result match in (168.6 over 67, not 168.3 over 66)."""
    bad = ("SELECT v.name, AVG(s.runs) FROM core_innings_summary s JOIN matches m ON m.match_id = s.match_id "
           "JOIN core_venue v ON v.venue_id = m.venue_id WHERE s.innings_no = 1 AND NOT s.is_super_over GROUP BY v.name")
    assert any("no-result" in p for p in ac.rule_problems(bad))
    good = bad.replace("NOT s.is_super_over", "NOT s.is_super_over AND m.result IS DISTINCT FROM 'no result'")
    assert not any("no-result" in p for p in ac.rule_problems(good))
    via_context = "SELECT v.name, AVG(c.inn1_runs) FROM core_match_context c JOIN core_venue v ON v.venue_id = c.venue_id"
    assert any("no-result" in p for p in ac.rule_problems(via_context))
    assert not any("no-result" in p for p in ac.rule_problems(via_context + " WHERE c.result IS DISTINCT FROM 'no result'"))


@needs_warehouse
def test_missing_main_query_id_picks_the_query_that_holds_the_numbers():
    """Q036 (26 Nov): the answer query came first, then a look-only query; the last query was the wrong pick."""
    look = "SELECT b.over_no, b.ball_seq FROM core_ball b WHERE b.batter_id = 4196 AND NOT b.is_super_over LIMIT 3"

    def submit(res):
        return [("submit_answer", {"status": "answered", "balls_sql": KOHLI_BALLS, "sample_balls": 640,
                                   "answer": "Virat Kohli scored 973 runs off 640 balls in 16 matches in IPL 2016."})]
    p = FakeProvider([[("run_sql", {"sql": KOHLI_SQL, "purpose": "runs"}),
                       ("run_sql", {"sql": look, "purpose": "look"})], submit])
    a = stats_agent.answer(Q_KOHLI, p, ctx=ToolContext(warehouse=warehouse(), pages=warehouse()))
    assert a.status == "answered" and a.turns == 2, a.problems
    assert "973" in a.text and a.sql and "SUM" in a.sql.upper()


LIMIT_SQL = ("SELECT p.scorecard_name FROM core_ball b JOIN core_player p ON p.player_id = b.batter_id WHERE NOT b.is_super_over "
             "AND b.competition_id > 77 GROUP BY p.scorecard_name HAVING SUM(b.is_ball_faced) >= 150 AND 100.0 * SUM(r) / SUM(b) < 110")


def test_sql_limits_leave_out_ids():
    assert ac.sql_limits(LIMIT_SQL) == {150.0, 110.0}
    assert ac.sql_limits("") == set()


def test_a_limit_of_the_main_sql_can_be_stated_only_as_a_limit():
    """Q140 (26 Nov): the answer could not say "at least 150 balls" because 150 was only in the SQL."""
    def problems(text, main_id=1):
        ctx = ctx_with({"run_sql": {"rows": [["MS Dhoni", 109.4]]}},
                       {1: {"sql": LIMIT_SQL, "tables": []}, 2: {"sql": "SELECT 1", "tables": []}})
        out = ac.check({"status": "answered", "answer": text, "main_query_id": main_id}, ctx, "Who struggles?")
        return [p for p in out if "not in any tool result" in p]

    for good in ("Dhoni struck at 109.4 with at least 150 balls.", "Dhoni struck at 109.4, a minimum of 150 balls faced.",
                 "Dhoni struck at 109.4 (150 or more balls).", "Dhoni struck at 109.4 (150+ balls), under 110."):
        assert problems(good) == [], good
    assert problems("Dhoni made 150 runs at 109.4 in all.")  # the number is not written as a limit
    assert problems("Dhoni struck at 109.4 with at least 151 balls.")  # not the limit in the SQL
    assert problems("Dhoni struck at 109.4 with at least 150.5 balls.")
    assert problems("Dhoni struck at 109.4 with at least 77 balls.")  # 77 is an id in the SQL
    assert problems("Dhoni struck at 109.4 with at least 150 balls.", main_id=2)  # another query's limit


def test_junk_answers_are_not_accepted():
    """Q036 (26 Nov): the last submission was "x"."""
    def problems(answer, outputs):
        return " | ".join(ac.check({"status": "answered", "answer": answer}, ctx_with(outputs), "q"))

    good, rows = "Dhoni has the best average of all.", {"run_sql": {"rows": [[1]]}}
    for junk in ("x", "", "   ", "N/A", "1 2 3 4"):
        assert "not a sentence" in problems(junk, rows), junk
    assert "not a sentence" not in problems(good, rows)
    assert "no tool call worked" in problems(good, {})
    assert "no tool call worked" not in problems(good, rows)


def load_run_gate():
    import importlib.util

    spec = importlib.util.spec_from_file_location("run_gate", ROOT / "eval" / "run_gate.py")
    rg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rg)
    return rg


def test_gate_runner_grades_the_method_when_the_question_sets_no_minimum():
    rg = load_run_gate()
    row = next(r for r in csv.DictReader(open(ROOT / "eval" / "gate_30.csv", encoding="utf-8")) if r["qid"] == "Q140")
    A, note = stats_agent.AgentAnswer, "Bowler style known for 95.6%"
    good = "Of the batters with at least 150 balls, 38 have a strike rate below 110."

    def why(text, sql=LIMIT_SQL, note=note, status="answered", row=row):
        r = rg.score(row, A(status, text, coverage_note=note, sql=sql))
        return r["pass"], r["why"]
    assert why(good)[0] and "check by hand" in why(good)[1]
    assert why("38 batters have a strike rate below 110.") == (False, "no minimum stated")
    assert why(good, sql=LIMIT_SQL.replace("150", "20")) == (False, "stated minimum is not in the SQL")
    assert why(good, sql=LIMIT_SQL.replace("110", "120")) == (False, "a limit in the question is not in the SQL")
    assert why(good, note=None)[0]  # Q140 needs no coverage note: 95.6% is above the 90% rule (2 Dec)
    needs_note = {**row, "expected_behavior": "answer_with_coverage_note"}
    assert why(good, note=None, row=needs_note) == (False, "no coverage note")
    assert why(good, status="refused") == (False, "status refused")


@pytest.mark.parametrize("kinds, asked, stopped", [
    (["server"] * 5, 2, True), (["server", "error", "server", "error", "server"], 5, False)])
def test_gate_runner_stops_after_two_busy_errors_in_a_row(monkeypatch, tmp_path, capsys, kinds, asked, stopped):
    from app import llm
    from app.llm.base import ModelError

    rg = load_run_gate()
    left = list(kinds)

    def fail(*a, **kw):
        raise ModelError("busy", kind=left.pop(0))
    monkeypatch.setattr(rg, "OUT", tmp_path)
    monkeypatch.setattr(llm, "LazyProvider", lambda: None)
    monkeypatch.setattr(rg, "ToolContext", lambda: None)
    monkeypatch.setattr(rg.router_mod, "route", lambda q, p: router.Route("stats", 1.0, "rules"))
    monkeypatch.setattr(rg.stats_agent, "answer", fail)
    monkeypatch.setattr("sys.argv", ["run_gate.py", "--agent-only", "--qids", "Q146,Q198,Q065,Q068,Q084"])
    assert rg.main() == 0
    assert len(kinds) - len(left) == asked
    assert ("busy 2 times in a row" in capsys.readouterr().out) is stopped


CUT_SQL = ("SELECT p.scorecard_name, t.balls, t.sr, t.n_below FROM t JOIN core_player AS p ON p.player_id = t.batter_id "
           "ORDER BY sr ASC LIMIT 4")
CUT_ROWS = [["LD Chandimal", 171, 87.7, 38], ["JP Faulkner", 179, 89.9, 38], ["LRPL Taylor", 491, 94.5, 38],
            ["GC Wilson", 160, 95.0, 38]]


def cut_claims(text, sql=CUT_SQL, rows=CUT_ROWS, more=None):
    queries = {1: {"sql": sql, "columns": ["scorecard_name", "balls", "sr", "n_below"], "rows": rows, "tables": []}}
    return ac.cut_list_claims(text, ctx_with({}, {**queries, **(more or {})}))


def test_a_cut_list_does_not_prove_the_biggest_of_another_column():
    """Q140 (3 Dec): "Taylor has the biggest sample at 491 balls" came from the 10 lowest strike rates of 38.
    The biggest sample of the 38 is MS Dhoni with 747 balls."""
    bad = "38 batters strike below 110. LRPL Taylor (94.5) has the biggest sample at 491 balls."
    assert cut_claims(bad) == ["biggest ... 491"]
    assert cut_claims("GC Wilson has the fewest balls, 160.") == ["fewest ... 160"]
    assert cut_claims(bad, sql=CUT_SQL.replace("ORDER BY sr ASC", "ORDER BY 3")) == ["biggest ... 491"]
    assert cut_claims(bad, sql=CUT_SQL.replace("ORDER BY sr", "ORDER BY t.sr")) == ["biggest ... 491"]
    ctx = ctx_with({"run_sql": {"rows": CUT_ROWS}}, {1: {"sql": CUT_SQL, "columns": ["scorecard_name", "balls", "sr",
                   "n_below"], "rows": CUT_ROWS, "tables": []}})
    out = ac.check({"status": "answered", "answer": bad, "main_query_id": 1}, ctx, "SR below 110?")
    assert any("is not proven" in p for p in out)


def test_claims_the_rows_can_support_are_accepted():
    bad = "LRPL Taylor (94.5) has the biggest sample at 491 balls."
    for good in ("The lowest are LD Chandimal (SR 87.7, 171 balls) and LRPL Taylor (94.5, 491 balls).",
                 "The lowest is LD Chandimal at 87.7, with at least 160 balls.",
                 "The lowest of the 38 is LD Chandimal at 87.7. LRPL Taylor faced 491 balls.",
                 "LD Chandimal has the lowest strike rate, from 171 balls.", "The most are 38 batters."):
        assert cut_claims(good) == [], good
    assert cut_claims(bad, sql=CUT_SQL.replace("LIMIT 4", "LIMIT 10")) == []  # the list is whole
    assert cut_claims(bad, sql=CUT_SQL.replace("ORDER BY sr ASC", "ORDER BY balls DESC")) == []
    assert cut_claims(bad, sql="not sql at all (") == []
    other = {"sql": "SELECT MAX(balls) AS m FROM t", "columns": ["m"], "rows": [[491]], "tables": []}
    assert cut_claims(bad, more={2: other}) == []  # another query shows the claim


def test_superlative_claims_leave_out_limits_and_stop_at_the_next_word():
    assert ac.superlative_claims("At least 150 balls, at most 20 wickets.") == []
    got = ac.superlative_claims("The most runs with at least 100 balls is 1,649, the lowest is 12. Then 7.")
    assert [(w, [n[2] for n in ns]) for w, ns in got] == [("most", ["1,649"]), ("lowest", ["12"])]


def test_the_cost_before_a_model_error_is_kept():
    from app.llm.base import ModelError, ModelReply, Usage
    from app.llm.loop import run_tool_loop

    class Chat:
        n = 0

        def step(self):
            self.n += 1
            if self.n == 2:
                raise ModelError("down", kind="server")
            return ModelReply("pause", model="m", usage=Usage(10, 5), cost_usd=0.02)

    with pytest.raises(ModelError) as e:
        run_tool_loop(Chat(), [], None)
    assert e.value.spent.cost_usd == 0.02 and e.value.spent.models == ["m"]


@pytest.mark.parametrize("table", ["feat_ball_tags", "mart_ball_tags_wide"])
def test_both_commentary_tables_need_a_coverage_check(table):
    layers = {layer for rx, layer in ac.LAYER_TRIGGERS if rx.search(f"SELECT COUNT(*) FROM {table}")}
    assert layers == {"commentary"}
