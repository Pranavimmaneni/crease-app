"""W-30 live check (PAID; run only after Pranav's yes with the amount): automatic prompt caching in a tool loop.

    cd api
    ..\\..\\..\\"Untitled Folder"\\crease-app\\api\\.venv\\Scripts\\python.exe -m app.llm.cache_check --max-usd 0.18

It runs the stats agent (Sonnet 5.5, real tools on the warehouse) on dev questions of eval/gate_30.csv, each
question once with ANTHROPIC_AUTO_CACHE=off and once with it on. It prints the tokens of each turn (input,
cache read, cache write) and the cost, then the cost change. Only dev questions (rule 9: never held_out).
It stops before a run when the spent money plus the largest run so far would pass --max-usd.
It never prints the key. Tests never run this file.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

GATE = Path(__file__).resolve().parents[3] / "eval" / "gate_30.csv"
DEFAULT_QIDS = "Q007,Q012,Q027"


class TurnLog:
    """A provider wrapper that keeps the usage of every turn."""

    def __init__(self, inner):
        self._inner, self.turns = inner, []

    def __getattr__(self, attr):
        return getattr(self._inner, attr)

    def chat(self, role, **kw):
        chat, turns = self._inner.chat(role, **kw), self.turns

        class Logged:
            def __getattr__(self, attr):
                return getattr(chat, attr)

            def step(self):
                reply = chat.step()
                turns.append(reply)
                return reply

            def add_tool_results(self, results):
                chat.add_tool_results(results)

        return Logged()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--qids", default=DEFAULT_QIDS)
    ap.add_argument("--max-usd", type=float, default=0.18)
    a = ap.parse_args()

    from app.agents import stats_agent
    from app.config import settings
    from app.llm.anthropic_provider import AnthropicProvider
    from app.llm.base import ModelError
    from app.tools.base import ToolContext

    rows = {r["qid"]: r for r in csv.DictReader(open(GATE, encoding="utf-8"))}
    qids = [q.strip() for q in a.qids.split(",") if q.strip()]
    for q in qids:
        if q not in rows or rows[q]["split"] != "dev":
            print(f"{q}: not a dev question: stop (rule 9).")
            return 2
    provider = AnthropicProvider()
    plan = []
    for i, q in enumerate(qids):  # alternate the order, so neither mode always runs first
        plan += [(q, "off"), (q, "on")] if i % 2 == 0 else [(q, "on"), (q, "off")]
    spent, largest, runs = 0.0, 0.0, []
    for q, mode in plan:
        if spent + max(largest, 0.04) > a.max_usd:
            print(f"STOP before {q} {mode}: spent ${spent:.4f}, cap ${a.max_usd:.2f}")
            break
        settings()["ANTHROPIC_AUTO_CACHE"] = mode
        log = TurnLog(provider)
        try:
            ans = stats_agent.answer(rows[q]["question"], log, ctx=ToolContext())
            status = ans.status
        except ModelError as error:
            status = f"error {error.kind}"
        cost = sum(t.cost_usd for t in log.turns)
        spent, largest = spent + cost, max(largest, cost)
        runs.append((q, mode, log.turns, cost, status))
        print(f"\n{q} auto_cache={mode} status={status} turns={len(log.turns)} cost=${cost:.4f}")
        for n, t in enumerate(log.turns, 1):
            u = t.usage
            print(f"  turn {n}: in={u.input_tokens} cache_read={u.cache_read_tokens} "
                  f"cache_write={u.cache_write_tokens} out={u.output_tokens} ${t.cost_usd:.5f}")
    settings().pop("ANTHROPIC_AUTO_CACHE", None)

    print("\nsummary (cost per turn removes the effect of a different number of turns)")
    for mode in ("off", "on"):
        rs = [r for r in runs if r[1] == mode]
        turns = sum(len(r[2]) for r in rs)
        cost = sum(r[3] for r in rs)
        later = [t for r in rs for t in r[2][1:]]
        read2 = sum(t.usage.cache_read_tokens for t in later)
        prompt2 = sum(t.usage.input_tokens + t.usage.cache_read_tokens + t.usage.cache_write_tokens for t in later)
        print(f"  {mode:3s}: runs={len(rs)} turns={turns} cost=${cost:.4f} per turn=${cost / max(turns, 1):.5f} "
              f"turn 2+ prompt read from cache={100 * read2 / max(prompt2, 1):.0f}%")
    print(f"total spent ${spent:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
