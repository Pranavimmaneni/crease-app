# Cricket rules used in Crease

The SQL, the API and the tests all use these rules. The counts in brackets are from the midterm load
(5,282 matches); the warehouse (8,887 matches) uses the same rules.

## Counting

- **Super overs:** left out of all stats (`is_super_over`; 478 balls in the midterm load, 703 in the warehouse).
- **Phases:** 1 = overs 1 to 6 (powerplay), 2 = overs 7 to 15 (middle), 3 = overs 16 to 20 (death). Use the `phase` column.
- **Balls faced (batter):** deliveries with `wides = 0`. A no-ball counts as a ball faced.
- **Strike rate:** runs_batter x 100 / balls faced.
- **Legal balls (bowler):** `is_legal` (no wide, no no-ball).
- **Runs conceded:** runs_batter + wides + noballs. Byes and leg-byes do not count.
- **Economy:** runs conceded x 6 / legal balls.
- **Dot ball:** batter: `wides = 0 AND runs_batter = 0`. Bowler: a legal ball with 0 runs conceded.
- **Batter outs:** join `wickets.player_out_id`, not the striker (the non-striker can be out). "Retired hurt" and
  "retired not out" are not outs.
- **Bowler wickets:** `wickets.bowler_credited = true`.
- **Batting average:** runs / outs. With 0 outs the app shows a dash. **Bowling average:** runs conceded / wickets.

## Bowling groups

Used for matchups and the "weakest group": right-arm pace, left-arm pace, off-spin, leg-spin, left-arm orthodox,
left-arm wrist-spin, Unknown. The `bowling_groups` seed table maps each row of `bowling_styles` to one group.

- **Weakest group:** the lowest strike rate among the known groups with at least 60 balls.

## Venues

- **Chase win %:** chasing wins / matches with a result (no ties, no no-results).
- **First-innings average:** leaves out D/L and no-result matches.

## Low sample

- The heat grid and the tables warn under 30 balls.
- Pitch-map dots are dashed under 15 balls.

## Location data

- The pitch map counts legal balls. It uses `ball_locations.pitch_length` and `pitch_line`.
- The wagon wheel uses `wagon_x` and `wagon_y`.
- Coverage is not complete (55% of balls in the warehouse; SMAT has none). The app always shows
  "from N balls with location data", and an empty state at 0.

## Players

- Players with the same full name exist. Always use `player_id`.
