"""Range and consistency checks on marts and enrichments."""
import unittest

import numpy as np

from .common import T


# Ranges are wide on purpose: associate T20Is include very low-scoring matches (par 35, SR 17 over 100+ balls).
class TestSanity(unittest.TestCase):
    def test_batting_rates(self):
        b = T("mart_batter_phase")
        q = b[b.balls >= 100]
        self.assertTrue(q.strike_rate.between(10, 300).all(), q.strike_rate.describe())
        self.assertTrue(b[b.balls > 0].strike_rate.between(0, 700).all())
        self.assertTrue((b.boundary_pct.dropna() <= 100).all() and (b.dot_pct.dropna() <= 100).all())
        self.assertTrue((b.outs <= b.innings + 1).all())   # run-out without facing counts as an innings
        p0 = b[b.phase == 0]
        self.assertTrue((p0.high_score.dropna() <= p0.runs[p0.high_score.notna()]).all())

    def test_bowling_rates(self):
        w = T("mart_bowler_phase")
        q = w[(w.balls >= 120) & (w.phase == 0)]
        self.assertTrue(q.economy.between(2, 15).all(), q.economy.describe())
        self.assertTrue((w.wickets <= w.balls).all())

    def test_venue_pars(self):
        v = T("mart_venue_summary")
        q = v[v.par_matches >= 5]
        self.assertTrue(q.par_inn1_runs.between(30, 260).all(), q.par_inn1_runs.describe())
        for c in ["chase_win_pct", "toss_winner_win_pct", "toss_field_pct", "pace_wkt_share_pct"]:
            self.assertTrue(v[c].dropna().between(0, 100).all(), c)
        p = T("mart_venue_par_phase")
        self.assertTrue(p[p.innings >= 5].run_rate.between(2, 18).all())
        prof = T("mart_venue_profile")
        self.assertTrue(prof.boundary_straight_m.dropna().between(45, 100).all())

    def test_par_phase_adds_up(self):
        v = T("mart_venue_summary")
        q = v[v.par_matches >= 5]
        tot = q.par_pp_runs + q.par_mid_runs + q.par_death_runs
        self.assertTrue((np.abs(tot - q.avg_inn1_runs) <= 1.0).all())

    def test_weather(self):
        w = T("core_match_weather")
        self.assertTrue(w.temp_start_c.between(-10, 50).all())
        self.assertTrue(w.rh_start_pct.between(0, 100).all())
        self.assertTrue((w.dew_gap_inn2_mean_c >= -0.5).all())
        self.assertTrue(w.start_hour_used.between(10, 23).all())
        self.assertTrue(set(w.start_basis) <= {"known_start", "imputed_start"})

    def test_match_context(self):
        mc = T("core_match_context")
        ok = mc.start_hour_local.dropna()
        self.assertTrue(ok.between(0, 24).all())
        d = mc.dropna(subset=["chase_won", "bat_first_won"])
        self.assertTrue((d.chase_won.astype(bool) != d.bat_first_won.astype(bool)).all())
        x = mc.dropna(subset=["start_time_utc"])
        diff = (np.abs((x.start_time_utc.astype(str).str[:10].astype("datetime64[ns]")
                        - x.match_date.astype("datetime64[ns]")).dt.days))
        self.assertTrue((diff <= 1).all())

    def test_team_season(self):
        t = T("mart_team_season")
        self.assertTrue((t.wins + t.losses + t.no_results + t.ties == t.matches).all())
        self.assertTrue(t.win_pct.dropna().between(0, 100).all())
        self.assertTrue(t.avg_overseas_in_xi.dropna().between(0, 11).all())
        self.assertTrue(t.avg_age_xi.dropna().between(15, 45).all())

    def test_auction(self):
        a = T("mart_auction_player_2027")
        self.assertTrue(a.age_at_auction.dropna().between(15, 60).all(),
                        a[~a.age_at_auction.between(15, 60) & a.age_at_auction.notna()][["player_id", "age_at_auction"]])
        self.assertEqual(int((a.status_2027 == "retained").sum()), len(T("stg_auction2027_retained").dropna(subset=["player_id"]).drop_duplicates("player_id")))
        team = T("mart_auction_team_2027")
        self.assertEqual(len(team), 10)
        self.assertTrue(((team.total_purse_cr - team.purse_left_cr - team.salaries_cr).abs() <= 6).all())

    def test_coverage(self):
        c = T("mart_coverage")
        self.assertTrue(c.pct.between(0, 100).all())
        self.assertTrue((c.numerator <= c.denominator).all())
        d = c[c.layer == "core.deliveries"]
        self.assertTrue((d.pct == 100).all())

    def test_no_text_in_marts(self):
        """ESPN-derived text must not reach marts: no long free-text columns."""
        cat = T("etl_table_catalog")
        for n in cat[cat.layer == "mart"].table_name:
            df = T(n)
            for c in df.columns:
                if df[c].dtype == object or str(df[c].dtype).startswith(("string", "str")):
                    with self.subTest(table=n, column=c):
                        self.assertLessEqual(int(df[c].dropna().astype(str).str.len().max() or 0), 200)


if __name__ == "__main__":
    unittest.main()
