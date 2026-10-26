-- Load the master CSV files with psql: psql "$DATABASE_URL_ADMIN" -f db/load.sql (run from the crease-app folder).
-- No psql? db/load.py reads the table order and paths from this file and loads them with psycopg COPY.
\set ON_ERROR_STOP on
BEGIN;
\copy competitions FROM '../crease-data/master/csv/competitions.csv' WITH (FORMAT csv, HEADER true)
\copy teams FROM '../crease-data/master/csv/teams.csv' WITH (FORMAT csv, HEADER true)
\copy venues FROM '../crease-data/master/csv/venues.csv' WITH (FORMAT csv, HEADER true)
\copy venue_aliases FROM '../crease-data/master/csv/venue_aliases.csv' WITH (FORMAT csv, HEADER true)
\copy bowling_styles FROM '../crease-data/master/csv/bowling_styles.csv' WITH (FORMAT csv, HEADER true)
\copy players FROM '../crease-data/master/csv/players.csv' WITH (FORMAT csv, HEADER true)
\copy matches FROM '../crease-data/master/csv/matches.csv' WITH (FORMAT csv, HEADER true)
\copy match_players FROM '../crease-data/master/csv/match_players.csv' WITH (FORMAT csv, HEADER true)
\copy innings FROM '../crease-data/master/csv/innings.csv' WITH (FORMAT csv, HEADER true)
\copy deliveries FROM '../crease-data/master/csv/deliveries.csv' WITH (FORMAT csv, HEADER true)
\copy wickets FROM '../crease-data/master/csv/wickets.csv' WITH (FORMAT csv, HEADER true)
\copy ball_locations FROM '../crease-data/master/csv/ball_locations.csv' WITH (FORMAT csv, HEADER true)
\copy commentary FROM '../crease-data/master/csv/commentary.csv' WITH (FORMAT csv, HEADER true)
COMMIT;
ANALYZE;
