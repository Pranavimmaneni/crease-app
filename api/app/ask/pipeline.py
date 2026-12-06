"""The Ask pipeline (docs/PRD.md, "Ask pipeline").

1. Reuse ($0): a saved answer (ask_cache) or a template. Anyone, no quota.
2. Quota: only a signed-in user with quota left reaches the model. One transaction with a per-user advisory
   lock counts today's model rows and inserts this one, so the 11th question is blocked even when two
   requests arrive at once. A model row counts even if it fails; the retry does not count again.
   Game plans are the exception: a plan that fails on our side is marked NOT_COUNTED and is free.
3-7. Ask v1 (PRD v2 4.1), when `model` is a provider (app.llm): router -> stats agent with tools ->
   answer check in code -> log (app/ask/agent_step.py). Agent answers are not saved in ask_cache yet.
3-7. Phase 1, when `model` has generate() (the Phase 1 tests): prompt, model call,
   sqlcheck, run as crease_ask (read-only, 5 s; one retry), answer from result-column placeholders,
   save a good answer in ask_cache.
Every request is logged in query_log.

App writes go through `conn` (crease_api). Pass a connection inside a transaction to test without
leaving rows behind: the pipeline's own transactions then become savepoints.
"""
import hashlib
import time
from dataclasses import asdict, dataclass, field

from psycopg import Connection
from psycopg.types.json import Jsonb

from app.ask import answer, examples, prompt, runner, sqlcheck, templates
from app.ask.model import Model, ModelError
from app.ask.names import Parsed, match_names, normalize
from app.config import settings

QUOTA_LOCK = 4242  # advisory-lock namespace for the per-user quota
BREAKDOWN_MAX_BALLS = 600  # the per-ball strip; above this only the counts are sent


@dataclass
class AskResult:
    question: str
    route: str  # 'saved', 'template', 'model', or 'none' when nothing could answer
    status: str  # 'ok', 'no_rows', 'failed', 'time_limit', 'refused', 'sign_in', 'quota'
    query_id: int | None = None
    title: str = ""
    sentence: str = ""
    big_value: str | None = None
    big_label: str = ""
    big_column: str | None = None
    compare_column: str | None = None
    compare_value: str | None = None
    compare_label: str = ""
    columns: list[str] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)
    row_count: int = 0
    sql: str | None = None
    ms: int = 0
    message: str = ""
    breakdown: dict | None = None
    quota_left: int | None = None
    model: str | None = None
    # Ask v1 (stats agent)
    mode: str = "stats"
    chips: list[str] = field(default_factory=list)
    coverage_note: str | None = None
    sample_balls: int | None = None
    sample_matches: int | None = None
    balls_sql: str | None = None
    balls: list[dict] = field(default_factory=list)
    checked: bool = False
    citations: list[dict] = field(default_factory=list)  # Mode 2: label, url, licence (never chunk text)

    def to_dict(self) -> dict:
        return asdict(self)


def body_hash(question: str) -> str:
    return hashlib.sha256(normalize(question).encode("utf-8")).hexdigest()


def visitor_hash(visitor_id: str) -> str:
    salt = settings().get("VISITOR_SALT") or ""
    return hashlib.sha256(f"{salt}:{visitor_id}".encode("utf-8")).hexdigest()


def daily_limit() -> int:
    return int(settings().get("DAILY_NEW_QUESTIONS") or 10)


def quota_timezone() -> str:
    return settings().get("QUOTA_TIMEZONE") or "America/New_York"


# ---------------------------------------------------------------- logging

def _question_text_id(conn: Connection, question: str) -> int:
    with conn.transaction():
        return conn.execute(
            """
            INSERT INTO question_texts (body, body_hash) VALUES (%(body)s, %(hash)s)
            ON CONFLICT (body_hash) DO UPDATE SET body = question_texts.body
            RETURNING question_text_id
            """,
            {"body": question.strip()[:500], "hash": body_hash(question)},
        ).fetchone()["question_text_id"]


def _log(conn: Connection, qt_id: int, visitor: str, user_id: int | None, route: str, status: str,
         sql: str | None = None, error: str | None = None, rows: int | None = None, ms: int | None = None) -> int:
    with conn.transaction():
        return conn.execute(
            """
            INSERT INTO query_log (question_text_id, visitor_hash, user_id, route, sql_text, status, error_text,
                                   rows_returned, latency_ms)
            VALUES (%(qt)s, %(visitor)s, %(user)s, %(route)s, %(sql)s, %(status)s, %(error)s, %(rows)s, %(ms)s)
            RETURNING query_id
            """,
            {"qt": qt_id, "visitor": visitor, "user": user_id, "route": route, "sql": sql, "status": status,
             "error": error, "rows": rows, "ms": ms},
        ).fetchone()["query_id"]


def _finish(conn: Connection, query_id: int, status: str, sql: str | None, error: str | None,
            rows: int | None, ms: int) -> None:
    with conn.transaction():
        conn.execute(
            """
            UPDATE query_log SET status = %(status)s, sql_text = %(sql)s, error_text = %(error)s,
                   rows_returned = %(rows)s, latency_ms = %(ms)s
            WHERE query_id = %(id)s
            """,
            {"status": status, "sql": sql, "error": error, "rows": rows, "ms": ms, "id": query_id},
        )


# ---------------------------------------------------------------- quota

# An Ask question that could not reach the model is free in the same way.
# A game plan that fails on our side (model error, model quota, timeout, failed plan check, data error) is logged
# with error_text starting with this mark. It does not use the user's quota (fix plan of 1 Dec, Day 1 item 4).
NOT_COUNTED = "not counted: "
FREE_FAILED_PER_DAY = 3  # plan v3 W-23: a user's first 3 runs a day that fail on our side are free; later ones count
# quota kind -> the query_log.mode of its rows (Ask rows have any other mode)
KIND_MODES = {"game_plan": "game_plan", "auction_assistant": "auction"}
QUOTA_KEYS = {"ask": "quota_ask", "game_plan": "quota_game_plan", "auction_assistant": "quota_auction_assistant"}


def quota_used(conn: Connection, user_id: int | None, *, visitor: str | None = None, kind: str = "ask") -> int:
    """Today's model rows for a user (or, with user_id None, for a guest's visitor_hash).
    kind: ask, game_plan or auction_assistant (KIND_MODES).
    A row that ended on our side (status not 'ok' and error_text starting with NOT_COUNTED) is free, but only the
    first FREE_FAILED_PER_DAY such rows of the day over all kinds; the later ones count for their own kind.
    A row still in progress counts, so two plans at once cannot pass the limit."""
    if kind not in QUOTA_KEYS:
        raise ValueError(f"unknown quota kind: {kind}")
    if kind in KIND_MODES:
        mode_rule = "mode = %(mode)s"
    else:
        mode_rule = "mode NOT IN ('game_plan', 'auction')"
    who = "user_id = %(user)s" if user_id is not None else "user_id IS NULL AND visitor_hash = %(visitor)s"
    return conn.execute(
        f"""
        WITH today AS (
            SELECT query_id, mode, created_at,
                   (status <> 'ok' AND COALESCE(error_text, '') LIKE %(free)s) AS is_free
            FROM query_log
            WHERE {who} AND route = 'model'
              AND (created_at AT TIME ZONE %(tz)s)::date = (now() AT TIME ZONE %(tz)s)::date
        ), ranked AS (
            SELECT mode, is_free,
                   ROW_NUMBER() OVER (PARTITION BY is_free ORDER BY created_at, query_id) AS n_in_group
            FROM today
        )
        SELECT COUNT(*) AS n FROM ranked
        WHERE {mode_rule} AND (NOT is_free OR n_in_group > %(free_n)s)
        """,
        {"user": user_id, "visitor": visitor, "tz": quota_timezone(), "free": NOT_COUNTED + "%",
         "mode": KIND_MODES.get(kind), "free_n": FREE_FAILED_PER_DAY},
    ).fetchone()["n"]


def quota_limit(conn: Connection, role: str, kind: str = "ask") -> int | None:
    """Daily model quota for a role (PRD v2 section 3). None = no quota. Phase 1 DAILY_NEW_QUESTIONS still sets
    the user's Ask quota until an admin saves a value. Guests: 0, always."""
    from app import appsettings

    if role == "guest":
        return 0

    values = appsettings.get_all(conn)
    key = QUOTA_KEYS[kind]
    if kind == "ask" and role == "user" and settings().get("DAILY_NEW_QUESTIONS") and not _saved(conn, key):
        return daily_limit()
    return values[key].get(role, 0)


def _saved(conn: Connection, key: str) -> bool:
    from app import appsettings

    if not appsettings.migrated(conn):
        return False
    return conn.execute("SELECT 1 FROM app_settings WHERE key = %(k)s", {"k": key}).fetchone() is not None


def quota(conn: Connection, user_id: int | None, role: str, visitor: str | None = None, kind: str = "ask") -> dict:
    limit = quota_limit(conn, role, kind)
    used = quota_used(conn, user_id, visitor=visitor, kind=kind)
    return {"used": used, "limit": limit, "left": None if limit is None else max(limit - used, 0)}


def reserve(conn: Connection, user_id: int | None, qt_id: int, visitor: str, *, role: str = "user",
            kind: str = "ask") -> tuple[int | None, int | None]:
    """Take one of today's model questions. Returns (query_id or None when the quota is used up, questions left;
    None left = no quota). Guests never get one."""
    from app import appsettings

    if user_id is None or role == "guest":
        return None, 0  # guests never use the model
    limit = quota_limit(conn, role, kind)
    lock_key = user_id if user_id is not None else int(visitor[:7], 16)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%(ns)s, %(key)s)",
                     {"ns": QUOTA_LOCK + (1 if user_id is None else 0), "key": lock_key})
        used = quota_used(conn, user_id, visitor=visitor, kind=kind)
        if limit is not None and used >= limit:
            return None, 0
        # query_log.status has no 'pending'; the row says 'failed' until the answer is in.
        query_id = conn.execute(
            """
            INSERT INTO query_log (question_text_id, visitor_hash, user_id, route, status, error_text)
            VALUES (%(qt)s, %(visitor)s, %(user)s, 'model', 'failed', 'in progress')
            RETURNING query_id
            """,
            {"qt": qt_id, "visitor": visitor, "user": user_id},
        ).fetchone()["query_id"]
        if kind in KIND_MODES and appsettings.migrated(conn):
            conn.execute("UPDATE query_log SET mode = %(m)s WHERE query_id = %(q)s",
                         {"m": KIND_MODES[kind], "q": query_id})
    return query_id, None if limit is None else limit - used - 1


# ---------------------------------------------------------------- saved text answers (W-23)

def _saved_text_answer(question: str) -> dict | None:
    from app import runcache

    try:
        hit = runcache.get("ask_text", question)
    except Exception:  # noqa: BLE001 - a cache fault never stops a question
        return None
    return hit if hit and hit.get("sentence") else None


def _save_text_answer(question: str, result: AskResult) -> None:
    """Keep a checked text answer (sentence and citation labels/links; never chunk text) outside Postgres."""
    from app import runcache

    try:
        runcache.put("ask_text", question, {"sentence": result.sentence, "citations": result.citations,
                                            "coverage_note": result.coverage_note})
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- helpers

def _roles(conn: Connection, parsed: Parsed) -> dict[int, str]:
    """'batter' or 'bowler' for each matched player, by career balls faced vs bowled."""
    ids = [m.id for m in parsed.players]
    if not ids:
        return {}
    rows = conn.execute(
        """
        SELECT p.player_id,
               (SELECT COALESCE(SUM(balls_faced), 0) FROM mv_batter_phase WHERE batter_id = p.player_id) AS faced,
               (SELECT COALESCE(SUM(legal_balls), 0) FROM mv_bowler_phase WHERE bowler_id = p.player_id) AS bowled
        FROM players p WHERE p.player_id = ANY(%(ids)s)
        """,
        {"ids": ids},
    ).fetchall()
    return {r["player_id"]: "batter" if r["faced"] >= r["bowled"] else "bowler" for r in rows}


def _breakdown(t: templates.Template, parsed: Parsed) -> dict | None:
    """Every ball the batter faced under the question's filters: dot, 1 to 3, four, six, out."""
    if not t.breakdown:
        return None
    result = runner.run(templates.BREAKDOWN, templates.breakdown_params(t, parsed))
    if result.status not in ("ok", "no_rows"):
        return None
    codes = []
    for innings_id, runs, four, six, out in result.rows:
        codes.append("W" if out else "6" if six else "4" if four else "1" if runs > 0 else "0")
    counts = {"dot": codes.count("0"), "ones_to_threes": codes.count("1"), "four": codes.count("4"),
              "six": codes.count("6"), "out": codes.count("W")}
    return {
        "balls": len(codes),
        "innings": len({row[0] for row in result.rows}),
        "counts": counts,
        "sequence": "".join(codes) if len(codes) <= BREAKDOWN_MAX_BALLS else None,
    }


def _answer_from(result: AskResult, run: runner.RunResult, template: str, big: str | None, big_label: str,
                 compare: str | None = None, compare_label: str = "") -> None:
    built = answer.build(template, big, big_label, run.columns, run.rows)
    result.sentence, result.big_value, result.big_label = built.sentence, built.big_value, built.big_label
    result.big_column = big
    result.columns, result.rows, result.row_count = built.columns, built.rows, built.row_count
    if compare and run.rows and compare in run.columns:
        result.compare_value = answer._text(run.rows[0][run.columns.index(compare)], compare)
        result.compare_label = compare_label
        result.compare_column = compare


@dataclass
class ModelAttempt:
    output: dict = field(default_factory=dict)
    sql: str | None = None  # the checked SQL, or the last refused SQL
    run: runner.RunResult | None = None
    error: str | None = None
    refused: bool = False  # the model said the question is not for Ask
    model_error: str | None = None
    calls: int = 0


def model_sql(conn: Connection | None, parsed: Parsed, model: Model) -> ModelAttempt:
    """Prompt the model, check its SQL and run it. One retry with the error. Used by ask() and the eval."""
    text = prompt.build(parsed, examples.pick(conn, parsed.question))
    attempt = ModelAttempt()
    for n in range(2):
        try:
            attempt.calls += 1
            attempt.output = model.generate(text if n == 0 else prompt.build_retry(text, attempt.sql or "",
                                                                                  attempt.error or ""))
        except ModelError as failure:
            attempt.model_error = str(failure)
            return attempt
        if attempt.output.get("refuse"):
            attempt.refused = True
            return attempt
        attempt.sql = str(attempt.output.get("sql") or "")
        checked = sqlcheck.check(attempt.sql)
        if not checked.ok:
            attempt.error, attempt.run = f"the SQL was refused: {checked.reason}", None
            continue
        attempt.sql = checked.sql
        attempt.run = runner.run(attempt.sql)
        if attempt.run.status in ("ok", "no_rows"):
            attempt.error = None
            break
        attempt.error = attempt.run.error
    return attempt


# ---------------------------------------------------------------- main

def ask(conn: Connection, question: str, *, user_id: int | None, visitor_id: str, model: Model | None,
        role: str | None = None, mode: str | None = None) -> AskResult:
    """role: guest, user, analyst or admin (default: user when signed in). mode: the user's own mode choice."""
    role = role or ("user" if user_id is not None else "guest")
    started = time.monotonic()
    question = question.strip()
    result = AskResult(question=question, route="none", status="refused", title=question)
    visitor = visitor_hash(visitor_id)
    qt_id = _question_text_id(conn, question)
    elapsed = lambda: int((time.monotonic() - started) * 1000)  # noqa: E731

    # 0. Guard (W-45, app/ask/guard.py): betting and off-topic questions are refused first, also before a saved
    # answer (an old saved answer to a betting question is not served). Rules only: $0, no quota.
    from app.ask import guard

    stop = guard.check(question)
    if stop is not None:
        result.status, result.mode, result.message = "refused", stop.kind, stop.message
        result.ms = elapsed()
        result.query_id = _log(conn, qt_id, visitor, user_id, "template", "refused", None, stop.reason, 0, result.ms)
        return result

    # 1a. Saved answer. One that a signed-in user flagged as wrong is not served until an admin
    # fixes or dismisses the flag. A guest's flag goes to the admin list, but it does not hide an answer for everyone.
    # An admin's own answer stays.
    cached = conn.execute(
        """
        SELECT * FROM ask_cache c WHERE c.body_hash = %(h)s
          AND (c.source = 'admin' OR NOT EXISTS (
                SELECT 1 FROM query_log q WHERE q.question_text_id = %(qt)s AND q.user_id IS NOT NULL
                          AND q.flagged_wrong AND q.review_status = 'open'))
        """,
        {"h": body_hash(question), "qt": qt_id},
    ).fetchone()
    if cached and (cached["result_shape"] or {}).get("kind") == "agent":  # Ask v1 saved answer
        from app.ask import agent_step

        served = agent_step.serve_saved(cached)
        if served is not None:
            result.route, result.status, result.checked = "saved", "ok", True
            result.sentence, result.sql = served["sentence"], served["sql"]
            result.columns, result.rows, result.row_count = served["columns"], served["rows"], len(served["rows"])
            result.coverage_note, result.balls_sql = served["coverage_note"], served["balls_sql"]
            result.sample_balls, result.sample_matches = served["sample_balls"], served["sample_matches"]
            with conn.transaction():
                conn.execute("UPDATE ask_cache SET hits = hits + 1 WHERE body_hash = %(h)s", {"h": cached["body_hash"]})
            result.ms = elapsed()
            result.query_id = _log(conn, qt_id, visitor, user_id, "saved", "ok", served["sql"], None,
                                   len(served["rows"]), result.ms)
            return result
        cached = None  # rows changed (or SQL no longer valid): answer it again
    if cached and (cached["result_shape"] or {}).get("kind") == "admin_v1":  # an admin's fix, on the warehouse
        from app.routers.admin import check_and_run_warehouse

        out = check_and_run_warehouse(cached["sql_text"])
        if not isinstance(out, str):
            checked_v1, run_v1 = out
            shape = cached["result_shape"] or {}
            result.route, result.status, result.sql, result.checked = "saved", run_v1.status, checked_v1.sql, True
            try:
                _answer_from(result, run_v1, cached["answer_template"] or "", shape.get("big_number"),
                             shape.get("unit", ""))
            except answer.AnswerError:
                result.sentence = ""
            with conn.transaction():
                conn.execute("UPDATE ask_cache SET hits = hits + 1 WHERE body_hash = %(h)s", {"h": cached["body_hash"]})
            result.ms = elapsed()
            result.query_id = _log(conn, qt_id, visitor, user_id, "saved", run_v1.status, checked_v1.sql, None,
                                   len(run_v1.rows), result.ms)
            return result
        cached = None  # the fix no longer passes the guard: answer it again
    if cached:
        checked = sqlcheck.check(cached["sql_text"])
        run = runner.run(checked.sql) if checked.ok else None
        if run and run.status in ("ok", "no_rows"):
            shape = cached["result_shape"] or {}
            result.route, result.status, result.sql = "saved", run.status, checked.sql
            try:
                _answer_from(result, run, cached["answer_template"] or "", shape.get("big_number"), shape.get("unit", ""))
            except answer.AnswerError:
                result.sentence = ""
            with conn.transaction():
                conn.execute("UPDATE ask_cache SET hits = hits + 1 WHERE body_hash = %(h)s", {"h": cached["body_hash"]})
            result.ms = elapsed()
            result.query_id = _log(conn, qt_id, visitor, user_id, "saved", run.status, checked.sql, None,
                                   len(run.rows), result.ms)
            return result

    # 1b. Template. Ask v1 (default): templates on the Phase 3 warehouse; Phase 1: the October templates.
    if not hasattr(model, "generate"):
        from app.ask import templates_v2

        t = templates_v2.answer(question)
        if t is not None:
            result.route, result.title, result.status = "template", t.title, t.status
            result.sql, result.columns, result.rows, result.row_count = t.sql, t.columns, t.rows, len(t.rows)
            result.big_value, result.big_label = t.big_value, t.big_label
            result.coverage_note, result.sample_balls, result.sample_matches = (t.coverage_note, t.sample_balls,
                                                                                t.sample_matches)
            result.balls_sql, result.checked = t.balls_sql, True
            if t.status == "ok":
                result.sentence = t.sentence
            else:
                result.message = t.sentence
            result.ms = elapsed()
            log_status = {"ok": "ok", "no_rows": "no_rows"}.get(t.status, "refused")
            result.query_id = _log(conn, qt_id, visitor, user_id, "template", log_status, t.sql, None,
                                   len(t.rows), result.ms)
            return result
        parsed = None
    else:
        parsed = match_names(conn, question)
    template = templates.match(parsed, _roles(conn, parsed)) if parsed is not None else None
    if template:
        run = runner.run(template.sql, template.params)
        result.route, result.title, result.sql = "template", template.title, runner.show_sql(template.sql, template.params)
        result.status = run.status
        if run.status in ("ok", "no_rows"):
            _answer_from(result, run, template.sentence, template.big, template.big_label,
                         template.compare, template.compare_label)
            if result.big_value in (None, "–"):
                result.status, result.sentence = "no_rows", "No balls or matches fit this question."
            result.breakdown = _breakdown(template, parsed) if result.status == "ok" else None
        else:
            result.message = run.error or ""
        result.ms = elapsed()
        result.query_id = _log(conn, qt_id, visitor, user_id, "template", result.status, result.sql, run.error,
                               len(run.rows), result.ms)
        return result

    # 1c. A checked text answer to the same question on the same data (app/runcache.py): $0, no quota, guests too.
    if not hasattr(model, "generate"):
        saved_text = _saved_text_answer(question)
        if saved_text is not None:
            result.route, result.status, result.mode, result.checked = "saved", "ok", "text", True
            result.sentence, result.citations = saved_text["sentence"], saved_text.get("citations") or []
            result.coverage_note = saved_text.get("coverage_note")
            result.ms = elapsed()
            result.query_id = _log(conn, qt_id, visitor, user_id, "saved", "ok", None, None, None, result.ms)
            return result

    # 2. Only a signed-in user reaches the model (guests never do), within the quota and the daily spend cap.
    from app import appsettings

    if model is None or user_id is None:
        result.status = "sign_in"
        result.message = f"This is a new question. Sign in to ask it ({quota_limit(conn, 'user')} new questions " \
                         "a day, free)."
        result.query_id = _log(conn, qt_id, visitor, user_id, "template", "refused", None,
                               "new question from a guest: no saved answer or template", 0, elapsed())
        return result
    from app.llm import spend

    try:  # the slot holds money for this run until it ends, so parallel questions cannot pass the cap together
        slot = spend.start_run(conn, "ask", quota_timezone(), user_id=user_id)
    except spend.CapRefused as refused:
        result.status, result.message = "cap", appsettings.CAP_MESSAGE
        result.query_id = _log(conn, qt_id, visitor, user_id, "template", "refused", None,
                               "daily spend cap" + (" (no app_agent_runs table)" if refused.reason == "no_table"
                                                    else ""), 0, elapsed())
        return result
    try:
        return _model_route(conn, result, question, model, slot, qt_id=qt_id, visitor=visitor, user_id=user_id,
                            role=role, mode=mode, parsed=parsed, elapsed=elapsed)
    finally:
        slot.release()


def _model_route(conn: Connection, result: AskResult, question: str, model, slot, *, qt_id: int, visitor: str,
                 user_id: int, role: str, mode: str | None, parsed, elapsed) -> AskResult:
    """Steps 2-7 for a signed-in user, inside a spend slot (app/llm/spend.py)."""
    rules_route = None
    if not hasattr(model, "generate"):  # Ask v1: a question for another mode costs no quota
        from app.agents import router as router_mod
        from app.ask.agent_step import MODE_MESSAGES

        rules_route = router_mod.route(question, None, mode=mode) if mode else router_mod.route_by_rules(question)
        if rules_route is not None and rules_route.mode not in ("stats", "text"):
            result.mode, result.status = rules_route.mode, "refused"
            result.message = MODE_MESSAGES.get(rules_route.mode, MODE_MESSAGES["none"])
            result.query_id = _log(conn, qt_id, visitor, user_id, "template", "refused", None,
                                   f"router rules: mode {rules_route.mode}", 0, elapsed())
            return result
    query_id, left = reserve(conn, user_id, qt_id, visitor, role=role)
    result.quota_left = left
    if query_id is None:
        result.status = "quota"
        result.message = f"You have used today's {quota_limit(conn, role)} new questions. They come back at " \
                         "midnight New York time." + (" Sign in for more." if user_id is None else "")
        result.query_id = _log(conn, qt_id, visitor, user_id, "template", "refused", None, "daily quota used", 0,
                               elapsed())
        return result
    result.query_id, result.route, result.model = query_id, "model", model.name
    if not hasattr(model, "generate"):  # Ask v1: a provider from app.llm
        from app.ask import agent_step

        agent_step.run(conn, result, question, slot.wrap(model), query_id, elapsed, _finish, route=rules_route)
        slot.logged(slot.spent_usd)  # agent_step wrote every turn's cost (no model thread outlives it)
        if result.mode == "text" and result.status == "ok" and result.checked:
            _save_text_answer(question, result)
        result.ms = elapsed()
        return result

    # 3-6. Prompt, model, check, run. One retry on a check failure or a run error.
    attempt = model_sql(conn, parsed, model)
    output, sql, run, error = attempt.output, attempt.sql, attempt.run, attempt.error
    if attempt.model_error:
        result.status, result.message = "failed", "Ask could not reach the model. Please try again."
        _finish(conn, query_id, "failed", None, attempt.model_error, None, elapsed())
        result.ms = elapsed()
        return result
    if attempt.refused:
        result.status = "refused"
        result.message = "Ask only answers men's T20 cricket stats questions." if not output.get("reason") \
            else f"Ask could not answer this: {str(output['reason'])[:200]}"
        _finish(conn, query_id, "refused", None, str(output.get("reason"))[:500], None, elapsed())
        result.ms = elapsed()
        return result

    if run is None or run.status not in ("ok", "no_rows"):
        status = run.status if run else "refused"
        result.status, result.sql = status, sql if run else None
        result.message = "Ask could not answer this one. An admin will look at it."
        _finish(conn, query_id, status, sql, error, None, elapsed())
        result.ms = elapsed()
        return result

    # 7. Answer from the result columns only.
    result.sql = sql
    try:
        _answer_from(result, run, str(output.get("answer_template") or ""), output.get("big_number") or None,
                     str(output.get("unit") or ""))
    except answer.AnswerError as failure:
        result.status, result.message = "refused", "Ask could not write a safe answer for this one."
        _finish(conn, query_id, "refused", sql, str(failure), len(run.rows), elapsed())
        result.ms = elapsed()
        return result
    result.status = run.status
    result.ms = elapsed()
    _finish(conn, query_id, run.status, sql, None, len(run.rows), result.ms)
    if run.status == "ok":
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO ask_cache (body_hash, sql_text, answer_template, result_shape, source)
                VALUES (%(h)s, %(sql)s, %(tpl)s, %(shape)s, 'model')
                ON CONFLICT (body_hash) DO UPDATE  -- replaces a flagged model answer, never an admin's
                   SET sql_text = EXCLUDED.sql_text, answer_template = EXCLUDED.answer_template,
                       result_shape = EXCLUDED.result_shape, created_at = now()
                   WHERE ask_cache.source = 'model'
                """,
                {"h": body_hash(question), "sql": sql, "tpl": output.get("answer_template"),
                 "shape": Jsonb({"big_number": output.get("big_number"), "unit": output.get("unit"),
                                      "columns": run.columns})},
            )
    return result
