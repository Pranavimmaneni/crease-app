"""Make eval/gate_30.csv: the 30 Ask gate questions (PRD v2 section 4.1).

Source: crease-data/phase2/out/scouts/knowledge/nl_question_bank.csv (stats categories only:
ask, player, venue, matchup; auction and rules questions belong to other modes).
- 30 questions: 22 "yes", 5 "partial", 3 "no" (so the gate also tests coverage notes and refusals).
- Stratified by competition x metric: round-robin over strata in a seeded order, at most 2 questions
  per question template (the text with names and numbers removed), fixed seed.
- Split: 20 dev, 10 held out (7 yes, 2 partial, 1 no), stratified the same way.
The held-out 10 never go into a prompt or an example (tests/test_gate_30.py checks the code tree).

Run (repo root): api/.venv/Scripts/python.exe eval/make_gate_30.py
"""
import csv
import hashlib
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

SEED = 20261125
QUOTA = {"yes": 22, "partial": 5, "no": 3}
HELD_OUT = {"yes": 7, "partial": 2, "no": 1}
CATEGORIES = {"ask", "player", "venue", "matchup"}
REPO = Path(__file__).resolve().parents[1]
DEFAULT_BANK = Path.home() / "Downloads" / "crease-data" / "phase2" / "out" / "scouts" / "knowledge" / "nl_question_bank.csv"

METRICS = [  # first match wins
    ("ball_tracking", r"line and length|yorker|beaten|shot|wagon|commentary|good length|short ball|reverse sweep|"
                      r"googly|pull shot|control percentage|ball speed|slower ball|win probability"),
    ("matchup", r"\bvs\b|matchup|dismissed .* most|against|beat spin|struggle"),
    ("profile", r"summary|hand and bowling style|age and nationality|capped|photo|form in the last|"
                r"player of the match|matches played"),
    ("team_venue", r"\bwin\b|won|chas|total|first-innings|first innings|toss|par score|rain|batting first|"
                   r"extras|winning score|six rate|ground|venue|boundary size|dew|temperature"),
    ("wickets", r"wicket|bowling figures|hat-trick|stumping|catches|dismissal"),
    ("rate", r"strike rate|economy|dot ball|boundary percentage|balls per boundary|fastest fifty"),
    ("runs_sixes", r"runs|sixes|hundreds|score"),
]


def metric_of(question: str) -> str:
    q = question.lower()
    for name, pattern in METRICS:
        if re.search(pattern, q):
            return name
    return "other"


def template_of(question: str) -> str:
    q = re.sub(r"\b(19|20)\d\d\b", "#", question)
    q = re.sub(r"\b[A-Z][A-Za-z0-9.']*\b", "X", q)  # names, teams, venues, competitions (T20I, SA20 too)
    return re.sub(r"(X\s*)+", "X ", q).strip().lower()


def seeded_key(qid: str) -> str:
    return hashlib.sha256(f"{SEED}:{qid}".encode()).hexdigest()


def stratified_pick(rows: list[dict], n: int, rng: random.Random, per_template: int = 2,
                    templates: dict | None = None) -> list[dict]:
    strata = defaultdict(list)
    for r in sorted(rows, key=lambda r: seeded_key(r["qid"])):
        strata[(r["scope_competition"], r["metric"])].append(r)
    order = sorted(strata)
    rng.shuffle(order)
    picked = []
    templates = defaultdict(int) if templates is None else templates  # shared across calls
    while len(picked) < n and any(strata[k] for k in order):
        for k in order:
            while strata[k]:
                r = strata[k].pop(0)
                if templates[r["template"]] < per_template:
                    templates[r["template"]] += 1
                    picked.append(r)
                    break
            if len(picked) == n:
                break
    return picked


def main(bank_path: Path) -> int:
    rows = [r for r in csv.DictReader(open(bank_path, encoding="utf-8")) if r["category"] in CATEGORIES]
    for r in rows:
        r["metric"] = metric_of(r["question"])
        r["template"] = template_of(r["question"])
    rng = random.Random(SEED)
    chosen, used = [], defaultdict(int)
    for answer, n in QUOTA.items():
        chosen += stratified_pick([r for r in rows if r["can_answer"] == answer], n, rng, templates=used)
    assert len(chosen) == 30, len(chosen)
    held = set()
    for answer, n in HELD_OUT.items():
        held |= {r["qid"] for r in stratified_pick([r for r in chosen if r["can_answer"] == answer], n, rng,
                                                    per_template=1)}
    assert len(held) == 10
    behaviour = {"yes": "answer", "partial": "answer_with_coverage_note", "no": "refuse_with_reason"}
    out = REPO / "eval" / "gate_30.csv"
    cols = ["qid", "split", "question", "category", "can_answer", "expected_behavior", "competition", "season",
            "metric", "coverage_layer", "scope_matches", "scope_balls", "expected_value", "expected_sql",
            "checked_against", "checked_by", "checked_on", "notes"]
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in sorted(chosen, key=lambda r: (r["qid"] in held, r["qid"])):
            w.writerow({"qid": r["qid"], "split": "held_out" if r["qid"] in held else "dev",
                        "question": r["question"], "category": r["category"], "can_answer": r["can_answer"],
                        "expected_behavior": behaviour[r["can_answer"]], "competition": r["scope_competition"],
                        "season": r["scope_season"], "metric": r["metric"], "coverage_layer": r["coverage_layer"],
                        "scope_matches": r["scope_matches"], "scope_balls": r["scope_balls"],
                        "expected_value": "", "expected_sql": "", "checked_against": "", "checked_by": "",
                        "checked_on": "", "notes": r["can_answer_note"]})
    print(f"Wrote {out} (seed {SEED}): 30 questions, {30 - len(held)} dev, {len(held)} held out")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_BANK))
