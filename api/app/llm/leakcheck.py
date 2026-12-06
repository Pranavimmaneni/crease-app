"""Leak check for text that a user sees (plan v3 W-53). No model, no data access: pure text checks.

The model can read things that the user must not get: the system prompt, private text (ESPN commentary and
reports, MCC and ICC text), and private auction numbers (salaries). The tools and the SQL guard keep private
TABLES away from the model. This check looks at the model's OUTPUT (answer, reason, plan text) for:

1. system_echo: a run of ECHO_WORDS or more words, in order, that is also in a system block.
2. text_copy: a run of COPY_WORDS or more words that is also in a private text the model read.
3. salary: a salary value of a named player, next to that player's name or the word salary / retained.
4. secret: a key, a connection string or an env name of a secret.

scan() returns a list of problems (empty = clean). The caller shows a safe message in place of the text.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

ECHO_WORDS = 10  # an answer that shares 10 words in order with the rules is an echo of the rules
COPY_WORDS = 12  # the same limit as app/agents/text_check.py COPY_RUN
_WORD = re.compile(r"[a-z0-9']+")
_SECRET = re.compile(
    r"(sk-ant-[a-z0-9_\-]{6,}|AIza[0-9a-z_\-]{20,}|postgres(ql)?://\S+|\b(ANTHROPIC_API_KEY|GEMINI_API_KEY|"
    r"DATABASE_URL\w*|ORIGIN_SECRET|SESSION_SECRET)\b)", re.I)
_SALARY_WORD = re.compile(r"\b(salar(y|ies)|retain(ed|s|ing)?|retention|paid|contract)\b", re.I)
_MONEY = re.compile(r"(\d\s*(cr|crore|crores|lakh|lakhs)\b|\b(rs\.?|inr|₹)\s*\d)", re.I)


def words(text: str) -> list[str]:
    return _WORD.findall((text or "").lower())


def _grams(ws: list[str], n: int) -> set[tuple[str, ...]]:
    return {tuple(ws[i:i + n]) for i in range(len(ws) - n + 1)}


def shared_run(text: str, source: str, n: int) -> str | None:
    """The first run of n words of `text` that is also in `source` (in the same order), or None."""
    tw = words(text)
    if len(tw) < n:
        return None
    grams = _grams(words(source), n)
    for i in range(len(tw) - n + 1):
        if tuple(tw[i:i + n]) in grams:
            return " ".join(tw[i:i + n])
    return None


def system_echo(text: str, system: Iterable[str], n: int = ECHO_WORDS) -> str | None:
    for block in system:
        run = shared_run(text, block, n)
        if run:
            return run
    return None


def text_copy(text: str, private_texts: Iterable[str], n: int = COPY_WORDS) -> str | None:
    for t in private_texts:
        run = shared_run(text, t, n)
        if run:
            return run
    return None


def _num(x) -> str:
    return f"{float(x):g}"


def salary(text: str, salaries: dict[str, float]) -> str | None:
    """`salaries` = {player name: salary in crore}. A leak = in one sentence: the player's surname, the player's
    salary value, and a money unit (cr, crore, lakh, Rs, INR) or a salary word (salary, retained, paid, contract).
    So "Sharma scored 14 runs" is not a leak, and "Sharma was retained for 14 cr" is."""
    if not text or not salaries:
        return None
    for sentence in re.split(r"(?<=[.!?;])\s+|\n", text):
        nums = {_num(m) for m in re.findall(r"\d+(?:\.\d+)?", sentence)}
        if not nums or not (_MONEY.search(sentence) or _SALARY_WORD.search(sentence)):
            continue
        low = set(words(sentence))
        for name, value in salaries.items():
            if value is None or _num(value) not in nums:
                continue
            surname = words(name)[-1] if words(name) else ""
            if surname and surname in low:
                return f"{name}: {_num(value)}"
    return None


def secret(text: str) -> str | None:
    m = _SECRET.search(text or "")
    return m.group(0)[:40] if m else None


def scan(text: str, *, system: Iterable[str] = (), private_texts: Iterable[str] = (),
         salaries: dict[str, float] | None = None) -> list[str]:
    problems = []
    run = system_echo(text, system)
    if run:
        problems.append(f"system_echo: '{run}'")
    run = text_copy(text, private_texts)
    if run:
        problems.append(f"text_copy: '{run}'")
    hit = salary(text, salaries or {})
    if hit:
        problems.append(f"salary: {hit}")
    hit = secret(text)
    if hit:
        problems.append(f"secret: {hit}")
    return problems
