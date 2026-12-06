"""F2 (P's W-53 finding, X's P10 run): a share x100 matches only a number that the text writes as a percent.
Before: with rows [[4, 741]], "400 runs" passed (4 x 100), and an auction summary passed "more than 85% of the purse"
on a loose match. No model, no warehouse."""
from app.agents import answer_check as ac
from app.agents.answer_check import number_supported, numbers_in_text


def test_numbers_in_text_marks_a_written_percent():
    got = numbers_in_text("29.5% of balls, 12 per cent, 40 percent, 400 runs and 7 overs", with_pct=True)
    assert [(v, pct) for v, _, _, pct in got] == [(29.5, True), (12.0, True), (40.0, True), (400.0, False), (7.0, False)]
    assert all(len(t) == 3 for t in numbers_in_text("29.5% and 400"))  # callers that unpack 3 values still work


def test_the_x100_rule_needs_a_percent():
    known = {4.0, 741.0}
    assert not number_supported(400, 0, known)  # "Kohli scored 400 runs in 4 matches"
    assert not number_supported(400, 0, known, pct=False)
    assert number_supported(4, 0, known) and number_supported(741, 0, known)
    assert number_supported(29.5, 1, {0.295}, pct=True)  # a share written as 29.5%
    assert not number_supported(29.5, 1, {0.295})  # "29.5 runs" from a share of 0.295


def test_unsupported_numbers_reads_the_percent_itself():
    class Ctx:
        calls = []
    from app.tools.base import ToolCall

    Ctx.calls = [ToolCall("run_sql", {}, {"rows": [[4, 741, 0.295]]}, False, 1)]
    assert ac.unsupported_numbers("Kohli scored 400 runs in 4 matches.", Ctx, "q") == ["400"]
    assert ac.unsupported_numbers("He scored 741 runs; 29.5% of them in boundaries.", Ctx, "q") == []
    assert ac.unsupported_numbers("He scored 29.5 runs a match.", Ctx, "q") == ["29.5"]


def test_the_gt_purse_claim_needs_its_own_cell():
    """X's P10 case: GT spent 8.15 of 8.75 cr (93.1%). "More than 85%" needs a cited 85 or 0.85; the spend and the purse
    are not enough, and neither is a near value such as 0.8 or 86."""
    cells = {8.15, 8.75, 0.8, 86.0}
    claim = [(v, d, pct) for v, d, _, pct in numbers_in_text("GT spent more than 85% of the purse", with_pct=True)]
    assert claim == [(85.0, 0, True)]
    assert not any(number_supported(v, d, cells, pct) for v, d, pct in claim)
    share = round(8.15 / 8.75, 3)  # a share made by code and cited (X passes it as a cell)
    assert number_supported(93, 0, cells | {share}, pct=True)
    assert not number_supported(93, 0, cells | {share}, pct=False)
