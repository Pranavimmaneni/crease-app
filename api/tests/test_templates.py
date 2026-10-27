"""Template matching: a template answers only questions it fully covers. Others go to the model.

Found by Pranav: "Who scored the most sixes per ball in the powerplay in IPL 2026?" got the "most sixes in a
season" template, which counted total sixes in all phases.
"""
import pytest

from app.ask import runner, templates
from app.ask.names import match_names
from tests.conftest import needs_db

pytestmark = needs_db


def template_for(db, question):
    return templates.match(match_names(db, question))


@pytest.mark.parametrize("question", [
    "Who scored the most sixes per ball in the powerplay in IPL 2026?",
    "Who scored the most sixes in the powerplay in IPL 2026 but per ball?",
    "Who hits the most sixes every 10 balls in the BBL?",
    "Most sixes in an innings in the IPL",
    "Who has hit the most sixes in IPL history?",
    "Highest percentage of runs in sixes, most sixes",
])
def test_most_sixes_template_skips_rates_and_other_totals(db, question):
    t = template_for(db, question)
    assert t is None or t.id != 9, question


def test_most_sixes_template_still_answers_a_season(db):
    assert template_for(db, "Most sixes in a season of the IPL").id == 9


def test_most_sixes_template_keeps_the_phase(db):
    t = template_for(db, "Most sixes in the powerplay in IPL 2026")
    assert t.id == 9
    run = runner.run(t.sql, t.params)
    phase_leader = runner.run(
        "SELECT SUM(sixes) FROM mv_batter_phase WHERE competition_id = 2 AND season = 2026 AND phase = 1 "
        "GROUP BY batter_id ORDER BY 1 DESC LIMIT 1")
    assert run.rows[0][run.columns.index("sixes")] == phase_leader.rows[0][0]


@pytest.mark.parametrize("question, table", [
    ("What is Rashid Khan's bowling average across all T20 cricket?", "mv_bowler_phase"),
    ("What percentage of CPL matches were won by the chasing side?", "mv_venue_season"),
    ("How many ducks has Rohit Sharma made in T20Is?", "wickets"),
    ("How many sixes were hit in IPL 2024?", "mv_batter_phase"),
    ("What was the run rate in the death overs in IPL 2024?", "mv_innings_totals"),
])
def test_prompt_includes_the_tables_a_question_needs(db, question, table):
    """Found in the eval: "bowl" did not match "bowling", so the model got no bowling table and refused."""
    from app.ask.prompt import tables_for

    assert table in tables_for(match_names(db, question))
