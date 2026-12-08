"""Value model v2 (plan v4 X-3): features use only data before the auction, league strength, scarcity, band rules,
inner cross-validation choices and the input readers. Synthetic data only; no warehouse, no model call."""
import datetime as dt
import math

import numpy as np
import pytest

from app.auction import valuation as val
from app.auction import value_v2 as v2

DATE = "2025-11-24"
D = dt.date.fromisoformat(DATE).toordinal()


def row(days_before: int, comp: int, runs=20, balls=15, out=1, bb=0, br=0, wk=0):
    return [D - days_before, comp, runs, balls, out, bb, br, wk]


def history(matches: dict[int, list[list]], prices=None, players=None) -> val.History:
    return val.History({p: np.array(sorted(r), dtype=float) for p, r in matches.items()}, prices or {},
                       players or {p: {"dob": D - 27 * 365, "role": "batter", "nationality": "India", "t20i_first": None}
                                   for p in matches})


def reg(pid, base=1.0, role="batter", overseas=False, **kw):
    return v2.Reg(season=2026, player_id=pid, name=f"P{pid}", base_cr=base, overseas=overseas, role=role,
                  capped=kw.pop("capped", False), **kw)


def test_league_strength_ipl_is_1_and_uses_only_rows_before_the_date():
    # players 1, 2 play IPL (2) and BBL (4); player 3 plays only SMAT (3)
    h = history({1: [row(100, 2), row(50, 4)], 2: [row(200, 2), row(30, 4)], 3: [row(40, 3), row(20, 3)],
                 4: [row(-10, 3), row(-5, 6)]})  # player 4: only after the date
    s = v2.league_strength(h, DATE)
    assert s[2] == 1.0 and s[4] == 1.0 and s[3] == 0.0
    assert 6 not in s  # rows on or after the date are not counted


def test_features_ignore_rows_on_or_after_the_auction_date_and_same_season_prices():
    base = {1: [row(100, 2), row(50, 4, runs=40, balls=20)]}
    later = {1: base[1] + [row(0, 2, runs=99, balls=30), row(-3, 4, runs=80, balls=40)]}
    a = v2.AuctionCtx(2026, DATE, 240.0, [reg(1)])
    s = {2: 1.0, 4: 0.5}
    x1, _ = v2.features(history(base, prices={1: [(2024, 3.0)]}), a.regs[0], a, s, 0, 0)
    x2, _ = v2.features(history(later, prices={1: [(2024, 3.0), (2026, 9.0)]}), a.regs[0], a, s, 0, 0)
    assert np.allclose(x1, x2)
    assert len(x1) == len(v2.PRICE_FEATURES)


def test_form_is_weighted_by_league_strength():
    a = v2.AuctionCtx(2026, DATE, 240.0, [reg(1), reg(2)])
    strong = history({1: [row(10 * i, 2) for i in range(1, 11)], 2: [row(10 * i, 3) for i in range(1, 11)]})
    s = {2: 1.0, 3: 0.2}
    x1, f1 = v2.features(strong, a.regs[0], a, s, 0, 0)
    x2, f2 = v2.features(strong, a.regs[1], a, s, 0, 0)
    i = v2.SELL_FEATURES.index("log_w_matches_1y")
    assert f1["w_matches_1y"] == pytest.approx(10.0) and f2["w_matches_1y"] == pytest.approx(2.0)
    assert x1[i] > x2[i]
    j = v2.SELL_FEATURES.index("log_matches_1y")
    assert x1[j] == x2[j]  # the same number of matches; only the weighted form differs


def test_scarcity_counts_same_role_same_group_with_base_at_least_as_high():
    regs = [reg(1, 2.0), reg(2, 2.0), reg(3, 1.0), reg(4, 2.0, role="bowler"), reg(5, 2.0, overseas=True),
            reg(6, 0.3)]
    ctx = v2.pool_context(regs)
    assert ctx[0] == (1, 4)  # player 2 is the only alternative; 4 good batters (base >= 1 cr, any group)
    assert ctx[2] == (2, 4)  # players 1 and 2
    assert ctx[5][0] == 3  # players 1, 2 and 3 (Indian batters with base >= 0.3)


def test_set_and_list_position_features():
    regs = [reg(1, set_no=1, list_sr_no=1), reg(2, set_no=4, list_sr_no=50), reg(3, set_no=20, list_sr_no=100)]
    a = v2.AuctionCtx(2026, DATE, 240.0, regs)
    h = history({1: [row(10, 2)], 2: [row(10, 2)], 3: [row(10, 2)]})
    xs = [v2.features(h, r, a, {2: 1.0}, 0, 0)[0] for r in regs]
    i12, i36, ip = (v2.SELL_FEATURES.index(k) for k in ("set_1_2", "set_3_6", "list_pos"))
    assert [x[i12] for x in xs] == [1.0, 0.0, 0.0]
    assert [x[i36] for x in xs] == [0.0, 1.0, 0.0]
    assert [round(x[ip], 2) for x in xs] == [0.01, 0.5, 1.0]


def synthetic_rows(n=240, seed=7):
    """3 seasons; good players (high base, many matches) sell more and for more."""
    rng = np.random.default_rng(seed)
    rows = []
    for k in range(n):
        season = 2023 + k % 3
        good = k % 4 == 0
        base = 2.0 if good else 0.3
        x = rng.normal(0, 1, len(v2.PRICE_FEATURES))
        x[v2.SELL_FEATURES.index("log_base")] = math.log(base)
        x[v2.SELL_FEATURES.index("log_ipl_matches_2y")] = (3.0 if good else 0.5) + rng.normal(0, 0.3)
        sold = rng.random() < (0.85 if good else 0.2)
        price = base * math.exp(abs(rng.normal(1.2 if good else 0.3, 0.5))) if sold else None
        rows.append({"season": season, "x": x, "base_cr": base, "sold": sold, "price": price})
    return rows


def test_fit_picks_settings_from_the_grids_and_ranks_good_players_higher():
    rows = synthetic_rows()
    m = v2.fit(rows)
    c = m.choice
    assert c["sell_l2"] in v2.SELL_L2 and c["gbm"] in v2.GBM and c["low"] in v2.LOW and c["widen"] in v2.WIDEN
    assert c["cap_cr"] == max(r["price"] for r in rows if r["sold"])
    X = np.array([r["x"] for r in rows])
    good = np.array([r["base_cr"] == 2.0 for r in rows])
    p = m.p_sell(X)
    assert p[good].mean() > p[~good].mean() + 0.3
    b = m.bands(X, np.array([r["base_cr"] for r in rows]))
    assert np.all(b[:, 0] <= b[:, 1] + 1e-9) and np.all(b[:, 1] <= b[:, 2] + 1e-9)
    assert np.all(b[:, 0] >= np.array([r["base_cr"] for r in rows]) - 1e-9)
    assert np.all(b[:, 2] <= m.cap_cr + 1e-9)


def test_band_factors_move_p10_toward_base_and_widen_only_p90():
    rows = synthetic_rows()
    m = v2.fit(rows, {"sell_l2": 5.0, "gbm": v2.GBM[0], "low": 1.0, "widen": 1.0})
    X = np.array([r["x"] for r in rows])[:20]
    base = np.full(20, 2.0)
    b1 = m.bands(X, base)
    m.low, m.widen = 0.0, 2.0
    b2 = m.bands(X, base)
    assert np.allclose(b2[:, 0], 2.0)  # low 0: P10 is the base price
    assert np.allclose(b1[:, 1], b2[:, 1])  # P50 does not move
    assert np.all(b2[:, 2] >= b1[:, 2] - 1e-9)


def test_reasons_down_are_only_negative_effects():
    m = v2.fit(synthetic_rows(), {"sell_l2": 5.0, "gbm": v2.GBM[0], "low": 1.0, "widen": 1.0})
    x = np.zeros(len(v2.PRICE_FEATURES))
    down = m.drivers(x, top=5, effect="down")
    assert all(d["effect"] == "down" and d["logit"] < 0 for d in down)
    assert all(d["label"] in v2.LABELS.values() for d in down)


def test_reg_from_row_reads_register_and_2027_list():
    r = v2.reg_from_row(2026, {"player": "A", "country": "England", "reserve_price_lakh": "200",
                               "capped_status": "Capped", "specialism": "ALL-ROUNDER", "t20_caps": "40",
                               "ipl_caps": "", "player_id": "12", "set_no": "2", "list_sr_no": "9"})
    assert (r.base_cr, r.overseas, r.role, r.capped, r.t20_caps, r.ipl_caps, r.set_no) == (2.0, True, "allrounder",
                                                                                           True, 40, 0, 2)
    r27 = v2.reg_from_row(2027, {"name": "B", "overseas": "no", "nationality": "India", "reserve_price_lakh": "30",
                                 "c_u_a": "Uncapped", "specialism": "WICKETKEEPER", "player_id": ""})
    assert (r27.base_cr, r27.overseas, r27.role, r27.capped, r27.player_id) == (0.3, False, "keeper", False, None)


def test_read_money_prefers_official_and_counts_each_team_once(tmp_path):
    p = tmp_path / "purse.csv"
    p.write_text(
        "season,team,field,value_cr,value_usd,confidence,team_id,source,note,retrieved_at\n"
        "2024,RCB,remaining_before_auction_cr,20,,reported (Wikipedia),7,,,\n"
        "2024,Royal Challengers Bengaluru,remaining_before_auction_cr,23.25,,official,7,,,\n"
        "2024,MI,remaining_before_auction_cr,17.75,,official,4,,,\n"
        "2024,MI,remaining_after_auction_cr,1,,official,4,,,\n", encoding="utf-8")
    assert v2.read_money(p) == {2024: pytest.approx(41.0)}


def test_mark_unsold_last():
    regs = {2026: [reg(1), reg(2), reg(3)]}
    for r in regs[2026]:
        r.season = 2026
    ids = {2024: {1, 2}, 2025: {1}}
    sold = {2025: {1: 2.0}}
    v2.mark_unsold_last(regs, sold, {2024: {2}}, ids)
    one, two, three = regs[2026]
    assert not one.unsold_last  # sold in 2025
    assert two.unsold_last and two.called_unsold_last  # on the 2024 list, called and not sold since
    assert not three.unsold_last  # on no recent list


# ---------------------------------------------------------------- 8 Dec: Indian conditions and the SMAT scouting rule

def irow(days_before: int, in_india=1, v_india=0, smat=0, runs=30, balls=20, bb=0, br=0, wk=0):
    return [D - days_before, in_india, v_india, smat, runs, balls, bb, br, wk]


def test_india_facts_use_only_the_windows_before_the_date():
    rows = np.array([irow(100, runs=60, balls=30), irow(800, runs=99, balls=10),  # 800 days: outside 2 years
                     irow(-3, runs=99, balls=10),  # after the date
                     irow(200, in_india=0, v_india=1, runs=40, balls=20), irow(400, in_india=0, v_india=1)],
                    dtype=float)  # 400 days: T20I v India outside 12 months
    f = v2.india_facts(rows, D)
    assert (f["india_runs"], f["india_balls"]) == (60.0, 30.0)
    assert (f["v_india_matches"], f["v_india_runs"], f["v_india_balls"]) == (1, 40.0, 20.0)
    assert v2.india_facts(None, D)["india_balls"] == 0.0


def test_india_features_are_shrunk_to_par_and_par_without_data():
    a = v2.AuctionCtx(2026, DATE, 500.0, [reg(1), reg(2)],
                      india={1: np.array([irow(50, runs=200, balls=100)], dtype=float)})
    h = history({1: [row(50, 2)], 2: [row(50, 2)]})
    i = v2.SELL_FEATURES.index("india_sr_z")
    x1, f1 = v2.features(h, a.regs[0], a, {2: 1.0}, 0, 0)
    x2, _ = v2.features(h, a.regs[1], a, {2: 1.0}, 0, 0)
    sr = 100 * (200 + 1.35 * 30) / 130  # 30-ball prior at par 135
    assert math.isclose(x1[i], (sr - 135) / 20) and 0 < x1[i] < (200 - 135) / 20
    assert x2[i] == 0.0 and f1["india_balls"] == 100.0
    assert len(x1) == len(v2.PRICE_FEATURES) and set(v2.SELL_FEATURES) <= set(v2.LABELS)


def test_smat_scouting_rule_and_lift():
    from app.auction import scouting

    india = {1: np.array([irow(30, smat=1, runs=300, balls=160)], dtype=float),  # strong bat
             2: np.array([irow(30, smat=1, runs=120, balls=110)], dtype=float),  # SR 109: not strong
             3: np.array([irow(30, smat=1, runs=0, balls=0, bb=150, br=150, wk=9)], dtype=float),  # strong bowl
             4: np.array([irow(400, smat=1, runs=300, balls=160)], dtype=float),  # older than 12 months
             5: np.array([irow(30, smat=1, runs=300, balls=160)], dtype=float)}  # capped: not eligible
    players = [{"id": i, "player_id": i, "name": f"P{i}", "overseas": False, "capped": i == 5} for i in range(1, 6)]
    got = scouting.scouts(players, india, DATE)
    assert {x["player"]["id"] for x in got} == {1, 3}
    assert [x["smat"]["score"] for x in got] == sorted((x["smat"]["score"] for x in got), reverse=True)
    s1 = next(x["smat"] for x in got if x["player"]["id"] == 1)
    assert s1["strong_bat"] and not s1["strong_bowl"] and s1["smat_sr"] == 187.5
    assert "300 runs from 160 balls" in scouting.reason(s1)
    assert scouting.lift(0.3) > 0.3 and math.isclose(scouting.lift(0.3), 0.463, abs_tol=0.002)
    assert scouting.lift(0.99) < 1.0
