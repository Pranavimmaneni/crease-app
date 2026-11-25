"""Ask templates on the Phase 3 warehouse. Values are checked on dev gate questions and fixed facts only
(never held-out questions). Skips when the DuckDB snapshot is missing."""
import csv
from pathlib import Path

import pytest
import sqlglot

from app.ask import templates_v2 as T
from tests.warehouse_fixture import needs_warehouse, warehouse

ROOT = Path(__file__).resolve().parents[2]
pytestmark = needs_warehouse


def ans(q):
    return T.answer(q, warehouse())


@pytest.mark.parametrize("qid", ["Q007", "Q012", "Q020", "Q027", "Q029", "Q034", "Q036", "Q041", "Q042", "Q047", "Q146"])
def test_dev_gate_questions_answered_by_templates(qid):
    row = next(r for r in csv.DictReader(open(ROOT / "eval" / "gate_30.csv", encoding="utf-8")) if r["qid"] == qid)
    assert row["split"] == "dev"
    a = ans(row["question"])
    assert a is not None and a.status == "ok", qid
    from app.agents.answer_check import numbers_in_text
    head = [v for v, _, _ in numbers_in_text(row["expected_value"].split(";")[0].split("(")[0].split(":")[0])]
    got = [v for v, _, _ in numbers_in_text(a.sentence)]
    assert all(h in got for h in head), (qid, a.sentence, head)


def test_known_values():
    a = ans("How many runs did Virat Kohli score in IPL 2016?")
    assert a.template == "player_batting" and a.big_value == "973" and a.sample_balls == 640 and a.sample_matches == 16
    assert "IPL 2016" in a.sentence and "973" in a.sentence and "640" in a.sentence
    a = ans("Who scored the most runs in BBL 2023?")
    assert "2023-24" in a.sentence and a.sample_balls == 353  # the leader's balls faced
    a = ans("Who won the IPL 2022?")
    assert a.template == "season_winner" and "Gujarat Titans" in a.sentence


def test_questions_that_go_to_the_agent():
    for q in ["Yorker economy by team in CPL 2023",          # line/length layer
              "Wagon wheel zones for Heinrich Klaasen in CPL 2024",
              "How many runs did Rohit score?",             # one-word name, not sure who
              "Which venue has the highest average first innings score in BBL?",
              "Most runs in an innings in IPL",             # per innings, not a season total
              "What is Bumrah's economy per wicket ratio?",
              "Average ball speed of Jofra Archer",
              "Who won the toss most in IPL 2024?"]:
        assert T.match(T.parse(q)) is None, q


def test_parse_names_and_scope():
    p = T.parse("Suryakumar Yadav strike rate against leg-spin in the death overs in IPL 2021-24 min 50 balls")
    assert [e.id for e in p.players] == [838] and p.phase == 3 and p.kind_words == "leg-spin"
    assert p.comp == "IPL" and p.season_keys == ["2021", "2022", "2023", "2024"] and p.min_balls == 50
    p = T.parse("How many matches did RCB win in IPL 2024?")
    assert p.teams and set(p.teams[0].team_ids) >= {38, 39}
    p = T.parse("Kohli v Bumrah")
    assert [e.name for e in p.players] == ["Virat Kohli", "Jasprit Bumrah"] or len(p.players) == 2


def test_every_template_sql_parses_as_postgres_and_skips_super_overs():
    qs = ["Virat Kohli runs in IPL 2016", "Jasprit Bumrah economy in the death overs in IPL 2024",
          "Virat Kohli vs Jasprit Bumrah", "Who gets Virat Kohli out most?", "Dismissal types for Virat Kohli",
          "Virat Kohli runs at Wankhede Stadium", "Jasprit Bumrah wickets at Wankhede Stadium",
          "Most runs in IPL 2024", "Most wickets in IPL 2024", "Most sixes in BBL", "Most fours in IPL",
          "Best strike rate in the death overs in IPL 2024", "Best economy in the powerplay in IPL 2024",
          "Most dot balls in IPL 2024", "Highest individual score in IPL", "Best bowling figures in IPL",
          "Most hundreds in IPL", "Most fifties in IPL", "Fastest fifty in IPL", "How many hat-tricks in IPL",
          "Most player of the match awards in BBL", "Who won the IPL 2023?",
          "How many matches did Mumbai Indians win in IPL 2020?", "Highest team total in IPL",
          "Lowest team total in IPL", "Average first innings score at Eden Gardens",
          "Chasing win percentage at Eden Gardens", "Highest total at Eden Gardens", "Is Rinku Singh capped?",
          "Most runs for Mumbai Indians in IPL 2020", "Virat Kohli strike rate against spin in IPL 2024"]
    seen = set()
    for q in qs:
        a = ans(q)
        assert a is not None, q
        seen.add(a.template)
        sqlglot.parse_one(a.sql, read="postgres")
        if "core_ball" in a.sql:
            assert "is_super_over" in a.sql, q
        if a.balls_sql:
            assert "is_super_over" in a.balls_sql and a.sample_balls is not None, q
    assert len(seen) >= 25, sorted(seen)


def test_coverage_note_on_style_filters():
    a = ans("Most runs against spin in T20I 2026")  # bowling style known on 71.8% of T20I 2026 balls
    assert a is not None and a.status == "ok" and a.coverage_note and "71.8" in a.coverage_note
    assert a.coverage_note in a.sentence
    a = ans("Virat Kohli strike rate against spin in IPL 2026")  # 91.3%: no note
    assert a is not None and a.coverage_note is None


def test_no_rows_and_unknown_season():
    a = ans("Most runs in IPL 2005")  # no IPL season in 2005
    assert a is not None and a.status == "no_rows"
