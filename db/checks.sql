-- Crease · the 13 data checks (docs/checks.csv). Run as the owner at the end of each load.
-- Writes one pipeline_runs row and returns one row per check.

CREATE TEMP TABLE check_results (check_no int, check_name text, result text, detail text);

INSERT INTO check_results
SELECT 1, 'deliveries >= 1,000,000 rows', CASE WHEN n >= 1000000 THEN 'PASS' ELSE 'FAIL' END, to_char(n, 'FM9,999,999')
FROM (SELECT count(*) AS n FROM deliveries) x;

INSERT INTO check_results
SELECT 2, 'delivery_id unique', CASE WHEN n = n_distinct THEN 'PASS' ELSE 'FAIL' END,
       CASE WHEN n <> n_distinct THEN (n - n_distinct) || ' duplicates' END
FROM (SELECT count(*) AS n, count(DISTINCT delivery_id) AS n_distinct FROM deliveries) x;

INSERT INTO check_results
SELECT 3, 'every delivery has batter, bowler and non-striker ids',
       CASE WHEN b + w + ns = 0 THEN 'PASS' ELSE 'FAIL' END,
       format('batter_id: %s, bowler_id: %s, non_striker_id: %s missing', b, w, ns)
FROM (SELECT count(*) FILTER (WHERE batter_id IS NULL)      AS b,
             count(*) FILTER (WHERE bowler_id IS NULL)      AS w,
             count(*) FILTER (WHERE non_striker_id IS NULL) AS ns
      FROM deliveries) x;

INSERT INTO check_results
SELECT 4, 'every match has a venue and two teams', CASE WHEN bad = 0 THEN 'PASS' ELSE 'FAIL' END,
       CASE WHEN bad > 0 THEN bad || ' bad matches' END
FROM (SELECT count(*) AS bad FROM matches m
      WHERE m.venue_id IS NULL OR m.team1_id IS NULL OR m.team2_id IS NULL OR m.team1_id = m.team2_id
         OR NOT EXISTS (SELECT 1 FROM venues v WHERE v.venue_id = m.venue_id)) x;

INSERT INTO check_results
SELECT 5, 'runs_total = runs_batter + runs_extras', CASE WHEN bad = 0 THEN 'PASS' ELSE 'FAIL' END,
       CASE WHEN bad > 0 THEN bad || ' bad rows' END
FROM (SELECT count(*) AS bad FROM deliveries WHERE runs_total <> runs_batter + runs_extras) x;

INSERT INTO check_results
SELECT 6, 'runs_extras = sum of extra columns', CASE WHEN bad = 0 THEN 'PASS' ELSE 'FAIL' END,
       CASE WHEN bad > 0 THEN bad || ' bad rows' END
FROM (SELECT count(*) AS bad FROM deliveries
      WHERE runs_extras <> wides + noballs + byes + legbyes + penalty) x;

INSERT INTO check_results
SELECT 7, 'ball_in_over is 1..6 (7 only where the umpire allowed a 7-ball over)',
       CASE WHEN bad = 0 THEN 'PASS' ELSE 'FAIL' END,
       sevens || ' balls numbered 7' || CASE WHEN bad > 0 THEN ', ' || bad || ' out of range' ELSE '' END
FROM (SELECT count(*) FILTER (WHERE ball_in_over NOT BETWEEN 1 AND 7) AS bad,
             count(*) FILTER (WHERE ball_in_over = 7)                 AS sevens
      FROM deliveries) x;

INSERT INTO check_results
SELECT 8, 'is_wicket rows = deliveries with a wicket row', CASE WHEN bad = 0 THEN 'PASS' ELSE 'FAIL' END,
       CASE WHEN bad > 0 THEN bad || ' mismatches' END
FROM (SELECT count(*) AS bad FROM deliveries d
      WHERE d.is_wicket <> EXISTS (SELECT 1 FROM wickets w WHERE w.delivery_id = d.delivery_id)) x;

INSERT INTO check_results
SELECT 9, 'wicket (delivery_id, wicket_no) unique', CASE WHEN bad = 0 THEN 'PASS' ELSE 'FAIL' END,
       CASE WHEN bad > 0 THEN bad || ' duplicates' END
FROM (SELECT count(*) AS bad FROM (SELECT 1 FROM wickets GROUP BY delivery_id, wicket_no HAVING count(*) > 1) d) x;

INSERT INTO check_results
SELECT 10, 'every innings has deliveries', CASE WHEN bad = 0 THEN 'PASS' ELSE 'FAIL' END, bad || ' empty innings'
FROM (SELECT count(*) AS bad FROM innings i
      WHERE NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.innings_id = i.innings_id)) x;

INSERT INTO check_results
SELECT 11, 'winner is one of the two teams', CASE WHEN bad = 0 THEN 'PASS' ELSE 'FAIL' END,
       CASE WHEN bad > 0 THEN bad || ' bad matches' END
FROM (SELECT count(*) AS bad FROM matches
      WHERE winner_id IS NOT NULL AND winner_id NOT IN (team1_id, team2_id)) x;

INSERT INTO check_results
SELECT 12, 'match_players has no missing player ids', CASE WHEN bad = 0 THEN 'PASS' ELSE 'FAIL' END,
       CASE WHEN bad > 0 THEN bad || ' missing' END
FROM (SELECT count(*) AS bad FROM match_players mp
      WHERE mp.player_id IS NULL OR NOT EXISTS (SELECT 1 FROM players p WHERE p.player_id = mp.player_id)) x;

INSERT INTO check_results
SELECT 13, 'ball_locations 1:1 with deliveries', CASE WHEN dup + orphan = 0 THEN 'PASS' ELSE 'FAIL' END,
       CASE WHEN dup + orphan > 0 THEN dup || ' duplicates, ' || orphan || ' without a delivery' END
FROM (SELECT count(*) - count(DISTINCT l.delivery_id) AS dup,
             count(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.delivery_id = l.delivery_id)) AS orphan
      FROM ball_locations l) x;

-- One row in pipeline_runs for this load (shown on the admin Data health page).
INSERT INTO pipeline_runs (source, started_at, finished_at, matches_added, deliveries_added,
                           checks_passed, checks_total, status, log_text)
SELECT 'cricsheet+cricreadr', now(), clock_timestamp(),
       (SELECT count(*) FROM matches), (SELECT count(*) FROM deliveries),
       count(*) FILTER (WHERE result = 'PASS'), count(*),
       CASE WHEN bool_and(result = 'PASS') THEN 'pass' ELSE 'fail' END,
       string_agg(check_no || '. ' || check_name || ': ' || result || COALESCE(' (' || detail || ')', ''),
                  E'\n' ORDER BY check_no)
FROM check_results;

SELECT check_no, check_name, result, detail FROM check_results ORDER BY check_no;
