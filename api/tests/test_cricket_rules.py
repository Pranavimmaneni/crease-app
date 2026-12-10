"""Cricket rules from docs/CRICKET_RULES.md. Each test finds a real example in the data, then checks the API
against an independent SQL count on the raw tables. No numbers are typed in by hand.
"""
from tests.conftest import IPL_2021_24, needs_db, one

pytestmark = needs_db

NOT_SUPER = "JOIN innings i ON i.innings_id = d.innings_id AND NOT i.is_super_over"


def batting(client, pid, **params):
    return client.get(f"/api/players/{pid}/batting", params=params).json()


def bowling(client, pid, **params):
    return client.get(f"/api/players/{pid}/bowling", params=params).json()


def test_super_overs_left_out(client, db):
    # The batter with the most super-over runs.
    pid = one(db, """SELECT d.batter_id FROM deliveries d JOIN innings i ON i.innings_id = d.innings_id
                     WHERE i.is_super_over GROUP BY d.batter_id ORDER BY SUM(d.runs_batter) DESC LIMIT 1""")
    without = one(db, f"SELECT SUM(d.runs_batter) FROM deliveries d {NOT_SUPER} WHERE d.batter_id = %(p)s", {"p": pid})
    with_all = one(db, "SELECT SUM(runs_batter) FROM deliveries WHERE batter_id = %(p)s", {"p": pid})
    assert with_all > without
    assert batting(client, pid)["summary"]["runs"] == without


def test_no_balls_count_as_balls_faced(client, db):
    # The batter who faced the most no-balls.
    pid = one(db, "SELECT batter_id FROM deliveries WHERE noballs > 0 GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1")
    faced = one(db, f"SELECT COUNT(*) FROM deliveries d {NOT_SUPER} WHERE d.batter_id = %(p)s AND d.wides = 0",
                {"p": pid})
    legal = one(db, f"SELECT COUNT(*) FROM deliveries d {NOT_SUPER} WHERE d.batter_id = %(p)s AND d.is_legal",
                {"p": pid})
    assert faced > legal
    s = batting(client, pid)["summary"]
    assert s["balls"] == faced
    assert s["strike_rate"] == round(s["runs"] * 100 / faced + 1e-9, 1)


def test_non_striker_dismissals_count_as_outs(client, db):
    # The player most often out as the non-striker.
    pid = one(db, """SELECT w.player_out_id FROM wickets w JOIN deliveries d ON d.delivery_id = w.delivery_id
                     WHERE w.player_out_id = d.non_striker_id GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1""")
    outs = one(db, f"""SELECT COUNT(*) FROM wickets w JOIN deliveries d ON d.delivery_id = w.delivery_id {NOT_SUPER}
                       WHERE w.player_out_id = %(p)s AND w.kind NOT IN ('retired hurt', 'retired not out')""",
               {"p": pid})
    as_striker = one(db, f"""SELECT COUNT(*) FROM wickets w JOIN deliveries d ON d.delivery_id = w.delivery_id
                             {NOT_SUPER} WHERE w.player_out_id = %(p)s AND d.batter_id = %(p)s
                             AND w.kind NOT IN ('retired hurt', 'retired not out')""", {"p": pid})
    assert outs > as_striker
    assert batting(client, pid)["summary"]["outs"] == outs


def test_retired_hurt_is_not_an_out(client, db):
    pid = one(db, "SELECT player_out_id FROM wickets WHERE kind = 'retired hurt' GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1")
    all_rows = one(db, f"""SELECT COUNT(*) FROM wickets w JOIN deliveries d ON d.delivery_id = w.delivery_id
                           {NOT_SUPER} WHERE w.player_out_id = %(p)s""", {"p": pid})
    real_outs = one(db, f"""SELECT COUNT(*) FROM wickets w JOIN deliveries d ON d.delivery_id = w.delivery_id
                            {NOT_SUPER} WHERE w.player_out_id = %(p)s
                            AND w.kind NOT IN ('retired hurt', 'retired not out')""", {"p": pid})
    assert all_rows > real_outs
    assert batting(client, pid)["summary"]["outs"] == real_outs


def test_average_is_none_without_outs(client, db):
    # A batter who has faced balls but was never out.
    pid = one(db, """SELECT batter_id FROM mv_batter_phase GROUP BY batter_id
                     HAVING SUM(outs) = 0 AND SUM(balls_faced) > 0 ORDER BY SUM(balls_faced) DESC LIMIT 1""")
    s = batting(client, pid)["summary"]
    assert s["outs"] == 0 and s["balls"] > 0
    assert s["average"] is None


def test_bowler_runs_leave_out_byes_and_leg_byes(client, db):
    pid = 1238  # Jasprit Bumrah
    conceded = one(db, f"""SELECT SUM(d.runs_batter + d.wides + d.noballs) FROM deliveries d {NOT_SUPER}
                           WHERE d.bowler_id = %(p)s""", {"p": pid})
    all_runs = one(db, f"SELECT SUM(d.runs_total) FROM deliveries d {NOT_SUPER} WHERE d.bowler_id = %(p)s", {"p": pid})
    legal = one(db, f"SELECT COUNT(*) FROM deliveries d {NOT_SUPER} WHERE d.bowler_id = %(p)s AND d.is_legal",
                {"p": pid})
    assert all_runs > conceded
    s = bowling(client, pid)["summary"]
    assert (s["runs"], s["balls"]) == (conceded, legal)


def test_bowler_wickets_are_bowler_credited(client, db):
    # The bowler with the most run-outs off his bowling.
    pid = one(db, """SELECT d.bowler_id FROM wickets w JOIN deliveries d ON d.delivery_id = w.delivery_id
                     WHERE NOT w.bowler_credited GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1""")
    credited = one(db, f"""SELECT COUNT(*) FROM wickets w JOIN deliveries d ON d.delivery_id = w.delivery_id
                           {NOT_SUPER} WHERE d.bowler_id = %(p)s AND w.bowler_credited""", {"p": pid})
    all_rows = one(db, f"""SELECT COUNT(*) FROM wickets w JOIN deliveries d ON d.delivery_id = w.delivery_id
                           {NOT_SUPER} WHERE d.bowler_id = %(p)s""", {"p": pid})
    assert all_rows > credited
    assert bowling(client, pid)["summary"]["wickets"] == credited


def test_bowler_dot_is_legal_ball_with_no_runs_conceded(client, db):
    pid = 1238
    dots = one(db, f"""SELECT COUNT(*) FROM deliveries d {NOT_SUPER} WHERE d.bowler_id = %(p)s AND d.is_legal
                       AND d.runs_batter + d.wides + d.noballs = 0""", {"p": pid})
    assert bowling(client, pid)["summary"]["dots"] == dots


def test_phases_follow_overs(client, db):
    # Phase 1 = overs 1-6 (over_no 0-5), 2 = overs 7-15, 3 = overs 16-20.
    wrong = one(db, """SELECT COUNT(*) FROM deliveries WHERE phase <> CASE WHEN over_no < 6 THEN 1
                       WHEN over_no < 15 THEN 2 ELSE 3 END""")
    assert wrong == 0
    b = batting(client, 669, **IPL_2021_24)
    assert sum(p["balls"] for p in b["by_phase"]) == b["summary"]["balls"]
    assert sum(p["runs"] for p in b["by_phase"]) == b["summary"]["runs"]


def test_weakest_group_needs_60_balls_and_a_known_style(client):
    b = batting(client, 3374, **IPL_2021_24)
    weakest = b["weakest_group"]
    eligible = [g for g in b["by_group"] if g["bowling_group"] != "Unknown" and g["balls"] >= 60]
    assert weakest["balls"] >= 60 and weakest["bowling_group"] != "Unknown"
    assert weakest["strike_rate"] == min(g["strike_rate"] for g in eligible)


def test_unknown_bowling_style_is_kept(client, db):
    # Balls against bowlers with no style land in 'Unknown', so groups add up to the total.
    b = batting(client, 3374)
    assert sum(g["balls"] for g in b["by_group"]) == b["summary"]["balls"]
    unknown = one(db, f"""SELECT COUNT(*) FROM deliveries d {NOT_SUPER} JOIN players bw ON bw.player_id = d.bowler_id
                          WHERE d.batter_id = 3374 AND d.wides = 0 AND bw.style_id IS NULL""")
    assert next(g for g in b["by_group"] if g["bowling_group"] == "Unknown")["balls"] == unknown


def test_low_sample_flags(client):
    m = client.get("/api/matchups/3374", params=IPL_2021_24).json()
    assert all(c["low_sample"] == (c["balls"] < 30) for c in m["grid"])
    assert m["weakest_cell"]["balls"] >= 30
    pm = client.get("/api/players/1238/bowling/pitch-map", params=IPL_2021_24).json()
    assert all(c["low_sample"] == (c["balls"] < 15) for c in pm["cells"])


def test_pitch_map_counts_legal_balls_with_location(client, db):
    located = one(db, f"""SELECT COUNT(*) FROM deliveries d {NOT_SUPER}
                          JOIN ball_locations l ON l.delivery_id = d.delivery_id
                          WHERE d.bowler_id = 1238 AND d.is_legal AND d.competition_id = 2
                          AND d.season BETWEEN 2021 AND 2024
                          AND l.pitch_length IS NOT NULL AND l.pitch_line IS NOT NULL""")
    pm = client.get("/api/players/1238/bowling/pitch-map", params=IPL_2021_24).json()
    assert pm["balls_with_location"] == located == sum(c["balls"] for c in pm["cells"])
    view = one(db, """SELECT SUM(legal_balls) FROM mv_pitch_map WHERE bowler_id = 1238 AND competition_id = 2
                      AND season BETWEEN 2021 AND 2024""")
    assert located == view


def test_pitch_map_is_empty_for_smat(client, db):
    # SMAT has no location data: the API returns 0 balls, never made-up cells.
    pid = one(db, """SELECT bowler_id FROM mv_bowler_phase WHERE competition_id = 3
                     GROUP BY 1 ORDER BY SUM(legal_balls) DESC LIMIT 1""")
    pm = client.get(f"/api/players/{pid}/bowling/pitch-map", params={"comp": "SMAT"}).json()
    assert pm["balls_with_location"] == 0
    assert all(c["balls"] == 0 and c["economy"] is None for c in pm["cells"])
    wagon = client.get(f"/api/players/{pid}/batting/wagon", params={"comp": "SMAT"}).json()
    assert wagon["balls_with_location"] == 0 and wagon["fours"] == [] and wagon["sixes"] == []


def test_chase_win_percent_uses_matches_with_a_result(client, db):
    # The venue with the most ties and no results.
    vid = one(db, "SELECT venue_id FROM matches WHERE result <> 'win' GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1")
    results = one(db, "SELECT COUNT(*) FROM matches WHERE venue_id = %(v)s AND result = 'win'", {"v": vid})
    matches = one(db, "SELECT COUNT(*) FROM matches WHERE venue_id = %(v)s", {"v": vid})
    chase_wins = one(db, """SELECT COUNT(*) FROM matches m JOIN innings i ON i.match_id = m.match_id
                            AND i.innings_no = 2 WHERE m.venue_id = %(v)s AND m.result = 'win'
                            AND m.winner_id = i.batting_team_id""", {"v": vid})
    h = client.get(f"/api/venues/{vid}").json()["headline"]
    assert matches > results
    assert (h["matches"], h["results"], h["chase_wins"]) == (matches, results, chase_wins)
    assert h["chase_win_percent"] == round(chase_wins * 100 / results + 1e-9, 1)


def test_first_innings_average_leaves_out_rain_and_no_result(client, db):
    # The venue with the most D/L matches.
    vid = one(db, "SELECT venue_id FROM matches WHERE method = 'D/L' GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1")
    row = db.execute(f"""SELECT SUM(d.runs_total) AS runs, COUNT(DISTINCT m.match_id) AS n
                         FROM matches m JOIN innings i ON i.match_id = m.match_id AND i.innings_no = 1
                         JOIN deliveries d ON d.innings_id = i.innings_id
                         WHERE m.venue_id = %(v)s AND m.result <> 'no result' AND m.method IS NULL""",
                     {"v": vid}).fetchone()
    h = client.get(f"/api/venues/{vid}").json()["headline"]
    assert (h["first_inns_runs"], h["first_inns_count"]) == (row["runs"], row["n"])


def test_head_to_head_counts_bowler_credited_outs(client, db):
    h2h = client.get("/api/matchups/3374", params=IPL_2021_24).json()["head_to_head"]
    top = h2h[0]
    outs = one(db, f"""SELECT COUNT(*) FROM wickets w JOIN deliveries d ON d.delivery_id = w.delivery_id
                       {NOT_SUPER} WHERE d.batter_id = 3374 AND d.bowler_id = %(b)s AND w.bowler_credited
                       AND w.player_out_id = 3374 AND d.competition_id = 2 AND d.season BETWEEN 2021 AND 2024""",
               {"b": top["player_id"]})
    assert top["outs"] == outs
    assert [r["balls"] for r in h2h] == sorted((r["balls"] for r in h2h), reverse=True)


def test_same_name_players_are_told_apart(client, db):
    pids = {r["player_id"] for r in db.execute("SELECT player_id FROM players WHERE full_name = 'Rohit Sharma'")}
    assert len(pids) == 2
    found = [p for p in client.get("/api/search", params={"q": "Rohit Sharma"}).json()["players"]
             if p["player_id"] in pids]
    assert {p["player_id"] for p in found} == pids
    assert all(p["has_namesake"] for p in found)
    assert len({(p["main_team"], p["first_season"], p["last_season"]) for p in found}) == 2


def test_nickname_search(client):
    players = client.get("/api/search", params={"q": "SKY"}).json()["players"]
    assert players[0]["player_id"] == 669 and players[0]["alias"] == "SKY"
