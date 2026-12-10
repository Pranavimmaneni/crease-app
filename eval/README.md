# Evals

| File | What it is |
| --- | --- |
| `bench_300.csv`, `make_bench_300.py`, `run_bench.py` | The Ask benchmark: questions with expected answers from hand-written SQL |
| `gate_30.csv`, `make_gate_30.py`, `fill_gate_30.py`, `run_gate.py` | 30 harder gate questions; 10 are held out |
| `text_60.jsonl`, `make_text_60.py`, `run_text.py` | Text questions (rules, glossary) with the passages that must be found |
| `run_gameplan.py`, `run_auction_agent.py` | Checks for plans and the auction agent |
| `replay_injection.py` | Prompt-injection replay test |
| `ask_questions.csv`, `run_eval.py` | The first Ask eval, from the midterm |
| `rag_lean_results.md` | Search results for the text index |
| `scale/` | The scale benchmark (`scale_bench.py`) and its `EXPLAIN ANALYZE` plans (`results/`) |

Results on the live data (10 Dec 2026): benchmark 294 of 299 (98.3%), gate 26 of 30, held-out 7 of 10.
Run results are written to `eval/results/`, which is not in git.
