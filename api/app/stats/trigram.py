"""Trigram word similarity in Python, for the name search on the DuckDB warehouse (DuckDB has no pg_trgm).

It follows the pg_trgm rules that the Postgres search used:
  * Text is lower case. A word is a run of letters and digits. Each word gets 2 blanks in front and 1 behind,
    then every run of 3 characters is a trigram ('cat' -> '  c', ' ca', 'cat', 'at ').
  * word_similarity(q, text) = the best similarity between the trigrams of q and any continuous run of the
    trigrams of text, where similarity = shared / (in q + in the run - shared).
  * `q <% text` is true when word_similarity is at least 0.6 (the pg_trgm default).
Scores can differ from Postgres in the third decimal place for some names; the order of results is the same idea.
"""
import re

THRESHOLD = 0.6
_WORD = re.compile(r"[^\W_]+", re.UNICODE)


def trigrams(text: str) -> list[str]:
    """The trigrams of text in order (with repeats)."""
    out = []
    for word in _WORD.findall(text.lower()):
        padded = f"  {word} "
        out.extend(padded[i:i + 3] for i in range(len(padded) - 2))
    return out


def word_similarity(q_set: frozenset[str], ordered: list[str]) -> float:
    """q_set: the set of trigrams of the search text. ordered: trigrams(candidate)."""
    if not q_set or not ordered:
        return 0.0
    hits = [i for i, t in enumerate(ordered) if t in q_set]
    best = 0.0
    for a, start in enumerate(hits):  # the best run starts and ends on a shared trigram
        seen: set[str] = set()
        shared = 0
        pos = start
        for end in hits[a:]:
            while pos <= end:
                t = ordered[pos]
                if t not in seen:
                    seen.add(t)
                    shared += t in q_set
                pos += 1
            score = shared / (len(q_set) + len(seen) - shared)
            if score > best:
                best = score
    return best


class Index:
    """Texts with an owner id. find(q) -> {owner_id: (best score, best text)} for texts with q <% text."""

    def __init__(self, rows: list[tuple[int, str]]):
        self._rows = [(owner, text, trigrams(text)) for owner, text in rows if text]
        self._by_trigram: dict[str, list[int]] = {}
        for n, (_, _, ordered) in enumerate(self._rows):
            for t in set(ordered):
                self._by_trigram.setdefault(t, []).append(n)

    def find(self, q: str) -> dict[int, tuple[float, str]]:
        q_set = frozenset(trigrams(q))
        candidates: set[int] = set()
        for t in q_set:
            candidates.update(self._by_trigram.get(t, ()))
        found: dict[int, tuple[float, str]] = {}
        for n in candidates:
            owner, text, ordered = self._rows[n]
            score = word_similarity(q_set, ordered)
            if score >= THRESHOLD and score > found.get(owner, (0.0, ""))[0]:
                found[owner] = (score, text)
        return found
