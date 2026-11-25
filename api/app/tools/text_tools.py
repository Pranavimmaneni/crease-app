"""Text search tools for Mode 2 (PRD v2 4.2; phase3/rag/ANSWER_CONTRACT.md).

search_text: hybrid search on the lean index (BM25 + dense + metadata). get_rule: exact law or clause number.
Each hit gets a ref (T1, T2 ...) for citations. The model sees the chunk text; anything that can reach the
browser is only the citation (label, url, licence) and the safe quote (14 words or fewer for ESPN, MCC, ICC
and news text). The texts are kept in ctx.texts for the answer check and are never logged or stored.
"""
from __future__ import annotations

from app.tools.base import Tool, ToolContext

MAX_HITS = 8
TEXT_DOC_TYPES = ["commentary", "story", "law", "playing_condition", "rule_change", "glossary", "ball_code",
                  "field_position", "auction_rule", "wikipedia"]
META_KEYS = ("doc_type", "competition", "season_key", "date", "innings", "over_no", "rule_doc", "rule_no",
             "rule_title", "version", "is_current", "kind", "term", "match_id")


def _index():
    from app.rag.lean_index import get_index
    return get_index()


def _register(ctx: ToolContext, hit) -> dict:
    for ref, t in ctx.texts.items():
        if t["chunk_id"] == hit.chunk_id:
            break
    else:
        ref = f"T{len(ctx.texts) + 1}"
        ctx.texts[ref] = {"chunk_id": hit.chunk_id, "licence": hit.meta.get("licence"), "text": hit.text,
                          "quote": hit.quote, "citation": hit.citation, "doc_type": hit.meta.get("doc_type")}
    meta = {k: hit.meta.get(k) for k in META_KEYS if hit.meta.get(k) not in (None, "")}
    return {"ref": ref, "title": hit.meta.get("title"), "licence": hit.meta.get("licence"),
            "quote_limit_words": hit.citation.get("quote_limit_words"), "meta": meta, "text": hit.text}


def search_text(ctx: ToolContext, query: str, k: int = 5, doc_types: list[str] | None = None,
                competition: str | None = None, season_key: str | None = None, match_id: int | None = None) -> dict:
    filters = {}
    if competition:
        filters["competition"] = competition.strip().upper()
    if season_key:
        filters["season_key"] = str(season_key)
    if match_id is not None:
        filters["match_id"] = int(match_id)
    hits = _index().search(query, k=min(int(k), MAX_HITS), mode="hybrid", filters=filters or None,
                           doc_types=doc_types or None)
    out = [_register(ctx, h) for h in hits]
    note = None if out else "No text found. Try other words or fewer filters, or say that no source covers it."
    return {"hits": out, "source": "lean text index", "coverage_note": note,
            "rules": "Cite each claim with its ref in square brackets, e.g. [T1]. Paraphrase. At most one quote of "
                     "14 words or fewer from ESPN, MCC or ICC text; Wikipedia and Crease text may be quoted."}


def get_rule(ctx: ToolContext, rule_no: str, doc_type: str | None = None, rule_doc_contains: str | None = None) -> dict:
    ix = _index()
    where, params = ["doc_type IN ('law', 'playing_condition')", "rule_no = ?"], [rule_no.strip()]
    if doc_type:
        where.append("doc_type = ?")
        params.append(doc_type)
    if rule_doc_contains:
        where.append("LOWER(COALESCE(rule_doc, '')) LIKE ?")
        params.append(f"%{rule_doc_contains.lower()}%")
    rows = ix._db().execute(f"SELECT row FROM chunk WHERE {' AND '.join(where)} "
                            f"ORDER BY is_current DESC, version DESC LIMIT 5", params).fetchall()
    hits = [ix._hit(r[0], 1.0, n + 1, rule_no, {}) for n, r in enumerate(rows)]
    out = [_register(ctx, h) for h in hits]
    note = None if out else f"No law or clause {rule_no} in the index. Use search_text instead."
    return {"hits": out, "source": "lean text index (laws and playing conditions)", "coverage_note": note}


def _obj(properties: dict, required: list[str]) -> dict:
    return {"type": "object", "additionalProperties": False, "required": required, "properties": properties}


TEXT_TOOLS: list[Tool] = [
    Tool("search_text",
         "Search match commentary, match reports and previews, the Laws of Cricket, playing conditions, rule changes, "
         "the Crease glossary and Wikipedia. Returns hits with a ref (T1, T2 ...) to cite.",
         _obj({"query": {"type": "string", "maxLength": 300},
               "k": {"type": "integer", "minimum": 1, "maximum": MAX_HITS},
               "doc_types": {"type": "array", "items": {"type": "string", "enum": TEXT_DOC_TYPES}},
               "competition": {"type": "string", "description": "short name: IPL, BBL, T20I ..."},
               "season_key": {"type": "string"}, "match_id": {"type": "integer"}}, ["query"]),
         search_text),
    Tool("get_rule",
         "Exact lookup of a law or playing-condition clause by number, for example '41.3.4' or '28.7.2'. "
         "Newest version first.",
         _obj({"rule_no": {"type": "string", "maxLength": 20},
               "doc_type": {"type": "string", "enum": ["law", "playing_condition"]},
               "rule_doc_contains": {"type": "string", "maxLength": 60}}, ["rule_no"]),
         get_rule),
]
