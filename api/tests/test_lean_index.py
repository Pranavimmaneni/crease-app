"""Lean text index (PRD v2 section 5). Skips when the index is not built on this PC."""
import pytest

from app.rag.lean_index import LeanIndex, fts_query, index_dir

pytestmark = pytest.mark.skipif(not (index_dir() / "manifest.json").exists(),
                                reason="lean index not built (api/scripts/build_lean_index.py)")


@pytest.fixture(scope="module")
def ix():
    return LeanIndex()


def test_law_number_is_found_first(ix):
    hits = ix.search("What does Law 41.3.4 say about replacing the ball when its condition was changed?", k=5)
    m = hits[0].meta  # chunk ids change with each index build; the law and its number do not
    assert (m["doc_type"], m["rule_no"], m["is_current"]) == ("law", "41.3.4", 1)


def test_espn_text_is_cut_to_a_short_quote(ix):
    hits = ix.search("How was Quinton de Kock dismissed in KKR v RCB on 2025-03-22?", k=5,
                     doc_types=["commentary", "story"])
    assert hits
    for h in hits:
        if h.meta["licence"] == "espn-private":
            assert len(h.quote.split()) <= 14
            assert h.citation["quote_limit_words"] == 14


def test_filters_and_doc_types(ix):
    hits = ix.search("powerplay fielding restrictions", k=5, doc_types=["law", "playing_condition"])
    assert hits and all(h.meta["doc_type"] in ("law", "playing_condition") for h in hits)
    hits = ix.search("dismissed caught", k=5, filters={"competition": "IPL", "season_key": "2025"})
    assert all(h.meta["competition"] == "IPL" and h.meta["season_key"] == "2025" for h in hits if h.score >= 0)


def test_fts_query_is_safe_for_any_text():
    assert fts_query('"; DROP TABLE chunk; -- NEAR( OR') == '"drop" OR "table" OR "chunk" OR "near" OR "drop table" OR "table chunk" OR "chunk near"'
    assert fts_query("the of a") is None
