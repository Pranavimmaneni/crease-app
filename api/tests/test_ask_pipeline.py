"""Ask pipeline rules (CLAUDE.md, "Ask safety rules"). A fake model stands in for Gemini.

Each test runs in one transaction that is rolled back, so no users, logs or saved answers stay behind.
"""
import psycopg
import pytest
from psycopg.rows import dict_row

from app.ask import pipeline
from app.config import settings
from tests.conftest import needs_db

pytestmark = needs_db

GOOD_SQL = ("SELECT p.full_name AS player, SUM(m.runs) AS runs FROM mv_batter_phase m "
            "JOIN players p ON p.player_id = m.batter_id WHERE m.batter_id = 669 GROUP BY p.full_name")


class FakeModel:
    name = "fake"

    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.prompts = []

    def generate(self, prompt):
        self.prompts.append(prompt)
        return self.outputs.pop(0)


def output(sql=GOOD_SQL, template="{player} has {runs} runs.", big="runs", refuse=False, reason=""):
    return {"refuse": refuse, "reason": reason, "sql": sql, "answer_template": template, "big_number": big,
            "unit": "runs"}


@pytest.fixture
def conn():
    c = psycopg.connect(settings()["DATABASE_URL_APP"], row_factory=dict_row)
    try:
        yield c
    finally:
        c.rollback()
        c.close()


@pytest.fixture
def user_id(conn):
    return conn.execute("INSERT INTO users (email, password_hash) VALUES ('pipeline-test@crease.test', '!') "
                        "RETURNING user_id").fetchone()["user_id"]


def log_row(conn, query_id):
    return conn.execute("SELECT * FROM query_log WHERE query_id = %(id)s", {"id": query_id}).fetchone()


def test_template_answers_without_the_model(conn):
    model = FakeModel()
    r = pipeline.ask(conn, "Bumrah's economy in IPL death overs 2021-24", user_id=None, visitor_id="v1", model=model)
    assert (r.route, r.status, r.big_value) == ("template", "ok", "7.26")
    assert model.prompts == []
    assert log_row(conn, r.query_id)["route"] == "template"


def test_guest_new_question_never_reaches_the_model(conn):
    model = FakeModel(output())
    r = pipeline.ask(conn, "Which keeper has the most stumpings?", user_id=None, visitor_id="v1", model=model)
    assert r.status == "sign_in"
    assert model.prompts == []
    row = log_row(conn, r.query_id)
    assert row["user_id"] is None and row["route"] != "model"


def test_model_answer_is_checked_run_logged_and_saved(conn, user_id):
    model = FakeModel(output())
    question = "How many runs has Suryakumar Yadav scored in all T20?"
    r = pipeline.ask(conn, question, user_id=user_id, visitor_id="v1", model=model)
    assert (r.route, r.status) == ("model", "ok")
    assert r.sql.endswith("LIMIT 200")
    assert r.sentence.startswith("Suryakumar Yadav has ")
    row = log_row(conn, r.query_id)
    assert (row["route"], row["status"], row["user_id"]) == ("model", "ok", user_id)
    # The same question again comes from the saved answer: no model call, no quota.
    again = pipeline.ask(conn, question, user_id=user_id, visitor_id="v1", model=FakeModel())
    assert (again.route, again.status, again.big_value) == ("saved", "ok", r.big_value)
    assert pipeline.quota_used(conn, user_id) == 1


def test_prompt_has_no_data_rows(conn, user_id):
    model = FakeModel(output())
    pipeline.ask(conn, "How many runs has Suryakumar Yadav scored overall?", user_id=user_id, visitor_id="v1",
                 model=model)
    prompt = model.prompts[0]
    assert "player_id 669" in prompt  # matched IDs go in
    runs = conn.execute("SELECT SUM(runs) AS r FROM mv_batter_phase WHERE batter_id = 669").fetchone()["r"]
    assert str(runs) not in prompt  # result values never do


def test_refused_sql_gets_one_retry_and_one_quota(conn, user_id):
    model = FakeModel(output(sql="DELETE FROM players"), output())
    r = pipeline.ask(conn, "Suryakumar Yadav total runs please", user_id=user_id, visitor_id="v1", model=model)
    assert r.status == "ok"
    assert len(model.prompts) == 2 and "the SQL was refused" in model.prompts[1]
    assert pipeline.quota_used(conn, user_id) == 1


def test_bad_sql_twice_is_refused_and_logged(conn, user_id):
    model = FakeModel(output(sql="SELECT * FROM pg_catalog.pg_tables"), output(sql="SELECT pg_sleep(10)"))
    r = pipeline.ask(conn, "Show me the catalog", user_id=user_id, visitor_id="v1", model=model)
    assert r.status == "refused" and r.sql is None
    assert log_row(conn, r.query_id)["status"] == "refused"


def test_non_cricket_question_is_refused(conn, user_id):
    model = FakeModel(output(sql="", refuse=True, reason="not about cricket"))
    r = pipeline.ask(conn, "What is the capital of France?", user_id=user_id, visitor_id="v1", model=model)
    assert r.status == "refused"
    assert log_row(conn, r.query_id)["status"] == "refused"


def test_answer_placeholders_must_be_result_columns(conn, user_id):
    model = FakeModel(output(template="{player} has {runs} runs. <script>{secret}</script>"))
    r = pipeline.ask(conn, "Suryakumar Yadav runs total", user_id=user_id, visitor_id="v1", model=model)
    assert r.status == "refused"
    assert "secret" in log_row(conn, r.query_id)["error_text"]


def test_slow_sql_hits_the_time_limit(conn, user_id):
    slow = "SELECT COUNT(*) AS n FROM deliveries a CROSS JOIN deliveries b"
    model = FakeModel(output(sql=slow, template="{n}", big="n"), output(sql=slow, template="{n}", big="n"))
    r = pipeline.ask(conn, "Count every pair of balls", user_id=user_id, visitor_id="v1", model=model)
    assert r.status == "time_limit"


def test_eleventh_new_question_is_blocked(conn, user_id):
    limit = pipeline.daily_limit()
    qt = conn.execute("INSERT INTO question_texts (body, body_hash) VALUES ('quota test', 'quota-test-hash') "
                      "RETURNING question_text_id").fetchone()["question_text_id"]
    for _ in range(limit):
        query_id, _left = pipeline.reserve(conn, user_id, qt, "v1")
        assert query_id is not None
    assert pipeline.reserve(conn, user_id, qt, "v1") == (None, 0)
    model = FakeModel(output())
    r = pipeline.ask(conn, "Another new question about Suryakumar Yadav", user_id=user_id, visitor_id="v1",
                     model=model)
    assert r.status == "quota" and model.prompts == []


def test_flagged_saved_answer_is_not_served_and_gets_replaced(conn, user_id):
    question = "How many runs has Suryakumar Yadav scored in all T20 put together?"
    first = pipeline.ask(conn, question, user_id=user_id, visitor_id="v1",
                         model=FakeModel(output(template="{player} has {runs} runs (old).")))
    conn.execute("UPDATE query_log SET flagged_wrong = true WHERE query_id = %(id)s", {"id": first.query_id})
    model = FakeModel(output(template="{player} has {runs} runs (new)."))
    again = pipeline.ask(conn, question, user_id=user_id, visitor_id="v1", model=model)
    assert again.route == "model" and len(model.prompts) == 1  # the flagged saved answer was skipped
    assert again.sentence.endswith("(new).")
    saved = conn.execute("SELECT answer_template FROM ask_cache WHERE body_hash = %(h)s",
                         {"h": pipeline.body_hash(question)}).fetchone()
    assert saved["answer_template"].endswith("(new).")
