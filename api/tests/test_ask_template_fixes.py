"""Two template bugs found by the W-27 gate run (6 Dec). The fixes are in code only; no held-out question goes into a
prompt or an example. No model.
1. answer() cleared big_value before the sentence was written, so "boundary percentage" and "dot-ball percentage"
   never showed their number.
2. Caps come from an outside list that has only part of the players; a player with no row in it was called
   "not capped". Now that is "Crease does not know", and every caps answer has a coverage note."""
import re

from app.ask import templates_v2
from tests.warehouse_fixture import needs_warehouse, warehouse

pytestmark = needs_warehouse


def test_boundary_percentage_is_in_the_sentence():
    a = templates_v2.answer("Boundary percentage of Rohit Sharma in IPL 2024")
    hand = warehouse().query(
        "SELECT ROUND(100.0 * SUM(CASE WHEN is_four OR is_six THEN 1 ELSE 0 END) / COUNT(*), 1) FROM core_ball b "
        "JOIN core_player p ON p.player_id = b.batter_id WHERE p.full_name = 'Rohit Sharma' AND b.competition_id = 2 "
        "AND b.season_key = '2024' AND b.is_ball_faced AND NOT b.is_super_over").scalar()
    assert a.status == "ok" and f"Boundary percentage {hand}%." in a.sentence and a.big_value == str(hand)


def test_caps_have_a_coverage_note_and_unknown_is_not_not_capped():
    wh = warehouse()
    listed, total = wh.query("SELECT (SELECT COUNT(DISTINCT player_id) FROM stg_player_caps), "
                             "(SELECT COUNT(*) FROM core_player)").rows[0]
    a = templates_v2.answer("Is Vaibhav Suryavanshi capped?")
    assert "T20I (capped, first match" in a.sentence and f"{listed} of the {total} players" in a.sentence
    unlisted = wh.query("SELECT p.full_name FROM core_player p JOIN ref_aliases r ON r.entity_id = p.player_id "
                        "AND r.entity_type = 'player' AND r.alias_norm = LOWER(p.full_name) AND NOT r.ambiguous "
                        "WHERE NOT EXISTS (SELECT 1 FROM stg_player_caps s WHERE s.player_id = p.player_id) "
                        "AND p.n_matches >= 50 ORDER BY p.player_id LIMIT 1").scalar()
    b = templates_v2.answer(f"Is {unlisted} capped?")
    assert b.sentence.startswith("Crease does not know if") and "not capped" not in b.sentence
    assert re.search(r"Coverage note: caps come from an outside list", b.sentence)
