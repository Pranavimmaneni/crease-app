"""eval/gate_30.csv: shape, the fixed split, and the held-out rule (PRD v2 4.1).

The held-out 10 never go into a prompt or an example: no file the API loads (app code, SQL seeds,
example files) may contain a held-out question.
"""
import csv
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GATE = REPO / "eval" / "gate_30.csv"


def rows():
    return list(csv.DictReader(open(GATE, encoding="utf-8")))


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def test_shape_and_split():
    r = rows()
    assert len(r) == 30 and len({x["qid"] for x in r}) == 30
    held = [x for x in r if x["split"] == "held_out"]
    assert len(held) == 10 and sum(x["split"] == "dev" for x in r) == 20
    assert sorted(x["can_answer"] for x in held) == ["no"] + ["partial"] * 2 + ["yes"] * 7
    assert {x["expected_behavior"] for x in r} == {"answer", "answer_with_coverage_note", "refuse_with_reason"}


def test_held_out_never_in_prompts_or_examples():
    held = [norm(x["question"]) for x in rows() if x["split"] == "held_out"]
    places = [*(REPO / "api" / "app").rglob("*.py"), *(REPO / "api" / "app").rglob("*.json"),
              *(REPO / "api" / "app").rglob("*.txt"), *(REPO / "api" / "app").rglob("*.md"),
              *(REPO / "db").glob("*.sql"), *(REPO / "eval").glob("examples*")]
    for path in places:
        text = norm(path.read_text(encoding="utf-8", errors="ignore"))
        for q in held:
            assert q not in text, f"held-out question found in {path}"
