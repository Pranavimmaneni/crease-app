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
    a = ans("Most runs against spin in T20I 2026")  # bowling style known on 71.4% of T20I 2026 balls on data v3 (71.8% on v2)
    assert a is not None and a.status == "ok" and a.coverage_note and "71.4" in a.coverage_note
    assert a.coverage_note in a.sentence
    a = ans("Virat Kohli strike rate against spin in IPL 2026")  # 91.3%: no note
    assert a is not None and a.coverage_note is None


def test_no_rows_and_unknown_season():
    a = ans("Most runs in IPL 2005")  # no IPL season in 2005
    assert a is not None and a.status == "no_rows"


@pytest.mark.parametrize("q", [
    "Most runs against CSK", "Most runs against Chennai Super Kings in IPL 2024", "Highest team total against India in T20I",
    "How many matches did Mumbai Indians lose in IPL 2020?", "Most runs in IPL 2020 to 2022",
    "Most runs in IPL between 2019 and 2022", "Most runs in IPL before 2015", "Jasprit Bumrah average in IPL",
    "Virat Kohli runs in the last 5 matches", "Most runs by uncapped players in IPL 2024",
    "Virat Kohli runs in finals", "Most runs by left-handers in IPL 2024", "Most wickets by spinners in IPL 2024",
    "Virat Kohli runs in IPL and BBL", "Most runs in a season in IPL", "Virat Kohli highest score in IPL",
    "How many maidens has Jasprit Bumrah bowled in IPL?", "Most hundreds against spin in IPL",
    "Best bowling figures in the powerplay in IPL", "How many caps does Virat Kohli have?",
    "Virat Kohli runs in matches won in IPL", "Best economy in the last four overs in IPL 2024",
    "Highest individual score at home in IPL", "Who dismissed Virat Kohli most in chases"])
def test_a_template_never_ignores_a_part_of_the_question(q):
    assert T.match(T.parse(q)) is None, q


def test_after_a_year_starts_the_next_year():
    assert T.parse("Most runs in IPL after 2020").date_from == "2021-01-01"
    assert T.parse("Most runs in IPL since 2020").date_from == "2020-01-01"


def test_team_and_venue_are_named_in_the_answer():
    assert "at Eden Gardens" in ans("Highest total at Eden Gardens").sentence
    assert "by Mumbai Indians" in ans("Highest team total by Mumbai Indians in IPL").sentence


def test_hundreds_in_the_powerplay_at_a_venue_do_not_crash():
    assert T.match(T.parse("Virat Kohli hundreds in the powerplay at Wankhede Stadium")) is None


def test_the_suggested_questions_are_free():
    for q in ["Fastest at the death", "Who scores fastest at the death?", "Who gets Kohli out?", "Chasing at Wankhede"]:
        a = ans(q)
        assert a is not None and a.status == "ok", q
    assert ans("Fastest at the death").template == "best_strike_rate"
    assert T.match(T.parse("Fastest bowler at the death")) is None
    assert ans("Fastest fifty in IPL").template == "fastest_fifty"


@pytest.mark.parametrize("q", ["Virat Kohli most runs in an IPL match", "Does Virat Kohli have the most runs in IPL",
                               "Most runs in an IPL game", "Most runs against spin by left-handers in IPL 2024"])
def test_one_match_or_a_ranking_is_not_a_total(q):
    assert T.match(T.parse(q)) is None, q


def test_a_competition_name_is_not_read_as_a_player():
    p = T.parse("Most runs in Syed Mushtaq Ali Trophy 2023")
    assert p.comp == "SMAT" and not p.players and not p.unclear_name
