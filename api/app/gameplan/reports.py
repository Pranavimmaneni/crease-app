"""Section 9 of the player plan: match reports (plan v3 W-61). No model.

Code finds the ESPNcricinfo match reports and previews in the lean text index that name the player (the index
tag player_ids), dated before as_of. First choice: stories about a match against the opponent or at the venue,
or stories that name the opponent or the venue. When there is none, the section says "no relevant report found"
and shows his newest reports as background (labelled).

The browser gets the headline, the link, the date and the kind, and at most 1 quote of 14 words or fewer
(ESPN rule 8). Code checks the quote: it is in the story text, it has 14 words or fewer, and it has no digit
(every number on a page comes from SQL). No other story text leaves this module. Section 9 never goes to the
model, to git or to Postgres (the run row keeps only a digest of the pack).
"""
from __future__ import annotations

import difflib
import re

import numpy as np

from app.data.warehouse import Warehouse

MAX_REPORTS = 3
QUOTE_WORDS = 14
NAME_MATCH = 0.8  # "Sooryavanshi" in a story v "suryavanshi" in our alias table
NO_REPORT = "no relevant report found"
NO_INDEX = "match reports are not available on this server"
SOURCE = "ESPNcricinfo"

_WORD = re.compile(r"[a-z0-9']+")  # the same word rule as app.agents.text_check
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\s*\n+\s*")
# Story text has no line breaks: a heading runs into the next line ("... finds a way In hard conditions ...").
# A capital function word after a word with no stop mark starts a new sentence.
_HEADING_JOIN = re.compile(r"(?<=[a-z0-9'’])\s+(?=(?:In|The|A|An|With|But|And|After|As|At|On|For|It|He|His|She|"
                           r"They|This|That|When|While|By|From|Then|There|Their|Our|We|I)\s)")
_KIND_TAIL = re.compile(r"\s*\((report|preview)\).*$", re.I)


def words(text: str) -> list[str]:
    return _WORD.findall((text or "").lower())


def quote_problems(quote: str, source_text: str) -> list[str]:
    """The code check for the one quote. An empty list = the quote can go to the page."""
    out = []
    w = words(quote)
    if not w:
        out.append("empty quote")
    if len(w) > QUOTE_WORDS:
        out.append(f"{len(w)} words (at most {QUOTE_WORDS})")
    if re.search(r"\d", quote or ""):
        out.append("a digit in the quote (numbers come from SQL)")
    if w and " ".join(w) not in " ".join(words(source_text)):
        out.append("not in the story text")
    return out


def sentences(text: str) -> list[str]:
    return [x for part in _SENTENCE.split(text or "") for x in _HEADING_JOIN.split(part) if x.strip()]


def _is_name(token: str, names: set[str]) -> bool:
    t = re.sub(r"[^a-z]", "", token.lower())
    if len(t) < 4:
        return False
    return any(t == n or difflib.SequenceMatcher(None, t, n).ratio() >= NAME_MATCH for n in names)


def pick_quote(text: str, names: set[str]) -> str | None:
    """A sentence (or a window of a sentence) that names the player, 14 words or fewer, with no digit."""
    for sentence in sentences(text):
        toks = sentence.split()
        hits = [i for i, t in enumerate(toks) if _is_name(t, names)]
        for i in hits:
            lo = max(0, i - 4)
            cand = toks[lo:lo + QUOTE_WORDS]
            while cand and len(words(" ".join(cand))) > QUOTE_WORDS:
                cand = cand[:-1]  # hyphens make 2 words in the check
            q = " ".join(cand).strip(" ,;:-–—")
            if len(words(q)) >= 5 and not quote_problems(q, text):
                return q
    return None


def name_tokens(ix, player_id: int) -> set[str]:
    keys = [k for k, ents in ix.parser.ai.table.items()
            if any(t == "player" and int(e) == int(player_id) for t, e, _ in ents)]
    return {t for k in keys for t in k.split() if len(t) >= 4}


def _headline(title: str) -> str:
    return _KIND_TAIL.sub("", title or "").strip()


def _stories(ix, player_id: int, as_of: str) -> list[dict]:
    mask = ix._contains("player_ids", int(player_id)) & ix._eq("doc_type", "story")
    vocab = ix.vocab["date"]
    ok = np.array([bool(d) and str(d) < as_of for d in vocab])
    mask &= ok[ix.codes["date"]]
    stories: dict[str, dict] = {}
    db = ix._db()
    for i in np.nonzero(mask)[0]:
        r = dict(db.execute("SELECT url, title, match_id, date, kind, licence, quotable, competition, text "
                            "FROM chunk WHERE row = ?", (int(i),)).fetchone())
        key = r["url"] or r["title"]
        s = stories.setdefault(key, {"url": r["url"], "title": r["title"], "date": r["date"], "kind": r["kind"],
                                     "competition": r["competition"], "licence": r["licence"],
                                     "quotable": bool(r["quotable"]), "match_id": r["match_id"], "texts": []})
        s["texts"].append(r["text"])
    return list(stories.values())


def _match_info(wh: Warehouse, match_ids: list[int], as_of: str) -> dict[int, dict]:
    if not match_ids:
        return {}
    ids = ", ".join(str(int(m)) for m in match_ids)  # integers from the index, not user text
    rows = wh.query(f"SELECT m.match_id, m.venue_id, m.team1_id, m.team2_id FROM matches m "
                    f"WHERE m.match_id IN ({ids}) AND m.match_date < :before", {"before": as_of}).dicts()
    return {r["match_id"]: r for r in rows}


def _mentions(ix, text: str) -> set[tuple[str, int]]:
    return {(e["type"], e["id"]) for e in ix.parser.ai.find(text) if e["type"] in ("team", "venue")}


def match_reports(wh: Warehouse, player_id: int, opponent_id: int | None, opponent: str | None,
                  venue_id: int | None, venue: str | None, as_of: str, *, ix=None) -> dict:
    base = {"source": f"{SOURCE} match reports and previews in the Crease text index, dated before the match",
            "max_quotes": 1, "quote_limit_words": QUOTE_WORDS}
    if ix is None:
        try:
            from app.rag.lean_index import get_index
            ix = get_index()
        except (FileNotFoundError, OSError, ImportError):
            return {**base, "status": "no_index", "label": NO_INDEX, "items": [], "background": [], "quote": None}
    stories = _stories(ix, player_id, as_of)
    info = _match_info(wh, sorted({int(s["match_id"]) for s in stories if s["match_id"] is not None}), as_of)
    for s in stories:
        m = info.get(int(s["match_id"])) if s["match_id"] is not None else None
        named = _mentions(ix, s["title"] + "\n" + "\n".join(s["texts"]))
        why, strength = [], 0
        if m and opponent_id is not None and opponent_id in (m["team1_id"], m["team2_id"]):
            why.append(f"match v {opponent}")
            strength += 2
        elif opponent_id is not None and ("team", int(opponent_id)) in named:
            why.append(f"names {opponent}")
            strength += 1
        if m and venue_id is not None and m["venue_id"] == venue_id:
            why.append(f"at {venue}")
            strength += 2
        elif venue_id is not None and ("venue", int(venue_id)) in named:
            why.append(f"names {venue}")
            strength += 1
        s["why"], s["strength"] = why, strength
    # stable sorts: the match itself first, then reports before previews, then newest first
    order = sorted(stories, key=lambda s: str(s["date"]), reverse=True)
    order = sorted(order, key=lambda s: s["kind"] != "report")
    order = sorted(order, key=lambda s: -s["strength"])
    relevant = [s for s in order if s["why"]][:MAX_REPORTS]
    background = [] if relevant else order[:MAX_REPORTS]
    names = name_tokens(ix, player_id)
    quote = None
    for s in relevant or background:
        if not s["quotable"]:
            continue
        for text in s["texts"]:
            q = pick_quote(text, names) if names else None
            if q:
                quote = {"text": q, "words": len(words(q)), "url": s["url"], "source": SOURCE,
                         "headline": _headline(s["title"])}
                break
        if quote:
            break

    def item(s):
        return {"headline": _headline(s["title"]), "kind": s["kind"], "date": s["date"],
                "competition": s["competition"], "url": s["url"], "source": SOURCE, "why": s["why"]}

    label = f"match reports that name him with {opponent} or {venue}" if relevant else NO_REPORT
    return {**base, "status": "found" if relevant else "none", "label": label, "items": [item(s) for s in relevant],
            "background": [item(s) for s in background],
            "background_label": "his newest match reports (background, not about this match)" if background else None,
            "stories_found": len(stories), "quote": quote}
