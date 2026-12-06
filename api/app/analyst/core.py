"""Analyst core (collab/SPEC_agentic_analyst.md, Pranav 5 Dec 2026): a planner model asks its own questions.

The planner (game plan, auction assistant, AI franchise teams) gets the `ask` tool. It sends 1-4 questions in plain
English; each one goes through the normal Ask path in parallel: a template first (no model), else the stats agent
(SQL, the answer check). Only a checked answer is given back with its numbers. Each answer gets an ID (A1, A2 ...)
that the plan cites; the plan's number check accepts only numbers from the cited answers and tool results.

Limits (Budget): at most MAX_QUESTIONS questions, and the run stops asking when the spend reaches max_usd.
Every question and answer is sent to `emit` as an event, so the page can show the work while it runs.
"""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

from app.agents.answer_check import numbers_in_text
from app.llm.base import Provider, Usage
from app.tools.base import Tool, ToolContext

MAX_QUESTIONS = 12
MAX_BATCH = 4
MAX_ROWS_BACK = 15
QUESTION_MAX_CHARS = 300

Emit = Callable[[dict], None]


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


@dataclass
class Budget:
    max_questions: int = MAX_QUESTIONS
    max_usd: float = 1.50
    asked: int = 0
    usd: float = 0.0  # the cost of the sub-questions (the planner's own turns are added by the caller)
    usage: Usage = field(default_factory=Usage)
    models: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    slot: object | None = None  # app/llm/spend.RunSlot: counts planner turns and sub-questions (W-7b)

    def take(self, n: int) -> int:
        """How many of n questions may still run. With a slot, the money limit counts the planner's own turns too."""
        with self.lock:
            spent = self.slot.spent_usd if self.slot is not None else self.usd
            free = max(0, min(n, self.max_questions - self.asked)) if spent < self.max_usd else 0
            self.asked += free
            return free

    def spend(self, usd: float, usage: Usage | None, models: list[str]) -> None:
        with self.lock:
            self.usd += usd
            if usage is not None:
                self.usage.add(usage)
            self.models += [m for m in models if m not in self.models]


class Sources:
    """Every answer the planner got, by ID. Each source keeps its numbers (for the plan's number check) and a
    short label for the page."""

    def __init__(self):
        self.items: dict[str, dict] = {}
        self._n = 0
        self._lock = threading.Lock()

    def add(self, question: str, answer: dict) -> str:
        with self._lock:
            self._n += 1
            sid = f"A{self._n}"
            self.items[sid] = {"id": sid, "question": question, **answer, "numbers": answer_numbers(answer)}
            return sid

    def get(self, sid: str) -> dict | None:
        return self.items.get(sid)

    def public(self) -> list[dict]:
        """For the page and the run log: question, status, answer text, source (no SQL rows)."""
        return [{k: s.get(k) for k in ("id", "question", "status", "text", "coverage_note", "source")}
                for s in self.items.values()]


def answer_numbers(answer: dict) -> dict:
    """The numbers an answer holds: every number in its rows (named by column) and in its text."""
    out: dict = {}
    cols = answer.get("columns") or []
    for i, row in enumerate(answer.get("rows") or []):
        for j, v in enumerate(row):
            if _num(v):
                out[f"{cols[j] if j < len(cols) else 'col' + str(j)} (row {i + 1})"] = v
    for k, (v, _, raw) in enumerate(numbers_in_text(" ".join(x for x in (answer.get("text"), answer.get("coverage_note"))
                                                           if x))):
        out.setdefault(f"text {raw}", v)
    for key in ("sample_balls", "sample_matches"):
        if _num(answer.get(key)):
            out[key] = answer[key]
    return out


def _as_of_note(as_of: str | None) -> str:
    return f" Use only matches before {as_of}." if as_of else ""


def run_question(question: str, provider: Provider, as_of: str | None = None) -> dict:
    """One question through the Ask path: a template first (no model), else the stats agent. Returns a dict with
    status answered / no_rows / refused / failed, the answer text, columns and rows, cost and models."""
    from app.agents import stats_agent
    from app.ask import templates_v2

    q = question.strip()[:QUESTION_MAX_CHARS]
    started = time.monotonic()
    if not as_of:  # templates read the whole data; a dated question goes to the agent
        try:
            t = templates_v2.answer(q)
        except Exception:  # noqa: BLE001 - a template fault falls through to the agent
            t = None
        if t is not None and t.status in ("ok", "no_rows"):
            return {"status": "answered" if t.status == "ok" else "no_rows", "text": t.sentence,
                    "coverage_note": t.coverage_note, "columns": t.columns, "rows": t.rows[:MAX_ROWS_BACK],
                    "sample_balls": t.sample_balls, "sample_matches": t.sample_matches, "source": "template",
                    "cost_usd": 0.0, "usage": None, "models": ["template"],
                    "ms": int((time.monotonic() - started) * 1000)}
    try:
        # W-46: the tools cut every table at as_of (app/tools/asof.py); the note also tells the model
        a = stats_agent.answer(q + _as_of_note(as_of), provider, ctx=ToolContext(as_of=as_of))
    except Exception as error:  # noqa: BLE001 - one failed question must not stop the plan
        spent = getattr(error, "spent", None)
        return {"status": "failed", "text": "", "reason": f"{type(error).__name__}: {str(error)[:200]}",
                "source": "stats agent", "cost_usd": getattr(spent, "cost_usd", 0.0) or 0.0,
                "usage": getattr(spent, "usage", None), "models": getattr(spent, "models", []) or [],
                "ms": int((time.monotonic() - started) * 1000)}
    status = a.status if a.status in ("answered", "no_rows", "refused") else "failed"
    return {"status": status, "text": a.text if status == "answered" else "",
            "reason": a.reason if status != "answered" else None,
            "coverage_note": a.coverage_note, "columns": a.columns if status == "answered" else [],
            "rows": (a.rows or [])[:MAX_ROWS_BACK] if status == "answered" else [],
            "sample_balls": a.sample_balls, "sample_matches": a.sample_matches, "source": "stats agent",
            "problems": a.problems[:5] if status == "failed" else [], "cost_usd": a.cost_usd, "usage": a.usage,
            "models": a.models, "ms": int((time.monotonic() - started) * 1000)}


ASK_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["questions"],
              "properties": {"questions": {"type": "array", "items": {"type": "string"},
                                           "description": f"1-{MAX_BATCH} questions in plain English"}}}

ASK_RULES = f"""How to ask (tool `ask`)
- Send 1-{MAX_BATCH} questions in one call; they run in parallel. You have {{max_questions}} questions in total.
- Each question goes to our stats engine (SQL over ball-by-ball data). Ask one clear thing per question, with the
  player's full name, the competition (IPL or all T20s), the seasons, the phase or bowler kind, and a minimum
  number of balls when you compare players. Example: "Strike rate and dismissals of Virat Kohli against left-arm
  spin in the middle overs in the IPL since 2024".
- The data has ball-by-ball results, bowler kind, phase, batting hand, line and length for part of the balls,
  wagon zones, venue records and weather-based dew. It has no ball speed, no fitness or injury news.
- An answer has an ID (A1, A2 ...). Cite it in evidence_ids when you use its numbers. A refused or failed question
  gives no numbers: do not use it.
"""


def _short(answer: dict) -> dict:
    """What the planner model sees of one answer."""
    out = {k: answer.get(k) for k in ("id", "status", "text", "coverage_note", "reason", "sample_balls",
                                      "sample_matches") if answer.get(k) not in (None, "", [])}
    if answer.get("rows"):
        out["columns"], out["rows"] = answer["columns"], answer["rows"]
    return out


def ask_tool(provider: Provider, sources: Sources, budget: Budget, emit: Emit | None = None,
             as_of: str | None = None, cancel: threading.Event | None = None) -> Tool:
    def ask(ctx: ToolContext, questions=None) -> dict:
        if cancel is not None and cancel.is_set():
            return {"error": "the time limit is reached"}
        qs = [q.strip() for q in (questions or []) if isinstance(q, str) and q.strip()][:MAX_BATCH]
        if not qs:
            return {"error": "send 1-4 questions"}
        n = budget.take(len(qs))
        if n == 0:
            return {"error": "no questions left in the budget: write the plan now from what you have"}
        run, skipped = qs[:n], qs[n:]
        for q in run:
            emit and emit({"stage": "ask", "question": q})
        results: list[dict] = [{}] * len(run)
        with ThreadPoolExecutor(max_workers=MAX_BATCH, thread_name_prefix="ask") as pool:
            futures = {pool.submit(run_question, q, provider, as_of): i for i, q in enumerate(run)}
            for f in futures:
                results[futures[f]] = f.result()
        out = []
        for q, r in zip(run, results):
            budget.spend(r.get("cost_usd") or 0.0, r.get("usage"), r.get("models") or [])
            sid = sources.add(q, {k: v for k, v in r.items() if k not in ("usage",)})
            s = sources.get(sid)
            emit and emit({"stage": "answer", "id": sid, "question": q, "status": s["status"],
                           "text": s.get("text") or s.get("reason") or "", "source": s.get("source")})
            out.append(_short(s))
        left = budget.max_questions - budget.asked
        res = {"answers": out, "questions_left": left}
        if skipped:
            res["not_asked"] = skipped
        return res

    return Tool("ask", "Ask 1-4 questions about the data in plain English. Each is answered from SQL and checked. "
                       "Returns each answer with an ID to cite.", ASK_SCHEMA, ask)


_ID = re.compile(r"^A\d{1,3}$")


def is_answer_id(x) -> bool:
    return isinstance(x, str) and bool(_ID.match(x))


# ---------------------------------------------------------------- one planner run with a deadline (shared)

@dataclass
class RunOutcome:
    loop: object | None = None  # LoopResult, or None after an error or the deadline
    error: Exception | None = None  # ModelError (kind timeout at the deadline)
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    turns: int = 0
    models: list[str] = field(default_factory=list)


class _Tracked:
    """A provider chat that counts turns, usage and models, and makes no new turn after the deadline or a cancel."""

    def __init__(self, chat, deadline: float | None, cancel: threading.Event, deadline_s: float | None):
        self.chat, self.deadline, self.cancel, self.deadline_s = chat, deadline, cancel, deadline_s
        self.turns, self.usage, self.cost_usd, self.models = 0, Usage(), 0.0, []
        for name, value in (("deadline", deadline), ("allow_restart", False)):
            try:
                setattr(chat, name, value)
            except AttributeError:
                pass

    def step(self):
        from app.llm.base import ModelError

        if self.cancel.is_set() or (self.deadline is not None and time.monotonic() >= self.deadline):
            raise ModelError(f"the planner did not finish within {self.deadline_s:g} s", kind="timeout")
        reply = self.chat.step()
        self.turns += 1
        self.usage.add(reply.usage)
        self.cost_usd += reply.cost_usd
        if reply.model and reply.model not in self.models:
            self.models.append(reply.model)
        return reply

    def add_tool_results(self, results):
        self.chat.add_tool_results(results)


def run_planner(provider: Provider, roles: tuple[str, ...], *, system: list[str], tools: list[Tool], user: str,
                ctx: ToolContext, deadline_s: float | None, max_turns: int, max_tool_calls: int,
                free: frozenset[str], cancel: threading.Event | None = None) -> RunOutcome:
    """Run the tool loop in a worker thread, cut at deadline_s. The second role (a fallback model) is a new chat and
    is used only when the first chat failed before its first turn, so nothing starts again from the question."""
    from concurrent.futures import TimeoutError as FutureTimeout

    from app.llm.base import ModelError
    from app.llm.loop import run_tool_loop

    cancel = cancel or threading.Event()
    deadline = time.monotonic() + deadline_s if deadline_s else None
    chats: list[_Tracked] = []
    out = RunOutcome()

    def run():
        for i, role in enumerate(roles):
            chat = _Tracked(provider.chat(role, system=system, tools=[t.spec() for t in tools], user=user),
                            deadline, cancel, deadline_s)
            chats.append(chat)
            try:
                return run_tool_loop(chat, tools, ctx, max_tool_calls=max_tool_calls, free=free,
                                     done=lambda: ctx.answer is not None or cancel.is_set(), max_turns=max_turns)
            except ModelError as error:
                if i == len(roles) - 1 or not error.retryable or chat.turns > 0:
                    raise
        raise AssertionError("unreachable")

    try:
        if deadline is None:
            out.loop = run()
        else:
            pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="planner")
            future = pool.submit(run)
            pool.shutdown(wait=False)
            try:
                out.loop = future.result(timeout=max(0.0, deadline - time.monotonic()))
            except FutureTimeout:
                cancel.set()
                raise ModelError(f"the planner did not finish within {deadline_s:g} s", kind="timeout") from None
    except ModelError as error:
        out.error = error
    for chat in chats:
        out.usage.add(chat.usage)
        out.cost_usd += chat.cost_usd
        out.turns += chat.turns
        out.models += [m for m in chat.models if m not in out.models]
    return out
