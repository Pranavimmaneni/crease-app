"""Citation and quote check for Mode 2 answers (PRD v2 4.2 and section 6 rule 4; ANSWER_CONTRACT.md 3). No model.

1. Every [Tn] marker is a hit retrieved in this answer; an answered text has at least one marker.
2. Every quoted passage ("..." or the quote field) is really in a cited chunk (whitespace and case ignored).
3. At most one ESPN quote; quotes from ESPN, MCC, ICC and news text have 14 words or fewer.
4. No unquoted copy: no run of 12 or more words taken from ESPN, MCC, ICC or news text outside quotation marks.
5. Numbers: each number is in the question, in a cited chunk, or a law or clause number.
"""
from __future__ import annotations

import re

from app.agents.answer_check import numbers_in_text, number_supported

FREE = {"crease-own", "cc-by-sa-4.0"}
QUOTE_WORDS = 14
COPY_RUN = 12
_REF = re.compile(r"\[(T\d+)\]")
_QUOTED = re.compile(r"[\"“]([^\"”]{3,600})[\"”]")
_RULE_NO = re.compile(r"\b\d+(\.\d+)+\b")
_WORD = re.compile(r"[a-z0-9']+")


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _contains(chunk: str, passage: str) -> bool:
    w = " ".join(_words(passage))
    return bool(w) and w in " ".join(_words(chunk))


def refs_in(text: str) -> list[str]:
    return list(dict.fromkeys(_REF.findall(text or "")))


def check(submission: dict, texts: dict[str, dict], question: str) -> list[str]:
    status = submission.get("status")
    answer = submission.get("answer") or ""
    reason = submission.get("reason") or ""  # shown to the user when there is no answer
    problems: list[str] = []
    refs = refs_in(answer)
    unknown = [r for r in refs if r not in texts]
    if unknown:
        problems.append(f"unknown citation refs {unknown}: cite only refs from this turn's search results")
    if status == "answered" and not [r for r in refs if r in texts]:
        problems.append("cite each claim with a ref in square brackets, for example [T1]")
    cited = {r: texts[r] for r in refs if r in texts}

    quotes = [(m.group(1), cited) for m in _QUOTED.finditer(answer)]
    quotes += [(m.group(1), texts) for m in _QUOTED.finditer(reason)]
    espn = 0
    for q, allowed in quotes:
        source = next((t for t in allowed.values() if _contains(t["text"], q)), None)
        if source is None and allowed is texts:
            continue  # words of the question in quotation marks; a long copy is found below
        if source is None:
            problems.append(f'the quote "{q[:60]}" is not in any cited text: quote exactly, or paraphrase')
            continue
        if source["licence"] not in FREE and len(_words(q)) > QUOTE_WORDS:
            problems.append(f'the quote "{q[:60]}..." has {len(_words(q))} words; ESPN, MCC and ICC quotes '
                            f"must be {QUOTE_WORDS} words or fewer")
        if source["licence"] == "espn-private":
            espn += 1
    if espn > 1:
        problems.append(f"{espn} ESPN quotes: at most one per answer; paraphrase the rest")

    outside = _QUOTED.sub(" ", answer) + " . " + _QUOTED.sub(" ", reason)
    ow = _words(outside)
    grams = {" ".join(ow[i:i + COPY_RUN]) for i in range(len(ow) - COPY_RUN + 1)}
    for ref, t in texts.items():  # every retrieved text: also one that the answer does not cite
        if t["licence"] in FREE or not grams:
            continue
        cw = " ".join(_words(t["text"]))
        if any(g in cw for g in grams):
            problems.append(f"the answer copies a long passage from {ref} without quotation marks: paraphrase it")
            break

    known = {float(v) for v, _, _ in numbers_in_text(question)}
    for t in cited.values():
        known |= {float(v) for v, _, _ in numbers_in_text(_RULE_NO.sub(" ", t["text"]))}
        known |= {float(v) for v, _, _ in numbers_in_text(t["text"])}
    plain = _RULE_NO.sub(" ", _REF.sub(" ", answer))
    bad = [raw for v, d, raw, pct in numbers_in_text(plain, with_pct=True) if not number_supported(v, d, known, pct)]
    if bad:
        problems.append("these numbers are not in the cited texts or the question: " + ", ".join(sorted(set(bad))[:8]))
    if status in ("refused", "not_found") and not (submission.get("reason") or answer).strip():
        problems.append("give the reason in `reason`")
    return problems


def render(answer: str, texts: dict[str, dict]) -> tuple[str, list[dict]]:
    """Answer text with [Tn] kept as markers, and the citation list the browser may show (no chunk text)."""
    out, n = [], {}
    for ref in refs_in(answer):
        if ref in texts and ref not in n:
            n[ref] = len(out) + 1
            c = texts[ref]["citation"]
            out.append({"ref": ref, "n": n[ref], "label": c.get("label"), "url": c.get("url"),
                        "licence": c.get("licence")})
    text = _REF.sub(lambda m: f"[{n[m.group(1)]}]" if m.group(1) in n else "", answer)
    return text, out
