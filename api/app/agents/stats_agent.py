"""Stats agent (Ask Mode 1; PRD v2 4.1, ARCHITECTURE.md 6.4).

The model uses the six stats tools, then calls submit_answer. submit_answer runs the answer check in code
(app/agents/answer_check.py). A failed check goes back to the model as a tool error; after MAX_SUBMITS
failures the answer is kept but marked unchecked, and the API does not show its numbers.

Prompt layout for caching: system blocks = rules, schema card, examples (stable, cached together);
the user message holds the question and today's date (volatile, last).
The examples are written for this prompt. None is a gate question (eval/gate_30.csv).
"""
from __future__ import annotations

import datetime
import time
from dataclasses import dataclass, field
from functools import lru_cache

from app.agents import answer_check
from app.ask import guard
from app.llm.base import Provider, Usage
from app.llm.loop import run_tool_loop
from app.tools.base import Tool, ToolContext, run_tool
from app.tools.stats_tools import COLUMN_NOTES, STATS_TOOLS

MAX_DATA_TOOL_CALLS = 8
MAX_SUBMITS = 3

CARD_TABLES = [
    "core_ball", "core_innings_summary", "core_match_context", "matches", "core_player", "core_player_match",
    "teams", "core_venue", "competitions", "core_season", "ball_locations", "mart_coverage",
    "mart_player_career", "mart_batter_phase", "mart_bowler_phase", "mart_batter_vs_bowler",
    "mart_player_dismissals", "mart_venue_summary", "mart_team_season",
]

RULES = """You are the stats agent of Crease, a men's T20 cricket stats app. You answer one question with numbers from SQL.

How to work (every turn is one model request: use as few turns as you can)
1. The user message lists the names that code already resolved (ids, competition, season_key). Use those ids.
   Call resolve_entities only for a name that is not in that list. Use ids in SQL, never names.
   If a name is ambiguous and the question does not make it clear, submit status 'clarify' with one short question.
2. Call lookup_glossary only for a cricket term you are not sure of, and use the formula exactly.
3. Call check_coverage when the SQL uses line or length, shot type, wagon wheel, bowling style or kind (pace, spin,
   wrist spin, left-arm ...), batting hand, commentary tags or weather. Use the competition and season of the question.
4. Write one SELECT (or WITH ... SELECT) and call run_sql. Plain ANSI SQL that runs on Postgres and DuckDB:
   CASE WHEN, CAST, COALESCE, NULLIF, window functions. No '::', no FILTER, no ILIKE, no DuckDB-only functions.
   Integer division truncates: write 100.0 * a / NULLIF(b, 0).
   Put the answer and its sample in the same query: a balls column (balls faced or legal balls) and a matches column.
   Do not run SQL only to look at values or to test a column: the schema card and the column notes list them.
5. Make tool calls that do not need each other's results in the same turn: for example check_coverage together
   with run_sql, or two run_sql queries.
6. Call submit_answer as soon as the rows answer the question. When the answer states a ball sample, put in
   balls_sql a query that returns delivery_id for exactly those balls (the same filters as the answer SQL), and
   sample_balls = the balls value from your answer rows. Code counts balls_sql and checks that it equals
   sample_balls; do not call get_balls for this. Batting samples count balls faced (is_ball_faced);
   bowling samples count legal balls (is_legal).
   If submit_answer returns an error, fix the problem it names and call submit_answer again.
At most 8 data tool calls. submit_answer does not count.

Counting rules (fixed; never change them)
- Leave out super overs: core_ball and core_innings_summary have is_super_over; for deliveries join innings.
- Balls faced by a batter: is_ball_faced (wides do not count, no-balls count). Strike rate = 100.0 * runs_batter / balls faced.
- Runs conceded by a bowler: bowler_runs (= runs_batter + wides + noballs; byes and leg byes are not the bowler's).
  Economy = 6.0 * bowler_runs / legal balls (is_legal).
- Bowler wickets: bowler_wickets (run outs, retired and obstructing are not the bowler's). Never use is_wicket for a bowler.
- Dismissals of a batter: player_out_id, and leave out wicket_kind = 'retired hurt' (it is not out). Retired out is out.
- Phases: powerplay = phase 1 (overs 1-6), middle = phase 2 (overs 7-15), death = phase 3 (overs 16-20).
- Ball order inside an innings: ORDER BY over_no, ball_seq (ball_seq restarts in each over).
- Fifty and hundred: runs in one innings >= 50 or >= 100. Fastest fifty: balls faced when the running total first reaches 50.
- Hat-trick: three bowler wickets on consecutive deliveries by one bowler in one innings.
- Wins: winner_id; when a tie went to a super over, super_over_winner_id. 'no result' is not a win or a loss.
- First-innings average (venues): innings_no = 1, and leave out no-result matches
  (matches.result IS DISTINCT FROM 'no result').
- League stage (points table) = matches.stage IS NULL; playoffs = stage IS NOT NULL. The season winner is the
  winner of the match whose stage is 'Final' (runner-up = the other finalist).
- Teams that were renamed share teams.canonical_team_id: count a franchise across names with it.
- Seasons: filter on season_key (text), for example '2024' or '2023-24'. A year in the question means the season
  whose first match is in that year: look it up in core_season (competition_id, season_key, first_match_date,
  last_match_date). If no season starts in that year, use the one that ends in it. Name the season in the
  answer the way a reader writes it (for example "BBL 2023-24"); never write "season_key" in the answer.
- T20I is competition 1 (all ICC members, associates included). IT20 (7) is a different competition.

What to write (submit_answer)
- status 'answered': answer = 1 to 3 short sentences in plain English. Name the scope (competition, season, filters).
  Use only numbers that a tool returned; round as the tool did or to fewer decimals. Never compute a number yourself:
  if you need a sum, a difference or a rate, get it from SQL.
  main_query_id = the run_sql query_id whose rows hold the answer. balls_sql and sample_balls as in step 6;
  sample_matches = the matches value from your answer rows.
- A low sample (under 30 balls) must be said in the answer.
- coverage_note: copy the coverage_note from check_coverage when it is not null.
- status 'refused' with a reason when the data cannot answer: coverage below 20% for the scope, no column for it
  (for example ball speed, slower balls, field placings), a competition or format that is not in the data
  (women's cricket, ODIs, Tests, state leagues ball by ball), or a question that is not about cricket stats.
- status 'no_rows' when the SQL found nothing; say why (scope, ids, coverage).
- A list with LIMIT proves only the column it is sorted by. Do not say "the biggest", "the most" or "the lowest" of
  another column from that list: rows you did not see can change it. Leave it out, or get it from SQL on the whole group.
- Do not add numbers from memory. Do not guess. A refusal with a clear reason is better than a wrong number.

Data limits to know
- Line, length, shot type and wagon wheel come from ball_locations; they cover some seasons only, and fewer balls in 2025
  and 2026. Use check_coverage for the scope of the question.
- No Afghanistan matches (the source does not publish them).
- Bowling style is unknown for some players, most of all in 2026.
- Player caps are in core_player (t20i_capped, odi_capped, test_capped and first dates).
"""

EXAMPLES = """Worked examples (patterns only; ids come from resolve_entities)

Q: Jasprit Bumrah's economy in the death overs in IPL 2024
(resolved in code: player 1001 (example id), competition 2, season_key '2024')
turn 1, run_sql: SELECT SUM(CASE WHEN b.is_legal THEN 1 ELSE 0 END) AS balls, SUM(b.bowler_runs) AS runs,
  ROUND(6.0 * SUM(b.bowler_runs) / NULLIF(SUM(CASE WHEN b.is_legal THEN 1 ELSE 0 END), 0), 2) AS economy,
  COUNT(DISTINCT b.match_id) AS matches
  FROM core_ball b WHERE b.bowler_id = 1001 AND b.competition_id = 2 AND b.season_key = '2024'
  AND b.phase = 3 AND NOT b.is_super_over
turn 2, submit_answer(status 'answered', answer 'In IPL 2024 (season_key 2024) Bumrah's death-over economy was ...
  from ... legal balls in ... matches.', main_query_id, sample_balls = balls, sample_matches = matches,
  balls_sql 'SELECT b.delivery_id FROM core_ball b WHERE b.bowler_id = 1001 AND b.competition_id = 2
  AND b.season_key = ''2024'' AND b.phase = 3 AND NOT b.is_super_over AND b.is_legal')

Q: Highest individual score in SA20
turn 1, run_sql: SELECT b.innings_id, p.player_id, p.scorecard_name, b.match_date, SUM(b.runs_batter) AS runs,
  SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) AS balls
  FROM core_ball b JOIN core_player p ON p.player_id = b.batter_id
  WHERE b.competition_id = 9 AND NOT b.is_super_over
  GROUP BY b.innings_id, b.match_date, p.player_id, p.scorecard_name ORDER BY runs DESC, balls ASC LIMIT 5
turn 2, submit_answer with balls_sql for the top innings: SELECT b.delivery_id FROM core_ball b
  WHERE b.innings_id = <innings_id> AND b.batter_id = <player_id> AND b.is_ball_faced AND NOT b.is_super_over

Q: Strike rate of left-handers against off-spin in BBL 2024-25
turn 1, all three in one turn: check_coverage(layer 'styles', competition 'BBL', season_key '2024-25'),
  check_coverage(layer 'batting_hand', ...) and
  run_sql: SELECT SUM(b.runs_batter) AS runs, SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) AS balls,
  ROUND(100.0 * SUM(b.runs_batter) / NULLIF(SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END), 0), 1) AS strike_rate,
  COUNT(DISTINCT b.match_id) AS matches
  FROM core_ball b WHERE b.competition_id = 4 AND b.season_key = '2024-25' AND NOT b.is_super_over
  AND b.batter_hand = 'L' AND b.bowl_kind = 'off-spin'
turn 2, submit_answer: put the coverage notes in coverage_note when they are not null.

Q: How many matches did Royal Challengers win chasing at the Chinnaswamy in the IPL?
run_sql: SELECT COUNT(*) AS chases, SUM(CASE WHEN c.chase_won THEN 1 ELSE 0 END) AS chase_wins
  FROM core_match_context c WHERE c.competition_id = 2 AND c.venue_id = <venue_id> AND c.chase_team_id = <team_id>
  (match-level answer: no get_balls; give sample_matches)

Q: What is the average release speed of Mohammed Shami?
submit_answer(status 'refused', reason 'Crease has no ball-speed data.')
"""


@lru_cache
def schema_card() -> str:
    """Compact card of the tables Ask uses most: grain, key, description, columns. Stable text (cached prefix)."""
    from app.data.allowlist import ask_tables
    from app.data.warehouse import page_warehouse

    wh, allowed = page_warehouse(), ask_tables()
    lines = ["Tables (all allowed tables can be read; get_schema gives the others)"]
    for t in CARD_TABLES:
        if t not in allowed:
            continue
        meta = wh.query("SELECT grain, primary_key, description FROM etl_table_catalog WHERE table_name = :t",
                        {"t": t}).dicts()
        cols = [r[0] for r in wh.query("SELECT column_name FROM information_schema.columns WHERE table_name = :t "
                                       "ORDER BY ordinal_position", {"t": t}).rows]
        m = meta[0] if meta else {}
        lines.append(f"\n{t} | grain: {m.get('grain') or '?'} | key: {m.get('primary_key') or '?'}")
        if m.get("description"):
            lines.append(f"  {str(m['description'])[:300]}")
        lines.append("  columns: " + ", ".join(cols))
    lines.append("\nColumn meanings")
    lines += [f"- {k}: {v}" for k, v in COLUMN_NOTES.items()]
    return "\n".join(lines)


def system_blocks() -> list[str]:
    return [RULES, schema_card(), EXAMPLES]


@lru_cache
def data_end_date() -> str:
    from app.data.warehouse import page_warehouse
    return str(page_warehouse().query("SELECT MAX(last_match_date) FROM core_season").scalar())


SUBMIT_SCHEMA = {
    # balls_sql is required: as an optional field Claude left it out three times in a row (Q007, 26 Nov).
    "type": "object", "additionalProperties": False, "required": ["status", "answer", "balls_sql"],
    "properties": {
        "status": {"type": "string", "enum": ["answered", "no_rows", "refused", "clarify"]},
        "answer": {"type": "string", "description": "1-3 short sentences; only numbers from tool results"},
        "main_query_id": {"type": "integer", "description": "run_sql query_id whose rows hold the answer"},
        "balls_sql": {"type": "string", "description": "SELECT that returns delivery_id for exactly the balls in "
                                                       "the stated sample; code counts it. Empty string only "
                                                       "when the answer states no ball sample"},
        "balls_query_id": {"type": "integer", "description": "only if you called get_balls yourself"},
        "sample_balls": {"type": "integer", "description": "the balls value from the answer rows"},
        "sample_matches": {"type": "integer"},
        "coverage_note": {"type": "string", "description": "coverage_note from check_coverage, if any"},
        "reason": {"type": "string", "description": "why: for refused, no_rows or clarify"},
    },
}


def _count_balls_in_code(ctx: ToolContext, answer: dict) -> str | None:
    """balls_sql in the submission: run get_balls here (no model turn) and put its query_id in the answer.
    Returns an error text when the balls_sql fails the guard or does not run."""
    balls_sql = (answer.pop("balls_sql", None) or "").strip()
    if not balls_sql or answer.get("balls_query_id") is not None:
        return None
    get_balls = next(t for t in STATS_TOOLS if t.name == "get_balls")
    out, is_error = run_tool(ctx, get_balls, {"balls_sql": balls_sql, "limit": 50})
    if is_error:
        return f"balls_sql: {out.get('error')}"
    answer["balls_query_id"] = out["query_id"]
    return None


def _default_main_query(ctx: ToolContext, answer: dict) -> None:
    """No main_query_id in an answer: use the run_sql result whose rows hold the most numbers of the answer
    (on a tie, the later one). Claude often leaves this optional field out and sends the same input again after
    the error (gate run, 26 Nov). The last query alone is not enough: in Q036 it was a look-only query on one
    innings. The number and counting-rule checks still run on the chosen query."""
    if answer.get("status") != "answered" or answer.get("main_query_id") is not None:
        return
    run_sql_ids = [qid for qid, q in ctx.queries.items() if not q.get("balls_sql")]
    if not run_sql_ids:
        return
    stated = answer_check.numbers_in_text(answer.get("answer") or "", with_pct=True)

    def held(qid: int) -> int:
        nums: set[float] = set()
        answer_check._walk(ctx.queries[qid].get("rows"), nums, [])
        return sum(answer_check.number_supported(v, d, nums, pct) for v, d, _, pct in stated)

    answer["main_query_id"] = max(run_sql_ids, key=lambda qid: (held(qid), qid))


def submit_tool(question: str) -> Tool:
    def submit_answer(ctx: ToolContext, **answer) -> dict:
        if ctx.answer is not None:  # a later call in the same turn must not replace the accepted answer
            return {"error": "an answer is already submitted; stop"}
        ctx.submits += 1
        _default_main_query(ctx, answer)
        balls_error = _count_balls_in_code(ctx, answer)
        problems = ([balls_error] if balls_error else []) + answer_check.check(answer, ctx, question)
        if problems and ctx.submits < MAX_SUBMITS:
            return {"error": "answer check failed: " + " | ".join(problems)}
        ctx.answer = {**answer, "problems": problems, "checked": not problems}
        return {"accepted": not problems}

    return Tool("submit_answer",
                "Submit the final answer. Code checks it: every number must be in a tool result, code counts "
                "balls_sql and the count must equal sample_balls, and coverage notes or refusals must follow "
                "check_coverage. Call it once at the end; if it returns an error, fix the problem and call it again.",
                SUBMIT_SCHEMA, submit_answer)


@dataclass
class AgentAnswer:
    status: str  # answered, no_rows, refused, clarify, unchecked, failed
    text: str = ""
    coverage_note: str | None = None
    reason: str | None = None
    sql: str | None = None
    columns: list[str] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)
    balls_sql: str | None = None
    sample_balls: int | None = None
    sample_matches: int | None = None
    balls: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    loop_status: str = ""
    models: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    turns: int = 0
    tool_calls: list[dict] = field(default_factory=list)
    ms: int = 0


def _call_log(ctx: ToolContext) -> list[dict]:
    out = []
    for c in ctx.calls:
        item = {"tool": c.name, "ms": c.ms, "error": c.is_error}
        if c.name in ("run_sql", "get_balls"):
            item["sql"] = (c.input.get("sql") or c.input.get("balls_sql") or "")[:2000]
            item["query_id"] = c.output.get("query_id")
        else:  # submit_answer too: what the model sent (its own text and ids; no data rows)
            item["input"] = c.input
        if c.is_error:
            item["message"] = str(c.output.get("error"))[:300]
        out.append(item)
    return out


def resolved_in_code(question: str) -> str:
    """Names, competition and seasons that the template parser found as exact aliases (no model turn).
    Empty when it found none, or when the parse fails (the model then calls resolve_entities)."""
    try:
        from app.ask.templates_v2 import parse

        p = parse(question)
    except Exception:  # noqa: BLE001 - no warehouse or an odd question: the model resolves names itself
        return ""
    lines = []
    for e in p.players:
        lines.append(f"- player '{e.name}': player_id {e.id}")
    for e in p.teams:
        ids = ", ".join(str(i) for i in (e.team_ids or (e.id,)))
        lines.append(f"- team '{e.name}': team_id {e.id} (all names of this franchise: team_id IN ({ids}))")
    for e in p.venues:
        lines.append(f"- venue '{e.name}': venue_id {e.id}")
    if p.comp_id is not None:
        lines.append(f"- competition {p.comp}: competition_id {p.comp_id}")
    if p.season_keys:
        lines.append(f"- season_key: {', '.join(repr(s) for s in p.season_keys)}")
    if not lines:
        return ""
    note = " Some words may still be names that are not listed: resolve those." if p.unclear_name else ""
    return "Resolved in code (exact matches; do not call resolve_entities for these):\n" + "\n".join(lines) + note


def answer(question: str, provider: Provider, *, ctx: ToolContext | None = None,
           today: datetime.date | None = None) -> AgentAnswer:
    started = time.monotonic()
    ctx = ctx or ToolContext()
    tools = STATS_TOOLS + [submit_tool(question)]
    resolved = resolved_in_code(question)
    data_to = (f"The data has only matches before {ctx.as_of}: every table you query is cut at that date"
               if ctx.as_of else f"The data runs to {data_end_date()}")  # W-46
    user = (f"Question: {question.strip()}\n\nToday is {(today or datetime.date.today()).isoformat()}. "
            f"{data_to}." + (f"\n\n{resolved}" if resolved else ""))
    chat = provider.chat("stats", system=system_blocks(), tools=[t.spec() for t in tools], user=user)
    loop = run_tool_loop(chat, tools, ctx, max_tool_calls=MAX_DATA_TOOL_CALLS, free=frozenset({"submit_answer"}),
                         done=lambda: ctx.answer is not None)
    out = AgentAnswer(status="failed", loop_status=loop.status, models=loop.models, usage=loop.usage,
                      cost_usd=loop.cost_usd, turns=loop.turns, tool_calls=_call_log(ctx))
    a = ctx.answer
    if a is None:
        out.problems = [f"no submit_answer (loop ended: {loop.status})"]
        out.ms = int((time.monotonic() - started) * 1000)
        return out
    out.problems = a["problems"]
    out.status = a["status"] if a["checked"] else "unchecked"
    # W-45: answer 400 characters or fewer, reason 200 or fewer (whole sentences; the numbers were checked above)
    out.text, out.reason = guard.clip(a.get("answer") or "", guard.ANSWER_MAX), guard.clip(a.get("reason"), guard.REASON_MAX)
    out.coverage_note = a.get("coverage_note") or None
    main = ctx.queries.get(a.get("main_query_id")) if a.get("main_query_id") is not None else None
    if main and not main.get("balls_sql"):
        out.sql, out.columns, out.rows = main["sql"], main["columns"], main["rows"]
    bq = ctx.queries.get(a.get("balls_query_id")) if a.get("balls_query_id") is not None else None
    if bq and bq.get("balls_sql"):
        out.balls_sql, out.sample_balls, out.sample_matches = bq["sql"], bq["ball_count"], bq["matches"]
        for c in ctx.calls:
            if c.name == "get_balls" and c.output.get("query_id") == a["balls_query_id"]:
                out.balls = c.output.get("balls") or []
    elif a.get("sample_matches") is not None:
        out.sample_matches = a["sample_matches"]
    out.ms = int((time.monotonic() - started) * 1000)
    return out
