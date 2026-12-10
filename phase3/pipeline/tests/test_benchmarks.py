"""Known answers from phase2/out/scouts/knowledge/validation_benchmarks.csv where they map to marts.

Uses only rows where the knowledge scout found that master agrees (master_agrees == 'yes'), so a failure
means the pipeline lost or changed data. T20I rows are skipped: their scope is one event (a World Cup),
not the calendar-year season_key.
"""
import unittest

import pandas as pd

from .common import SCOUTS, T, master


def _season_map():
    m = master("matches", ("competition_id", "season", "season_key"))
    c = master("competitions")
    m = m.merge(c[["competition_id", "short_name"]], on="competition_id")
    return m.groupby(["short_name", "season"]).season_key.agg(lambda s: s.mode().iat[0]).to_dict(), \
        dict(zip(c.short_name, c.competition_id))


class TestBenchmarks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        b = pd.read_csv(SCOUTS / "knowledge" / "validation_benchmarks.csv")
        b = b[(b.master_agrees == "yes") & (b.competition != "T20I")]
        smap, cid = _season_map()
        b = b.dropna(subset=["master_season_key"])
        # D3 changed SA20 'season' to the year the season ends; the benchmark's master_season_key predates D3
        # (it merged SA20 seasons 3 and 4 under 2025), so for SA20 the end year is taken from season_label.
        season = [int(str(lbl)[:4]) if c == "SA20" and str(lbl).isdigit() else int(s)
                  for c, s, lbl in zip(b.competition, b.master_season_key, b.season_label)]
        b["season_key"] = [smap.get((c, s)) for c, s in zip(b.competition, season)]
        b["competition_id"] = b.competition.map(cid)
        cs = T("core_season")
        have = set(zip(cs.competition_id, cs.season_key))
        cls.b = b[[(c, s) in have for c, s in zip(b.competition_id, b.season_key)]]

    def _check(self, metrics, mart, col):
        rows = self.b[self.b.metric.isin(metrics)]
        if rows.empty:
            self.skipTest("no benchmark rows in scope")
        df = T(mart)
        df = df[df.phase == 0].set_index(["player_id", "competition_id", "season_key"])[col]
        bad = []
        for r in rows.itertuples():
            got = df.get((int(r.master_entity_id), int(r.competition_id), r.season_key))
            if got is None or int(got) != int(float(r.master_value)):
                bad.append((r.benchmark_id, r.competition, r.season_key, r.entity, r.master_value, got))
        self.__class__.results = getattr(self.__class__, "results", {})
        self.__class__.results[col] = (len(rows) - len(bad), len(rows))
        self.assertEqual(bad, [], f"{len(bad)} of {len(rows)} benchmarks differ")

    def test_top_run_scorers(self):
        self._check(["player_runs_rank1", "player_runs_rank2", "player_runs_rank3", "infobox_runs"],
                    "mart_batter_phase", "runs")

    def test_top_wicket_takers(self):
        self._check(["player_wickets_rank1", "player_wickets_rank2", "player_wickets_rank3", "infobox_wickets"],
                    "mart_bowler_phase", "wickets")

    def test_champions(self):
        rows = self.b[self.b.metric == "champion"]
        if rows.empty:
            self.skipTest("no champion rows in scope")
        mc = T("core_match_context")
        teams = T("teams").set_index("team_id")
        fin = mc[mc.stage.astype(str).str.lower().eq("final")]
        win = {(r.competition_id, r.season_key): r.winner_id for r in fin.itertuples()}
        bad = []
        for r in rows.itertuples():
            w = win.get((r.competition_id, r.season_key))
            ok = w is not None and pd.notna(w) and (
                teams.canonical_team_id.get(int(w)) == teams.canonical_team_id.get(int(r.master_entity_id)))
            if not ok:
                bad.append((r.benchmark_id, r.competition, r.season_key, r.entity, w))
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
