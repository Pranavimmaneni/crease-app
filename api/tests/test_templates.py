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
