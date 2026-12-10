"""Row-count and total reconciliation between the warehouse and master/parquet."""
import sqlite3
import unittest

import numpy as np
import pandas as pd

from .common import T, master, master_matches_in_scope, no_super, warehouse


class TestReconciliation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = master_matches_in_scope()
        cls.ids = set(cls.m.match_id)
        cls.d = master("deliveries")
        cls.d = cls.d[cls.d.match_id.isin(cls.ids)]

    def test_matches(self):
        self.assertEqual(len(T("matches")), len(self.m))
        self.assertEqual(set(T("matches").match_id), self.ids)
        self.assertEqual(len(T("core_match_context")), len(self.m))

    def test_deliveries_and_core_ball(self):
        self.assertEqual(len(T("deliveries")), len(self.d))
        self.assertEqual(len(T("core_ball")), len(self.d))
        self.assertEqual(int(T("core_ball").runs_total.sum()), int(self.d.runs_total.sum()))
        self.assertEqual(int(T("core_ball").is_wicket.sum()), int(self.d.is_wicket.sum()))

    def test_innings_summary(self):
        inn = master("innings")
        inn = inn[inn.match_id.isin(self.ids)]
        s = T("core_innings_summary")
        self.assertEqual(len(s), len(inn))
        self.assertEqual(int(s.runs.sum()), int(self.d.runs_total.sum()))

    def test_player_match(self):
        mp = master("match_players")
        mp = mp[mp.match_id.isin(self.ids) & mp.player_id.notna()]
        self.assertEqual(len(T("core_player_match")), len(mp))
        b = no_super(T("core_ball"))
        self.assertEqual(int(T("core_player_match").bat_runs.sum()), int(b.runs_batter.sum()))
        self.assertEqual(int(T("core_player_match").bowl_wkts.sum()), int(b.bowler_wickets.sum()))

    def test_batting_mart_totals(self):
        b = no_super(T("core_ball"))
        bat = T("mart_batter_phase")
        self.assertEqual(int(bat[bat.phase == 0].runs.sum()), int(b.runs_batter.sum()))
        self.assertEqual(int(bat[bat.phase > 0].runs.sum()), int(b.runs_batter.sum()))
        self.assertEqual(int(bat[bat.phase == 0].balls.sum()), int(b.is_ball_faced.sum()))

    def test_bowling_mart_totals(self):
        w = master("wickets")
        sup = T("core_ball")
        sup_ids = set(sup[sup.is_super_over.astype(bool)].delivery_id)
        w = w[w.delivery_id.isin(set(self.d.delivery_id)) & ~w.delivery_id.isin(sup_ids)]
        bowl = T("mart_bowler_phase")
        self.assertEqual(int(bowl[bowl.phase == 0].wickets.sum()), int(w.bowler_credited.sum()))
        self.assertEqual(int(bowl[bowl.phase > 0].wickets.sum()), int(w.bowler_credited.sum()))

    def test_matchup_totals(self):
        b = no_super(T("core_ball"))
        h2h = T("mart_batter_vs_bowler")
        self.assertEqual(int(h2h.balls.sum()), int(b.is_ball_faced.sum()))
        ms = T("mart_matchup_style_phase")
        self.assertEqual(int(ms[ms.phase == 0].runs.sum()), int(b.runs_batter.sum()))
        self.assertEqual(int(ms[ms.phase > 0].runs.sum()), int(b.runs_batter.sum()))

    def test_catalog_counts(self):
        cat = T("etl_table_catalog")
        for r in cat.itertuples():
            with self.subTest(table=r.table_name):
                self.assertEqual(len(T(r.table_name)), r.row_count)

    def test_sqlite_counts_and_view(self):
        path = warehouse() / "crease.sqlite"
        if not path.exists():
            self.skipTest("no sqlite file")
        con = sqlite3.connect(path)
        cat = T("etl_table_catalog")
        for r in cat.itertuples():
            with self.subTest(table=r.table_name):
                n = con.execute(f'SELECT COUNT(*) FROM "{r.table_name}"').fetchone()[0]
                self.assertEqual(n, r.row_count)
        # the core_ball view equals the materialised parquet on a sample of balls
        cb = T("core_ball")
        ids = cb.delivery_id.sample(min(2000, len(cb)), random_state=7).tolist()
        q = ("SELECT delivery_id, innings_no, season_key, bowler_runs, bowler_wickets, is_batter_dot, is_bowler_dot, "
             "bowl_kind, batter_hand, is_power_surge FROM core_ball WHERE delivery_id IN (%s) ORDER BY delivery_id"
             % ",".join(map(str, ids)))
        v = pd.read_sql_query(q, con).set_index("delivery_id")
        p = cb.set_index("delivery_id").loc[sorted(ids)]
        con.close()
        for c in ["innings_no", "bowler_runs", "bowler_wickets"]:
            np.testing.assert_array_equal(v[c].to_numpy(), p[c].to_numpy(dtype="int64"), err_msg=c)
        for c in ["is_batter_dot", "is_bowler_dot", "is_power_surge"]:
            np.testing.assert_array_equal(v[c].astype(bool).to_numpy(), p[c].astype(bool).to_numpy(), err_msg=c)
        self.assertTrue((v.season_key.astype(str).to_numpy() == p.season_key.astype(str).to_numpy()).all())
        self.assertTrue((v.bowl_kind.to_numpy() == p.bowl_kind.astype(str).to_numpy()).all())
        self.assertTrue((v.batter_hand.fillna("?").to_numpy() == p.batter_hand.astype(object).fillna("?").to_numpy()).all())


if __name__ == "__main__":
    unittest.main()
