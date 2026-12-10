"""Form windows use only matches on earlier dates (no future leakage); values recomputed naively."""
import unittest

import numpy as np
import pandas as pd

from .common import T


class TestFormLeakage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = T("mart_player_form")
        cls.pm = T("core_player_match")

    def test_window_end_before_match(self):
        f = self.f[self.f.window_end_date.notna()]
        self.assertTrue((f.window_end_date.astype(str) < f.match_date.astype(str)).all())
        self.assertTrue((self.f.days_since_last_match.dropna() > 0).all())

    def test_first_match_has_no_history(self):
        first = self.pm.sort_values(["player_id", "match_date"]).drop_duplicates("player_id")
        x = self.f.merge(first[["player_id", "match_id"]], on=["player_id", "match_id"])
        self.assertTrue((x.prior_matches == 0).all())
        self.assertTrue((x.d365_bat_runs == 0).all())

    def test_naive_recompute(self):
        pm = self.pm
        s = self.f.sample(min(400, len(self.f)), random_state=11)
        for r in s.itertuples():
            h = pm[(pm.player_id == r.player_id) & (pm.match_date < r.match_date)] \
                .sort_values(["match_date", "match_id"])
            bat = h[h.batted]
            last5 = bat.tail(5)
            last10 = bat.tail(10)
            bowl10 = h[h.bowled].tail(10)
            d0 = (pd.Timestamp(r.match_date) - pd.Timedelta(days=365)).strftime("%Y-%m-%d")
            y = h[h.match_date >= d0]
            with self.subTest(player=r.player_id, match=r.match_id):
                self.assertEqual(r.prior_matches, len(h))
                self.assertEqual(r.bat_last5_runs, int(last5.bat_runs.sum()))
                self.assertEqual(r.bat_last5_innings, len(last5))
                self.assertEqual(r.bat_last10_balls, int(last10.bat_balls.sum()))
                self.assertEqual(r.bowl_last10_wkts, int(bowl10.bowl_wkts.sum()))
                self.assertEqual(r.d365_matches, len(y))
                self.assertEqual(r.d365_bowl_runs, int(y.bowl_runs.sum()))
                if len(h):
                    self.assertEqual(str(r.window_end_date), str(h.match_date.max()))

    def test_current_snapshot_includes_everything(self):
        cur = T("mart_player_form_current").set_index("player_id")
        last = self.pm.groupby("player_id").match_date.max()
        self.assertTrue((cur.last_match_date.astype(str) == last.reindex(cur.index).astype(str)).all())
        self.assertTrue((cur.prior_matches == self.pm.groupby("player_id").size().reindex(cur.index)).all())


if __name__ == "__main__":
    unittest.main()
