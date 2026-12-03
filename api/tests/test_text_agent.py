"""Mode 2: text tools, citation and quote check, text agent with a scripted fake model. Needs the lean index."""
import pytest

from app.agents import text_agent, text_check
from app.rag.lean_index import index_dir
from app.tools.base import ToolContext
from tests.test_stats_agent import FakeProvider, last

pytestmark = pytest.mark.skipif(not (index_dir() / "manifest.json").exists(), reason="lean index not built")


def tctx():
    ctx = ToolContext.__new__(ToolContext)
    ctx.calls, ctx.queries, ctx.texts, ctx.answer, ctx.submits = [], {}, {}, None, 0
    return ctx


TEXTS = {
    "T1": {"chunk_id": "a", "licence": "espn-private", "citation": {"label": "ESPNcricinfo: x", "url": "u1", "licence": "espn-private"},
           "text": "Hazlewood to de Kock, OUT, full and wide, de Kock chases it and edges to the keeper. He made 4 runs."},
    "T2": {"chunk_id": "b", "licence": "mcc-copyright", "citation": {"label": "MCC Laws", "url": "u2", "licence": "mcc-copyright"},
           "text": "41.3.4 If the umpires consider that the condition of the ball has been unfairly changed they shall "
                   "change the ball and award 5 penalty runs to the opposing side."},
    "T3": {"chunk_id": "c", "licence": "espn-private", "citation": {"label": "ESPNcricinfo: y", "url": "u3", "licence": "espn-private"},
           "text": "A brilliant catch at long-on ends the innings in style."},
    "T4": {"chunk_id": "d", "licence": "crease-own", "citation": {"label": "Crease", "url": None, "licence": "crease-own"},
           "text": "Term: free hit. Only run out, hit the ball twice or obstructing the field can dismiss the batter."},
}


def test_text_check_accepts_a_good_answer():
    a = {"status": "answered", "answer": 'De Kock edged a full, wide ball to the keeper [T1]; the commentary says "de Kock '
                                         'chases it and edges to the keeper" [T1]. He made 4 [T1].'}
    assert text_check.check(a, TEXTS, "How was de Kock out?") == []
    text, cites = text_check.render(a["answer"], TEXTS)
    assert "[1]" in text and "[T1]" not in text and cites == [{"ref": "T1", "n": 1, "label": "ESPNcricinfo: x",
                                                                "url": "u1", "licence": "espn-private"}]


def test_text_check_rules():
    c = lambda ans, st="answered": text_check.check({"status": st, "answer": ans}, TEXTS, "q")  # noqa: E731
    assert any("cite" in p for p in c("De Kock was caught behind."))
    assert any("unknown" in p for p in c("He was caught [T9]."))
    assert any("not in any cited" in p for p in c('He "slashed hard at a wide one" [T1].'))
    assert any("ESPN quotes" in p for p in c('"edges to the keeper" [T1] and "A brilliant catch at long-on" [T3].'))
    long_q = '"If the umpires consider that the condition of the ball has been unfairly changed they shall change the ball" [T2]'
    assert any("words" in p for p in c(long_q))
    copy = ("The rule says if the umpires consider that the condition of the ball has been unfairly changed they shall "
            "act [T2].")
    assert any("copies" in p for p in c(copy))
    assert any("numbers" in p for p in c("They award 6 penalty runs [T2]."))
    assert c("Law 41.3.4 says the umpires change the ball and award 5 penalty runs [T2].") == []
    assert c('"Only run out, hit the ball twice or obstructing the field can dismiss the batter." [T4]') == []  # free text
    assert c("", "not_found") and not text_check.check({"status": "not_found", "answer": "", "reason": "none"}, TEXTS, "q")


def test_text_check_also_reads_the_reason_and_texts_that_are_not_cited():
    copied = "If the umpires consider that the condition of the ball has been unfairly changed they shall change it"
    assert any("copies" in p for p in text_check.check({"status": "not_found", "answer": "", "reason": copied}, TEXTS, "q"))
    assert any("copies" in p for p in text_check.check({"status": "answered", "answer": copied + " [T1]."}, TEXTS, "q"))
    two = 'It says "edges to the keeper" and "A brilliant catch at long-on".'
    assert any("ESPN quotes" in p for p in text_check.check({"status": "refused", "answer": "", "reason": two}, TEXTS, "q"))


def test_text_agent_with_tools_and_check():
    def submit(res):
        ref = last(res, "get_rule")["hits"][0]["ref"]
        return [("submit_answer", {"status": "answered",
                                   "answer": f"If the umpires agree the ball's condition was changed unfairly, they "
                                             f"try to identify the players responsible [{ref}]."})]
    def wrong_number(res):
        ref = last(res, "get_rule")["hits"][0]["ref"]
        return [("submit_answer", {"status": "answered", "answer": f"The umpires award 5 penalty runs [{ref}]."})]

    def after_error(res):
        assert "numbers" in last(res, "submit_answer")["error"]  # 5 is not in the current clause text
        return submit(res)
    script = [[("get_rule", {"rule_no": "41.3.4"})], wrong_number, after_error]
    ctx = ToolContext(allowed=frozenset())
    a = text_agent.answer("What does Law 41.3.4 say?", FakeProvider(script), ctx=ctx)
    assert a.status == "answered", a.problems
    assert a.citations and a.citations[0]["url"] and "[1]" in a.text
    assert all("text" not in c for c in a.citations)
    assert all("text" not in str(call) or call["tool"] == "submit_answer" for call in a.tool_calls)


def test_text_agent_fixes_a_bad_quote_then_gives_up():
    bad = [("submit_answer", {"status": "answered", "answer": 'He said "something never written" [T1].'})]
    script = [[("search_text", {"query": "de Kock dismissed KKR v RCB 2025-03-22", "doc_types": ["commentary"], "k": 3})],
              bad, bad, bad]
    a = text_agent.answer("How was de Kock out?", FakeProvider(script), ctx=ToolContext(allowed=frozenset()))
    assert a.status == "unchecked" and a.text == ""


def test_router_rules_send_the_60_text_questions_to_text_mode():
    import json
    from pathlib import Path

    from app.agents.router import route_by_rules

    root = Path(__file__).resolve().parents[2]
    rows = [json.loads(x) for x in open(root / "eval" / "text_60.jsonl", encoding="utf-8")]
    wrong = [(r["qid"], r["question"]) for r in rows if (route_by_rules(r["question"]) or
                                                          type("R", (), {"mode": "model"})).mode != "text"]
    assert wrong == []
    assert route_by_rules("What is the purse left for CSK?").mode == "auction"
    assert route_by_rules("What is the highest total in IPL?").mode == "stats"
