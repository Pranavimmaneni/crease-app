"""Router (PRD v2 4.3; ARCHITECTURE.md 6.4). Rules first, then the router model with a JSON schema.

Returns Route(intent, confidence, source, clarifying_question). Below 0.7 the UI shows mode chips.
The router never answers the question.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.ask import guard
from app.llm.base import ModelError, Provider

INTENTS = ["stats", "text", "rules", "conditions", "auction", "gameplan", "fixtures", "out_of_scope"]
CHIPS_BELOW = 0.7
MODE_OF = {"stats": "stats", "conditions": "stats", "fixtures": "stats", "text": "text", "rules": "text",
           "auction": "auction", "gameplan": "gameplan", "out_of_scope": "none"}


@dataclass
class Route:
    intent: str
    confidence: float
    source: str  # 'rules' or 'model' or 'fallback'
    clarifying_question: str | None = None
    chips: list[str] = field(default_factory=list)
    model: str | None = None
    cost_usd: float = 0.0
    usage: object = None
    guard: str | None = None  # W-45: the guard stopped it (betting, out_of_data or off_topic)

    @property
    def mode(self) -> str:
        return self.guard or MODE_OF.get(self.intent, "none")


_RULES = re.compile(r"\b(law\s*\d+(\.\d+)*|laws? of cricket|playing conditions?|according to the (law|rules?)|"
                    r"what (is|does) the (law|rule)|is it (legal|allowed)|dls method|duckworth)\b", re.I)
_TEXT = re.compile(r"\b(how was .{1,60} (dismissed|out)|match report|commentary (said|says)|describe|story of|"
                   r"what happened in|why did|summar(y|ise|ize) (of )?the match)\b", re.I)
_GAMEPLAN = re.compile(r"\b(game ?plan|plan (against|to bowl|for)|how (should|do) we bowl)\b", re.I)
_AUCTION = re.compile(r"\b(auction|purse|retain(ed|ion)?|base price|mega auction|bid)\b", re.I)
_FIXTURES = re.compile(r"\b(fixtures?|schedule|when (do|does|is) .{1,40} play next|next match)\b", re.I)
_STATS = re.compile(r"\b(most|highest|lowest|best|worst|fastest|average|avg|economy|strike rate|\bsr\b|runs|"
                    r"wickets?|sixes|fours|boundar(y|ies)|hundreds?|centur(y|ies)|fift(y|ies)|hat-?tricks?|"
                    r"dismiss(al|als|ed)|how many|total|percentage|record|figures|wins?|won|capped|matches|"
                    r"dot ball|yorker|powerplay|death overs|middle overs|matchup|against|versus|vs\.?|"
                    r"player of the match|toss|chase|first innings|venue|top \d+|wagon wheel|zones?|"
                    r"line and length|length|shot types?|beaten|struggle|spin|pace|scored|took)\b", re.I)


_REPORT = re.compile(r"\b(report of|preview of|match (report|preview)|what is said about|what does the (report|"
                     r"preview) say)\b", re.I)
_DEFINE = re.compile(r"(^|\b)(define|definition of|explain|meaning of|what does .{1,40} (mean|stand for)|what counts as|"
                     r"what (is|are) (a|an) |what is the .{1,40}\b(and|rule|its)\b|"
                     r"how (is|are) .{1,50} (decided|played|calculated|worked out|awarded)|when (is|are) (a|an) |"
                     r"when (did|was|were) .{1,60} (introduced|start|started|change|changed|apply|applied|begin|begun))",
                     re.I)
_NAMES_A_RULE = re.compile(r"\b(rules?|regulations?|penalt(y|ies)|restrictions?|playing conditions?|match fee|"
                           r"purse|salary cap)\b", re.I)
_YEAR = re.compile(r"\b(19|20)\d\d\b")


def _has_entities(q: str) -> bool:
    """A player, team or venue name (exact alias in the warehouse). Definitions have none."""
    try:
        from app.ask.templates_v2 import parse

        p = parse(q)
        return bool(p.players or p.teams or p.venues or p.unclear_name)
    except Exception:  # no warehouse: stay on the safe side (stats words decide)
        return True


def is_text_question(q: str) -> bool:
    if _REPORT.search(q):
        return True
    if (_DEFINE.search(q) or re.search(r"\bwhat (is|are) the\b", q, re.I)) and _NAMES_A_RULE.search(q) \
            and not re.search(r"\b(left|remaining|spent|still has)\b", q, re.I):  # purse left = auction state
        return True
    return bool(_DEFINE.search(q)) and not _YEAR.search(q) and not _has_entities(q)


def guarded(question: str) -> Route | None:
    """W-45: off-topic and betting questions stop here, before every other rule and the router model."""
    stop = guard.check(question)
    return Route("out_of_scope", 0.95, "rules", guard=stop.kind) if stop else None


def route_by_rules(question: str) -> Route | None:
    q = question.strip()
    if (stopped := guarded(q)) is not None:
        return stopped
    if _RULES.search(q):
        return Route("rules", 0.95, "rules")
    if _GAMEPLAN.search(q):
        return Route("gameplan", 0.9, "rules")
    if is_text_question(q):  # definitions, rules, reports (also auction rules: the text index has them)
        return Route("text", 0.9, "rules")
    if _AUCTION.search(q):
        return Route("auction", 0.9, "rules")
    if _TEXT.search(q):
        return Route("text", 0.9, "rules")
    if _FIXTURES.search(q) and not _STATS.search(q):
        return Route("fixtures", 0.9, "rules")
    if _STATS.search(q):
        return Route("stats", 0.9, "rules")
    return None


ROUTER_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["intent", "confidence", "needs_clarification", "clarifying_question"],
    "properties": {
        "intent": {"type": "string", "enum": INTENTS},
        "confidence": {"type": "number"},
        "needs_clarification": {"type": "boolean"},
        "clarifying_question": {"type": "string"},
    },
}

ROUTER_SYSTEM = """You route questions for Crease, a men's T20 cricket stats app (IPL, T20I, BBL, CPL, SA20, SMAT, T20 Blast, MLC).
Never answer the question. Return only the JSON object.

intent:
- stats: numbers from ball-by-ball and match data (runs, wickets, economy, strike rate, records, matchups, venues, wins, player profile facts such as caps).
- conditions: venue, pitch, toss, chase, dew or weather questions that need numbers.
- text: what happened in a match, how someone was dismissed, match stories and commentary.
- rules: Laws of Cricket and playing conditions.
- gameplan: a plan against a named opponent.
- auction: IPL auction, purse, retentions, player prices.
- fixtures: upcoming matches.
- out_of_scope: not men's T20 cricket, or personal data about a person.

confidence: 0 to 1. Below 0.7 when two intents fit equally well.
needs_clarification: true only when a name is ambiguous and the question cannot be routed without it.
clarifying_question: one short question when needs_clarification is true, else an empty string."""


def route_by_model(question: str, provider: Provider) -> Route:
    data, reply = provider.structured("router", system=[ROUTER_SYSTEM], user=question, schema=ROUTER_SCHEMA)
    intent = data.get("intent") if data.get("intent") in INTENTS else "stats"
    conf = float(data.get("confidence") or 0.0)
    r = Route(intent, max(0.0, min(1.0, conf)), "model", model=reply.model, cost_usd=reply.cost_usd, usage=reply.usage)
    if data.get("needs_clarification") and data.get("clarifying_question"):
        r.clarifying_question = str(data["clarifying_question"])[:200]
    if r.confidence < CHIPS_BELOW:
        r.chips = ["stats", "text"] if intent in ("stats", "text", "rules") else [MODE_OF[intent], "stats", "text"]
    return r


def route(question: str, provider: Provider | None = None, *, mode: str | None = None) -> Route:
    """mode = the user's own choice (a chip); it wins over everything except the guard (W-45)."""
    if (stopped := guarded(question)) is not None:
        return stopped
    if mode in ("stats", "text", "gameplan", "auction"):
        return Route(mode, 1.0, "user")
    by_rules = route_by_rules(question)
    if by_rules is not None or provider is None:
        return by_rules or Route("stats", 0.5, "fallback", chips=["stats", "text"])
    try:
        return route_by_model(question, provider)
    except ModelError:
        return Route("stats", 0.5, "fallback", chips=["stats", "text"])
