"""Answer check in code (PRD v2 4.1 and section 6; ARCHITECTURE.md 8.2). No model.

The stats agent ends by calling submit_answer. Before the answer is accepted, code checks:
1. Every number in the answer text is in a tool result (after rounding), in the question, or a fixed constant.
   A limit that the main SQL filters on may also be stated as a limit ("at least 150 balls", "under 110").
2. balls_query_id is a get_balls result, and the stated sample equals its ball count.
   An answer from ball-level SQL (core_ball, deliveries, ball_locations) must have one.
3. Coverage: a layer the SQL used (line/length, wagon, styles, ...) was checked with check_coverage.
   Coverage below 20% for the scope -> the answer must be a refusal. Below 90% -> a coverage note is required.
4. Counting rules on the SQL behind the answer: super overs left out; bowler wickets not from is_wicket;
   retired hurt not counted as out.
5. An answer has real words and comes from at least one tool call that worked (not "x").
Each problem is a short sentence the model can act on.
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterable

from app.tools.base import ToolContext

REFUSE_BELOW = 20.0
NOTE_BELOW = 90.0
# Overs 1-6, 7-15, 16-20; the 30-ball low-sample line; the 90% coverage line; 100 for percent words.
CONSTANTS = {0, 1, 6, 7, 15, 16, 20, 30, 50, 90, 100}

BALL_TABLES = {"core_ball", "deliveries", "ball_locations", "feat_ball_tags"}

# column or table in the SQL -> check_coverage layer that must have been called
LAYER_TRIGGERS = [
    (re.compile(r"\b(pitch_line|pitch_length|shot_type|shot_control)\b", re.I), "line_length"),
    (re.compile(r"\b(wagon_zone|wagon_x|wagon_y)\b", re.I), "wagon"),
    (re.compile(r"\bfeat_ball_tags\b", re.I), "commentary"),
    (re.compile(r"\b(bowl_kind|bowler_spin_type|bowler_pace_or_spin|bowler_arm)\b", re.I), "styles"),
    (re.compile(r"\bbatter_hand\b", re.I), "batting_hand"),
    (re.compile(r"\bcore_match_weather\b", re.I), "weather"),
]

_DATE = re.compile(r"\b(19|20)\d\d-\d\d-\d\d\b")
_SEASON = re.compile(r"\b(19|20)\d\d[-/](\d\d)\b")
_OVERS = re.compile(r"\bovers?\s+\d{1,2}(\s*(-|to|–)\s*\d{1,2})?\b", re.I)
_NUM = re.compile(r"(?<![A-Za-z0-9_.])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?![A-Za-z0-9_]|\.\d)")


# a limit in SQL (HAVING COUNT(*) >= 10): the token before the sign, the sign, the number
_SQL_LIMIT = re.compile(r"([\w)]+)\s*(?:>=|<=|>|<)\s*(\d+(?:\.\d+)?)\b")
# a limit as a reader writes it: "at least 150", "minimum of 150", "under 110", "150 or more", "150+"
_LIMIT_NUM = r"\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?"
_STATED_LIMIT = re.compile(
    rf"(?:\b(?:at least|at most|minimum(?: of)?|min\.?|maximum(?: of)?|more than|less than|fewer than|over|under|above"
    rf"|below)|[<>]=?)\s*({_LIMIT_NUM})(?![\w]|\.\d)|\b({_LIMIT_NUM})(?:\s+or\s+(?:more|fewer|less)\b|\+|-plus\b)", re.I)


def sql_limits(sql: str) -> set[float]:
    """Numbers a query filters on with < or >. Ids and keys are left out: they are not facts about the answer."""
    return {float(num) for left, num in _SQL_LIMIT.findall((sql or "").lower())
            if not left.endswith(("_id", "_no", "_key"))}


def stated_limits(text: str) -> list[float]:
    return [float((m.group(1) or m.group(2)).replace(",", "")) for m in _STATED_LIMIT.finditer(text or "")]


def _without_sql_limits(text: str, sql: str) -> str:
    """The text without the limits that the SQL really has. Only a number written as a limit is let through:
    "at least 150 balls" may use the 150 of the SQL, "he scored 150" may not."""
    limits = sql_limits(sql)
    return _STATED_LIMIT.sub(
        lambda m: " " if float((m.group(1) or m.group(2)).replace(",", "")) in limits else m.group(0), text)


def numbers_in_text(text: str) -> list[tuple[float, int, str]]:
    """(value, decimals, as written) for each number a reader would see. Dates, seasons, 'overs 16-20'
    and numbers glued to letters (T20, SA20, 4s) are left out."""
    clean = _DATE.sub(" ", text or "")
    clean = _SEASON.sub(" ", clean)
    clean = _OVERS.sub(" ", clean)
    out = []
    for m in _NUM.finditer(clean):
        whole, frac = m.group(1).replace(",", ""), m.group(2) or ""
        out.append((float(whole + frac), len(frac) - 1 if frac else 0, m.group(0)))
    return out


def _walk(value, out: set[float], strings: list[str]) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)):
        if not (isinstance(value, float) and math.isnan(value)):
            out.add(float(value))
    elif isinstance(value, str):
        strings.append(value)
    elif isinstance(value, dict):
        for v in value.values():
            _walk(v, out, strings)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _walk(v, out, strings)


def known_numbers(ctx: ToolContext, question: str) -> set[float]:
    nums: set[float] = set(float(c) for c in CONSTANTS)
    strings: list[str] = [question]
    for call in ctx.calls:
        if call.name == "submit_answer" or call.is_error:
            continue
        _walk(call.output, nums, strings)
    for s in strings:
        for v, _, _ in numbers_in_text(s):
            nums.add(v)
        for m in _SEASON.finditer(s):  # 2023-24 -> 2023 and 24 are both fine to write
            nums.add(float(m.group(0)[:4]))
    return nums


def number_supported(value: float, decimals: int, known: Iterable[float]) -> bool:
    step = 10 ** -decimals
    for k in known:
        for v in (k, k * 100.0):  # a share 0.295 written as 29.5%
            if abs(v - value) <= step / 2 + 1e-9:
                return True
    return False


def unsupported_numbers(text: str, ctx: ToolContext, question: str) -> list[str]:
    known = known_numbers(ctx, question)
    return [raw for value, dec, raw in numbers_in_text(text) if not number_supported(value, dec, known)]


def rule_problems(sql: str) -> list[str]:
    """Counting-rule problems in one SQL text (glossary rules; PRD v2 4.1)."""
    low = sql.lower()
    problems = []
    uses_balls = re.search(r"\b(core_ball|deliveries)\b", low)
    if uses_balls and "is_super_over" not in low:
        problems.append("the SQL reads balls but does not leave out super overs (add NOT is_super_over; "
                        "for deliveries join innings and use innings.is_super_over)")
    if re.search(r"\bbowler_id\b", low) and re.search(r"\bis_wicket\b", low) and "bowler_wickets" not in low \
            and "bowler_credited" not in low:
        problems.append("bowler wickets must use core_ball.bowler_wickets (or wickets.bowler_credited), "
                        "not is_wicket (run outs are not the bowler's)")
    if re.search(r"\bplayer_out_id\b", low) and "retired hurt" not in low:
        problems.append("when counting dismissals, leave out wicket_kind = 'retired hurt' (it is not out)")
    first_innings = re.search(r"\binnings_no\s*=\s*1\b|\binn1_runs\b", low)  # innings rows or core_match_context
    if re.search(r"\bavg\s*\(", low) and first_innings and "no result" not in low:
        problems.append("a first-innings average leaves out no-result matches: join matches and add "
                        "m.result IS DISTINCT FROM 'no result'")
    return problems


def coverage_calls(ctx: ToolContext) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for call in ctx.calls:
        if call.name == "check_coverage" and not call.is_error:
            layer = call.output.get("layer")
            pct = call.output.get("pct")
            # keep the lowest pct seen for the layer (the narrowest scope the agent checked)
            if layer not in out or (pct is not None and (out[layer] is None or pct < out[layer])):
                out[layer] = pct
    return out


def check(submission: dict, ctx: ToolContext, question: str) -> list[str]:
    status = submission.get("status")
    text = submission.get("answer") or ""
    problems: list[str] = []

    main_query = ctx.queries.get(submission.get("main_query_id")) or {}
    stated = _without_sql_limits(text, main_query.get("sql") or "")
    bad = unsupported_numbers(stated + " " + (submission.get("coverage_note") or ""), ctx, question)
    if bad:
        problems.append("these numbers are not in any tool result: " + ", ".join(sorted(set(bad))[:10])
                        + ". Write only numbers that a tool returned (rounding is fine), or run SQL that returns them.")

    if status != "answered":
        if status in ("refused", "no_rows", "clarify") and not (submission.get("reason") or text).strip():
            problems.append("give the reason in `reason`")
        return problems

    if len(re.findall(r"[A-Za-z]{2,}", text)) < 3:
        problems.append("the answer text is empty or not a sentence: write the answer in 1 to 3 short sentences")
    if not any(not c.is_error for c in ctx.calls if c.name != "submit_answer"):
        problems.append("no tool call worked, so nothing supports the answer: run SQL that returns the numbers, "
                        "or set status 'refused' with the reason")

    main_id = submission.get("main_query_id")
    balls_id = submission.get("balls_query_id")
    main = ctx.queries.get(main_id) if main_id is not None else None
    if main_id is not None and (main is None or main.get("balls_sql")):
        problems.append(f"main_query_id {main_id} is not a run_sql result")
    used_sql = [q["sql"] for q in (main,) if q]

    ball_level = bool(main and BALL_TABLES & set(main.get("tables", [])))
    if balls_id is None:
        if submission.get("sample_balls") is not None:
            problems.append("sample_balls needs balls_sql: give a balls_sql that returns exactly those balls")
        elif ball_level:
            problems.append("the answer comes from ball-level SQL: give balls_sql (delivery_id for exactly the balls "
                            "in the stated sample) and sample_balls")
    else:
        bq = ctx.queries.get(balls_id)
        if bq is None or not bq.get("balls_sql"):
            problems.append(f"balls_query_id {balls_id} is not a get_balls result")
        else:
            used_sql.append(bq["sql"])
            stated = submission.get("sample_balls")
            if stated is None:
                problems.append("state the sample: sample_balls must equal the count of balls_sql")
            elif int(stated) != int(bq.get("ball_count") or 0):
                problems.append(f"sample_balls {stated} is not the count of balls_sql ({bq.get('ball_count')}); "
                                "fix the balls_sql so it returns exactly the balls behind the number")
    if main_id is None and ctx.queries and any(not q.get("balls_sql") for q in ctx.queries.values()):
        problems.append("give main_query_id: the run_sql query_id whose rows hold the answer")

    for sql in used_sql:
        problems += rule_problems(sql)

    covered = coverage_calls(ctx)
    needed = {layer for sql in used_sql for rx, layer in LAYER_TRIGGERS if rx.search(sql)}
    for layer in sorted(needed - set(covered)):
        problems.append(f"the SQL uses the {layer} layer: call check_coverage(layer='{layer}') for the scope")
    for layer, pct in covered.items():
        if pct is None:
            continue
        if pct < REFUSE_BELOW and layer in needed | set(covered):
            problems.append(f"{layer} coverage is {pct:g}% (< {REFUSE_BELOW:g}%) for the scope: set status "
                            "'refused' and give the coverage as the reason")
        elif pct < NOTE_BELOW and not (submission.get("coverage_note") or "").strip():
            problems.append(f"{layer} coverage is {pct:g}% (< {NOTE_BELOW:g}%): put the coverage note in coverage_note")
    return problems
