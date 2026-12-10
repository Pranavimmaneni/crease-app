-- Crease · Phase 1 materialized views (docs/PRD.md, "Materialized views").
-- Run as the owner after the data load. Safe to run again: it drops and rebuilds the views.
--
-- Rules for every view:
--   * Store sums and counts, never averages, so any season range can be added up.
--   * Leave out super overs (innings.is_super_over).
--   * An unknown bowling style or batting hand goes to an 'Unknown' / 'U' bucket. Nothing is dropped.
--
-- Cricket rules used here (docs/CRICKET_RULES.md):
--   * Balls faced (batter) = wides = 0. No-balls count as balls faced.
--   * Batter dot = wides = 0 AND runs_batter = 0.
--   * Batter out = wickets.player_out_id (the non-striker can be out), except 'retired hurt' and 'retired not out'.
--   * Legal ball (bowler) = is_legal. Runs conceded = runs_batter + wides + noballs.
--   * Bowler dot = legal ball with 0 runs conceded. Bowler wicket = wickets.bowler_credited.
--
-- Note: keep this file free of semicolons inside comments. db/verify_duckdb.py splits it on them.

-- Bowling-group seed (docs/CRICKET_RULES.md, "Bowling groups"). The table is in schema_additions.sql.
-- Each style goes to a group by its primary (first) style. Players with no style are 'Unknown'.
INSERT INTO bowling_groups (style_id, bowling_group) VALUES
    (1,  'Left-arm pace'),        -- left-arm fast
    (2,  'Left-arm pace'),        -- left-arm fast-medium
    (3,  'Left-arm pace'),        -- left-arm fast-medium /slow left-arm orthodox
    (4,  'Left-arm pace'),        -- left-arm medium
    (5,  'Left-arm pace'),        -- left-arm medium /slow left-arm orthodox
    (6,  'Left-arm pace'),        -- left-arm medium /slow left-arm orthodox /left-arm wrist-spin
    (7,  'Left-arm pace'),        -- left-arm medium-fast
    (8,  'Left-arm wrist-spin'),  -- left-arm wrist-spin
    (9,  'Leg-spin'),             -- legbreak
    (10, 'Leg-spin'),             -- legbreak googly
    (11, 'Right-arm pace'),       -- right-arm fast
    (12, 'Right-arm pace'),       -- right-arm fast-medium
    (13, 'Right-arm pace'),       -- right-arm fast-medium /legbreak
    (14, 'Right-arm pace'),       -- right-arm fast-medium /legbreak googly
    (15, 'Right-arm pace'),       -- right-arm fast-medium /right-arm offbreak
    (16, 'Right-arm pace'),       -- right-arm medium
    (17, 'Right-arm pace'),       -- right-arm medium /legbreak
    (18, 'Right-arm pace'),       -- right-arm medium /right-arm offbreak
    (19, 'Right-arm pace'),       -- right-arm medium /right-arm offbreak /legbreak
    (20, 'Right-arm pace'),       -- right-arm medium-fast
    (21, 'Right-arm pace'),       -- right-arm medium-fast /legbreak
    (22, 'Right-arm pace'),       -- right-arm medium-fast /right-arm offbreak
    (23, 'Off-spin'),             -- right-arm offbreak
    (24, 'Off-spin'),             -- right-arm offbreak /legbreak
    (25, 'Off-spin'),             -- right-arm offbreak /legbreak googly
    (26, 'Off-spin'),             -- right-arm offbreak /slow left-arm orthodox
    (27, 'Left-arm orthodox'),    -- slow left-arm orthodox
    (28, 'Left-arm orthodox')     -- slow left-arm orthodox /left-arm wrist-spin
ON CONFLICT (style_id) DO UPDATE SET bowling_group = EXCLUDED.bowling_group;

DROP MATERIALIZED VIEW IF EXISTS mv_batter_phase;
DROP MATERIALIZED VIEW IF EXISTS mv_bowler_phase;
DROP MATERIALIZED VIEW IF EXISTS mv_pitch_map;
DROP MATERIALIZED VIEW IF EXISTS mv_batter_venue;
DROP MATERIALIZED VIEW IF EXISTS mv_venue_season;
DROP MATERIALIZED VIEW IF EXISTS mv_innings_totals;

-- 1. Batter by competition, season, phase and bowling group.
CREATE MATERIALIZED VIEW mv_batter_phase AS
SELECT batter_id, competition_id, season, phase, bowling_group,
       SUM(balls_faced)::int AS balls_faced,
       SUM(runs)::int        AS runs,
       SUM(outs)::int        AS outs,
       SUM(fours)::int       AS fours,
       SUM(sixes)::int       AS sixes,
       SUM(dots)::int        AS dots
FROM (
    -- Balls the batter faced
    SELECT d.batter_id, d.competition_id, d.season, d.phase,
           COALESCE(g.bowling_group, 'Unknown')       AS bowling_group,
           (d.wides = 0)::int                         AS balls_faced,
           d.runs_batter                              AS runs,
           0                                          AS outs,
           d.is_four::int                             AS fours,
           d.is_six::int                              AS sixes,
           (d.wides = 0 AND d.runs_batter = 0)::int   AS dots
    FROM deliveries d
    JOIN innings i ON i.innings_id = d.innings_id
    JOIN players bw ON bw.player_id = d.bowler_id
    LEFT JOIN bowling_groups g ON g.style_id = bw.style_id
    WHERE NOT i.is_super_over
    UNION ALL
    -- Times the batter was out (striker or non-striker)
    SELECT w.player_out_id, d.competition_id, d.season, d.phase,
           COALESCE(g.bowling_group, 'Unknown'),
           0, 0, 1, 0, 0, 0
    FROM wickets w
    JOIN deliveries d ON d.delivery_id = w.delivery_id
    JOIN innings i ON i.innings_id = d.innings_id
    JOIN players bw ON bw.player_id = d.bowler_id
    LEFT JOIN bowling_groups g ON g.style_id = bw.style_id
    WHERE NOT i.is_super_over
      AND w.kind NOT IN ('retired hurt', 'retired not out')
) x
GROUP BY batter_id, competition_id, season, phase, bowling_group;

CREATE UNIQUE INDEX ux_mv_batter_phase ON mv_batter_phase (batter_id, competition_id, season, phase, bowling_group);
CREATE INDEX ix_mv_batter_phase_comp ON mv_batter_phase (competition_id, season, phase);

-- 2. Bowler by competition, season, phase and batter hand ('R', 'L', 'U' = unknown).
CREATE MATERIALIZED VIEW mv_bowler_phase AS
SELECT d.bowler_id, d.competition_id, d.season, d.phase,
       COALESCE(bt.batting_hand, 'U')                                        AS batter_hand,
       SUM(d.is_legal::int)::int                                             AS legal_balls,
       SUM(d.runs_batter + d.wides + d.noballs)::int                         AS runs_conceded,
       SUM(COALESCE(wk.n, 0))::int                                           AS wickets,
       SUM((d.is_legal AND d.runs_batter + d.wides + d.noballs = 0)::int)::int AS dots
FROM deliveries d
JOIN innings i ON i.innings_id = d.innings_id
JOIN players bt ON bt.player_id = d.batter_id
LEFT JOIN (SELECT delivery_id, COUNT(*) AS n FROM wickets WHERE bowler_credited GROUP BY delivery_id) wk
       ON wk.delivery_id = d.delivery_id
WHERE NOT i.is_super_over
GROUP BY d.bowler_id, d.competition_id, d.season, d.phase, COALESCE(bt.batting_hand, 'U');

CREATE UNIQUE INDEX ux_mv_bowler_phase ON mv_bowler_phase (bowler_id, competition_id, season, phase, batter_hand);
CREATE INDEX ix_mv_bowler_phase_comp ON mv_bowler_phase (competition_id, season, phase);

-- 3. Pitch map: legal balls with both length and line known.
CREATE MATERIALIZED VIEW mv_pitch_map AS
SELECT d.bowler_id, d.competition_id, d.season, l.pitch_length, l.pitch_line,
       COUNT(*)::int                                 AS legal_balls,
       SUM(d.runs_batter + d.wides + d.noballs)::int AS runs_conceded,
       SUM(COALESCE(wk.n, 0))::int                   AS wickets
FROM deliveries d
JOIN innings i ON i.innings_id = d.innings_id
JOIN ball_locations l ON l.delivery_id = d.delivery_id
LEFT JOIN (SELECT delivery_id, COUNT(*) AS n FROM wickets WHERE bowler_credited GROUP BY delivery_id) wk
       ON wk.delivery_id = d.delivery_id
WHERE NOT i.is_super_over
  AND d.is_legal
  AND l.pitch_length IS NOT NULL
  AND l.pitch_line IS NOT NULL
GROUP BY d.bowler_id, d.competition_id, d.season, l.pitch_length, l.pitch_line;

CREATE UNIQUE INDEX ux_mv_pitch_map ON mv_pitch_map (bowler_id, competition_id, season, pitch_length, pitch_line);

-- 4. Batter by venue, competition and season.
CREATE MATERIALIZED VIEW mv_batter_venue AS
SELECT batter_id, venue_id, competition_id, season,
       SUM(balls_faced)::int AS balls_faced,
       SUM(runs)::int        AS runs,
       SUM(outs)::int        AS outs
FROM (
    SELECT d.batter_id, d.venue_id, d.competition_id, d.season,
           (d.wides = 0)::int AS balls_faced, d.runs_batter AS runs, 0 AS outs
    FROM deliveries d
    JOIN innings i ON i.innings_id = d.innings_id
    WHERE NOT i.is_super_over
    UNION ALL
    SELECT w.player_out_id, d.venue_id, d.competition_id, d.season, 0, 0, 1
    FROM wickets w
    JOIN deliveries d ON d.delivery_id = w.delivery_id
    JOIN innings i ON i.innings_id = d.innings_id
    WHERE NOT i.is_super_over
      AND w.kind NOT IN ('retired hurt', 'retired not out')
) x
GROUP BY batter_id, venue_id, competition_id, season;

CREATE UNIQUE INDEX ux_mv_batter_venue ON mv_batter_venue (batter_id, venue_id, competition_id, season);
CREATE INDEX ix_mv_batter_venue_venue ON mv_batter_venue (venue_id, competition_id, season);

-- 5. Venue by competition and season.
--   results          = matches won by a side (no ties, no results). Chase win % = chase_wins / results.
--   first_inns_*     = first innings of matches with a result or tie and no rain method (D/L, VJD).
--   *_wickets        = bowler-credited wickets by the bowler's style. Unknown style is its own column.
CREATE MATERIALIZED VIEW mv_venue_season AS
WITH first_inns AS (
    SELECT i.match_id, SUM(d.runs_total) AS runs
    FROM innings i
    JOIN deliveries d ON d.innings_id = i.innings_id
    WHERE i.innings_no = 1 AND NOT i.is_super_over
    GROUP BY i.match_id
),
style_wickets AS (
    SELECT d.match_id,
           SUM((s.pace_or_spin = 'pace')::int) AS pace,
           SUM((s.pace_or_spin = 'spin')::int) AS spin,
           SUM((s.style_id IS NULL)::int)      AS unknown
    FROM wickets w
    JOIN deliveries d ON d.delivery_id = w.delivery_id
    JOIN innings i ON i.innings_id = d.innings_id
    JOIN players bw ON bw.player_id = d.bowler_id
    LEFT JOIN bowling_styles s ON s.style_id = bw.style_id
    WHERE w.bowler_credited AND NOT i.is_super_over
    GROUP BY d.match_id
)
SELECT m.venue_id, m.competition_id, m.season,
       COUNT(*)::int                                                       AS matches,
       SUM((m.result = 'win')::int)::int                                   AS results,
       SUM((m.result = 'win' AND m.winner_id = i2.batting_team_id)::int)::int AS chase_wins,
       SUM(CASE WHEN m.result <> 'no result' AND m.method IS NULL THEN f.runs ELSE 0 END)::int AS first_inns_runs,
       SUM((m.result <> 'no result' AND m.method IS NULL AND f.runs IS NOT NULL)::int)::int    AS first_inns_count,
       SUM(COALESCE(sw.pace, 0))::int                                      AS pace_wickets,
       SUM(COALESCE(sw.spin, 0))::int                                      AS spin_wickets,
       SUM(COALESCE(sw.unknown, 0))::int                                   AS unknown_style_wickets
FROM matches m
LEFT JOIN innings i2 ON i2.match_id = m.match_id AND i2.innings_no = 2 AND NOT i2.is_super_over
LEFT JOIN first_inns f ON f.match_id = m.match_id
LEFT JOIN style_wickets sw ON sw.match_id = m.match_id
GROUP BY m.venue_id, m.competition_id, m.season;

CREATE UNIQUE INDEX ux_mv_venue_season ON mv_venue_season (venue_id, competition_id, season);

-- 6. One row per innings (super overs left out).
--   won          = the batting side won the match.
--   has_result   = the match was won by a side (not a tie or no result).
--   rain_method  = the result used D/L or VJD.
--   wickets      = dismissals, except 'retired hurt' and 'retired not out'.
--   runs_pN / balls_pN = runs (all extras included) and legal balls in phase N.
CREATE MATERIALIZED VIEW mv_innings_totals AS
SELECT i.innings_id, i.match_id, m.competition_id, m.season, m.venue_id, i.innings_no, i.batting_team_id,
       COALESCE(m.winner_id = i.batting_team_id, false)                         AS won,
       (m.result = 'win')                                                       AS has_result,
       (m.method IS NOT NULL)                                                   AS rain_method,
       SUM(d.runs_total)::int                                                   AS runs,
       SUM(COALESCE(wk.n, 0))::int                                              AS wickets,
       SUM(d.is_legal::int)::int                                                AS legal_balls,
       SUM(CASE WHEN d.phase = 1 THEN d.runs_total ELSE 0 END)::int             AS runs_p1,
       SUM((d.phase = 1 AND d.is_legal)::int)::int                              AS balls_p1,
       SUM(CASE WHEN d.phase = 2 THEN d.runs_total ELSE 0 END)::int             AS runs_p2,
       SUM((d.phase = 2 AND d.is_legal)::int)::int                              AS balls_p2,
       SUM(CASE WHEN d.phase = 3 THEN d.runs_total ELSE 0 END)::int             AS runs_p3,
       SUM((d.phase = 3 AND d.is_legal)::int)::int                              AS balls_p3
FROM innings i
JOIN matches m ON m.match_id = i.match_id
JOIN deliveries d ON d.innings_id = i.innings_id
LEFT JOIN (SELECT delivery_id, COUNT(*) AS n FROM wickets
           WHERE kind NOT IN ('retired hurt', 'retired not out') GROUP BY delivery_id) wk
       ON wk.delivery_id = d.delivery_id
WHERE NOT i.is_super_over
GROUP BY i.innings_id, i.match_id, m.competition_id, m.season, m.venue_id, i.innings_no, i.batting_team_id,
         m.winner_id, m.result, m.method;

CREATE UNIQUE INDEX ux_mv_innings_totals ON mv_innings_totals (innings_id);
CREATE INDEX ix_mv_innings_totals_venue ON mv_innings_totals (venue_id, competition_id, season);
CREATE INDEX ix_mv_innings_totals_comp ON mv_innings_totals (competition_id, season);

-- Ask runs its SQL as ask_reader. It may read the views, not the app tables.
GRANT SELECT ON mv_batter_phase, mv_bowler_phase, mv_pitch_map, mv_batter_venue, mv_venue_season, mv_innings_totals
      TO ask_reader;

ANALYZE mv_batter_phase;
ANALYZE mv_bowler_phase;
ANALYZE mv_pitch_map;
ANALYZE mv_batter_venue;
ANALYZE mv_venue_season;
ANALYZE mv_innings_totals;
