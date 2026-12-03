"""The gate grader (eval/run_gate.py): what counts as a limit that the answer sets itself. No model, no database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval"))

import run_gate  # noqa: E402

# The real Q140 answer of 3 Dec 2026 (eval/results/gate_qids_20261203T185320Z.jsonl).
Q140 = ("Across all competitions in the data (min 150 balls vs leg-spin or left-arm wrist-spin), many batters are "
        "below 110, and the lowest is LD Chandimal at 87.7 (150 runs from 171 balls, 24 matches). The 15 lowest all "
        "fall under 100, and Faulkner, Kallis, Dilshan and Samuels are among them.")


def test_a_result_claim_is_not_a_minimum():
    assert run_gate.stated_minimums(Q140, {110.0}) == [150.0]


def test_a_minimum_is_still_seen():
    assert run_gate.stated_minimums("Batters with at least 200 balls are listed.", set()) == [200.0]
    assert run_gate.stated_minimums("He leads (min 60 balls, 30 or more matches).", set()) == [60.0, 30.0]


def test_the_limits_of_the_question_are_left_out():
    assert run_gate.stated_minimums("At least 110 and at least 40 balls.", {110.0}) == [40.0]
