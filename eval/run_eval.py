"""Ask eval: run the 30 questions in eval/ask_questions.csv through the model and score them.

Run from the repo root:
    api/.venv/Scripts/python.exe eval/run_eval.py --models gemini-3.5-flash-lite gemini-3.1-flash-lite

For each question it runs the same model step as Ask (prompt, model, sqlcheck, run as crease_ask, one retry).
It skips saved answers, templates, quota and query_log, so it measures the model only.

A question is correct when every value in `answer_columns` of the expected first row appears in the model's
first row: names match ignoring case, numbers match within rounding (0.06). For "top" questions a tie for
first place counts: the model may return any of the tied rows.
Only rows with checked_by_pranav = yes count toward the PRD target (25 of 30).
"""
import argparse
import csv
import decimal
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

from app.ask import runner, sqlcheck  # noqa: E402
from app.ask.model import Gemini  # noqa: E402
from app.ask.names import match_names  # noqa: E402
from app.ask.pipeline import model_sql  # noqa: E402
from app.db import connection  # noqa: E402

TOLERANCE = 0.06


def _num(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float, decimal.Decimal)):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def _matches(expected_value, actual_row) -> bool:
    n = _num(expected_value)
    if n is not None:
        return any(_num(v) is not None and abs(_num(v) - n) <= TOLERANCE for v in actual_row)
    text = str(expected_value).strip().lower()
    return any(isinstance(v, str) and v.strip().lower() == text for v in actual_row)


def correct(expected_cols, expected_rows, answer_cols, actual_rows) -> bool:
    if not expected_rows or not actual_rows:
        return not expected_rows and not actual_rows
    idx = [expected_cols.index(c) for c in answer_cols]
    first = expected_rows[0]
    numeric = [i for i in idx if _num(first[i]) is not None]
    # Rows tied with the first on every compared number also count as a right answer.
    tied = [r for r in expected_rows if all(_num(r[i]) == _num(first[i]) for i in numeric)]
    return any(all(_matches(row[i], actual_rows[0]) for i in idx) for row in tied)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", nargs="+", default=["gemini-3.5-flash-lite"])
    parser.add_argument("--file", default=str(ROOT / "eval" / "ask_questions.csv"))
    parser.add_argument("--pause", type=float, default=4.5,
                        help="seconds between questions; the free Gemini plan allows about 15 calls a minute")
    args = parser.parse_args()
    questions = list(csv.DictReader(open(args.file, encoding="utf-8")))

    expected = {}
    for q in questions:
        run = runner.run(sqlcheck.check(q["expected_sql"]).sql)
        expected[q["id"]] = run

    summary = []
    with connection() as conn:
        for name in args.models:
            model = Gemini(name)
            out_rows, right, right_checked, checked, total_ms = [], 0, 0, 0, 0
            for q in questions:
                started = time.monotonic()
                attempt = model_sql(conn, match_names(conn, q["question"]), model)
                ms = int((time.monotonic() - started) * 1000)
                total_ms += ms
                exp = expected[q["id"]]
                got = attempt.run.rows if attempt.run and attempt.run.status in ("ok", "no_rows") else None
                ok = got is not None and correct(exp.columns, exp.rows, q["answer_columns"].split(";"), got)
                is_checked = q["checked_by_pranav"].strip().lower() == "yes"
                right += ok
                checked += is_checked
                right_checked += ok and is_checked
                status = ("model error" if attempt.model_error else "refused" if attempt.refused
                          else attempt.run.status if attempt.run else "sql refused")
                print(f"{name} {q['id']:>2} {'RIGHT' if ok else 'WRONG'} {status:<11} {ms:>5} ms  {q['question'][:70]}")
                out_rows.append({
                    "id": q["id"], "question": q["question"], "correct": "yes" if ok else "no", "status": status,
                    "model_calls": attempt.calls, "ms": ms,
                    "expected_first_row": dict(zip(exp.columns, exp.rows[0])) if exp.rows else {},
                    "model_first_row": dict(zip(attempt.run.columns, got[0])) if got else {},
                    "model_sql": attempt.sql or "", "error": attempt.error or attempt.model_error or "",
                })
                time.sleep(args.pause)
            path = ROOT / "eval" / f"results_{name}.csv"
            with open(path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
                writer.writeheader()
                writer.writerows(out_rows)
            summary.append((name, right, len(questions), right_checked, checked, total_ms // len(questions)))

    print("\nModel                     right / all   right / checked by Pranav   avg time")
    for name, right, total, right_checked, checked, avg in summary:
        print(f"{name:<25} {right:>5} / {total:<5} {right_checked:>9} / {checked:<17} {avg:>5} ms")
    if any(checked == 0 for *_, checked, _avg in summary):
        print("No rows are marked checked_by_pranav = yes yet, so none count toward the 25 of 30 target.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
