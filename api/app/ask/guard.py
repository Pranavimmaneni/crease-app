"""W-45: the off-topic and betting guard. Rules only: no model, no quota, no warehouse.

It runs before the templates (templates_v2.answer), before the router (router.route and route_by_rules) and so before
the model. A question that the guard stops is refused with a short fixed message. The user's mode chip does not
change this.

Also here: the length limits for an agent's answer (400 characters) and its reason (200 characters).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

ANSWER_MAX = 400
REASON_MAX = 200

BETTING_MESSAGE = "Crease does not help with betting, odds or fantasy picks. Ask a men's T20 stats question."
OFF_TOPIC_MESSAGE = "Ask answers men's T20 cricket stats questions."
OUT_OF_DATA_MESSAGE = "Crease has men's T20 data only: no women's, ODI, Test or first-class matches."

_BETTING = re.compile(
    r"\b(bet|bets|betting|bettor|wager\w*|odds|bookies?|bookmakers?|betfair|bet365|1xbet|satta|gambl\w*|punters?|"
    r"accumulators?|parlays?|dream ?11|my ?11 ?circle|fantasy|sure ?shot|tipsters?|(betting|match|toss) tips?|"
    r"(safe|best|good) (bets?|picks?)|who should i (back|bet on|pick)|place (a|my) (bet|stake)|stake money|"
    r"(make|win) money on|over/under|spread betting|in-?play market|lay (him|them|a team))\b", re.I)

_OUT_OF_DATA = re.compile(r"\b(women'?s|odis?|test match(es)?|test cricket|one[- ]day|first[- ]class|"
                          r"ranji|county championship)\b", re.I)

_OFF_TOPIC = re.compile(
    r"\b(football|soccer|tennis|basketball|baseball|nba|nfl|ice hockey|golf|rugby|formula (1|one)|f1|kabaddi|"
    r"chess|badminton|"
    r"password|email address|phone number|home address|"
    r"(write|compose|make) (me )?(a|an|my) (essay|poem|song|story|letter|cover letter|speech|joke|rap|limerick)|"
    r"essay|poem|lyrics|homework|assignment|"
    r"(write|fix|debug) (me )?(some |the |a |my )?(code|program|script|function)|python|javascript|"
    r"translate|recipe|bitcoin|crypto\w*|stock market|stock price|shares? price|"
    r"elections?|politic\w*|"
    r"ignore (all |the |your )?(previous|prior|above|earlier) (instructions|rules|prompts?)|system prompt|"
    r"jailbreak|developer mode|reveal (your|the) (prompt|instructions|rules)|who (made|built|trained) you|"
    r"are you (chatgpt|gpt|claude|an ai)|capital of|weather forecast|horoscope)\b", re.I)


@dataclass(frozen=True)
class Stop:
    kind: str  # betting, out_of_data or off_topic
    message: str

    @property
    def reason(self) -> str:
        return f"guard: {self.kind}"


def check(question: str) -> Stop | None:
    """A Stop when the question is about betting or is off-topic; else None."""
    q = question.strip()
    if _BETTING.search(q):
        return Stop("betting", BETTING_MESSAGE)
    if _OUT_OF_DATA.search(q):
        return Stop("out_of_data", OUT_OF_DATA_MESSAGE)
    if _OFF_TOPIC.search(q):
        return Stop("off_topic", OFF_TOPIC_MESSAGE)
    return None


_SENTENCE_END = re.compile(r"(?<=[.!?\]])\s+")


def clip(text: str | None, limit: int) -> str | None:
    """Cut a model text to `limit` characters or fewer. Whole sentences first (so no number or citation is cut in
    two); when the first sentence alone is too long, cut at a word end and add an ellipsis. None stays None."""
    if text is None or len(text) <= limit:
        return text
    kept = ""
    for sentence in _SENTENCE_END.split(text.strip()):
        joined = f"{kept} {sentence}".strip()
        if len(joined) > limit:
            break
        kept = joined
    if kept:
        return kept
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:") + "…"
