-- Crease · Phase 1 schema (13 cricket tables + 5 app tables) · PostgreSQL 18
-- Built from the master datasets (22 Oct 2026). Tested: schema + load on PostgreSQL 16 and 18 (Neon runs 18).
CREATE EXTENSION IF NOT EXISTS pg_trgm;   -- fuzzy player-name search

-- Load order: competitions, teams, venues, venue_aliases, bowling_styles, players, matches,
--             match_players, innings, deliveries, wickets, ball_locations, commentary.

CREATE TABLE competitions (
    competition_id   smallint PRIMARY KEY,
    short_name       text NOT NULL UNIQUE,
    name             text NOT NULL,
    grp              text NOT NULL CHECK (grp IN ('international', 'india', 'overseas')),
    home_country     text,
    governing_body   text,
    is_international boolean NOT NULL
);

CREATE TABLE teams (
    team_id             integer PRIMARY KEY,
    name                text NOT NULL UNIQUE,
    is_international    boolean NOT NULL,
    member_status       text CHECK (member_status IN ('Full', 'Associate')),
    home_country        text,
    canonical_team_id   integer NOT NULL REFERENCES teams (team_id),   -- renamed franchises point to the current name
    main_competition_id smallint NOT NULL REFERENCES competitions (competition_id),
    CHECK (is_international = (member_status IS NOT NULL))
);

CREATE TABLE venues (
    venue_id   integer PRIMARY KEY,
    name       text NOT NULL,
    city       text,
    country    text,
    latitude   numeric(8,4),
    longitude  numeric(8,4),
    geo_source text,
    UNIQUE (name, city)
);

CREATE TABLE venue_aliases (
    alias    text PRIMARY KEY,                       -- the exact venue string in the source file
    venue_id integer NOT NULL REFERENCES venues (venue_id)
);

CREATE TABLE bowling_styles (
    style_id      smallint PRIMARY KEY,
    name          text NOT NULL UNIQUE,
    primary_style text NOT NULL,
    arm           text NOT NULL CHECK (arm IN ('left', 'right')),
    pace_or_spin  text NOT NULL CHECK (pace_or_spin IN ('pace', 'spin'))
);

CREATE TABLE players (
    player_id      integer PRIMARY KEY,
    scorecard_name text NOT NULL,                    -- name as on the Cricsheet scorecard, e.g. 'V Kohli'
    full_name      text,
    unique_name    text,
    cricsheet_key  text NOT NULL UNIQUE,
    cricinfo_id    integer UNIQUE,
    batting_hand   char(1) CHECK (batting_hand IN ('R', 'L')),
    style_id       smallint REFERENCES bowling_styles (style_id)
);

CREATE TABLE matches (
    match_id             integer PRIMARY KEY,
    competition_id       smallint NOT NULL REFERENCES competitions (competition_id),
    season               smallint NOT NULL,          -- year in which the season starts
    season_label         text NOT NULL,              -- label from the source, e.g. '2023/24'
    match_date           date NOT NULL,
    venue_id             integer NOT NULL REFERENCES venues (venue_id),
    team1_id             integer NOT NULL REFERENCES teams (team_id),
    team2_id             integer NOT NULL REFERENCES teams (team_id),
    toss_winner_id       integer REFERENCES teams (team_id),
    toss_decision        text CHECK (toss_decision IN ('bat', 'field')),
    result               text CHECK (result IN ('win', 'tie', 'no result')),
    winner_id            integer REFERENCES teams (team_id),
    win_by_runs          smallint,
    win_by_wickets       smallint,
    method               text,                       -- 'D/L', 'VJD', 'Awarded', ...
    super_over_winner_id integer REFERENCES teams (team_id),
    player_of_match_id   integer REFERENCES players (player_id),
    event_name           text,
    stage                text,
    match_number         smallint,
    t20i_type            text CHECK (t20i_type IN ('FF', 'FA')),   -- T20Is only: Full vs Full, Full vs Associate
    overs                smallint NOT NULL,
    source               text NOT NULL,
    source_match_id      text NOT NULL,
    cricinfo_match_id    bigint UNIQUE,
    in_cricreadr         boolean NOT NULL,
    has_ball_locations   boolean NOT NULL,
    UNIQUE (source, source_match_id),
    CHECK (team1_id <> team2_id),
    CHECK (winner_id IS NULL OR winner_id IN (team1_id, team2_id))
);

CREATE TABLE match_players (
    match_id   integer NOT NULL REFERENCES matches (match_id),
    player_id  integer NOT NULL REFERENCES players (player_id),
    team_id    integer NOT NULL REFERENCES teams (team_id),
    list_order smallint NOT NULL,
    PRIMARY KEY (match_id, player_id)
);

CREATE TABLE innings (
    innings_id      integer PRIMARY KEY,
    match_id        integer NOT NULL REFERENCES matches (match_id),
    innings_no      smallint NOT NULL,
    batting_team_id integer NOT NULL REFERENCES teams (team_id),
    bowling_team_id integer NOT NULL REFERENCES teams (team_id),
    is_super_over   boolean NOT NULL,
    target_runs     smallint,
    target_overs    numeric(4,1),
    UNIQUE (match_id, innings_no)
);

-- Primary table. match_id, competition_id, season and venue_id are copied from matches (design decision D1)
-- so that most Ask questions need no join.
CREATE TABLE deliveries (
    delivery_id    bigint PRIMARY KEY,
    innings_id     integer NOT NULL REFERENCES innings (innings_id),
    match_id       integer NOT NULL REFERENCES matches (match_id),
    competition_id smallint NOT NULL REFERENCES competitions (competition_id),
    season         smallint NOT NULL,
    venue_id       integer NOT NULL REFERENCES venues (venue_id),
    over_no        smallint NOT NULL CHECK (over_no >= 0),            -- 0-based, as in '19.4'
    ball_in_over   smallint NOT NULL CHECK (ball_in_over BETWEEN 1 AND 7),
    ball_seq       smallint NOT NULL CHECK (ball_seq >= 1),            -- order in the over, extras included
    phase          smallint NOT NULL CHECK (phase IN (1, 2, 3)),      -- 1 powerplay (overs 1-6), 2 middle (7-15), 3 death (16-20)
    batter_id      integer NOT NULL REFERENCES players (player_id),
    bowler_id      integer NOT NULL REFERENCES players (player_id),
    non_striker_id integer NOT NULL REFERENCES players (player_id),
    runs_batter    smallint NOT NULL,
    runs_extras    smallint NOT NULL,
    runs_total     smallint NOT NULL,
    wides          smallint NOT NULL DEFAULT 0,
    noballs        smallint NOT NULL DEFAULT 0,
    byes           smallint NOT NULL DEFAULT 0,
    legbyes        smallint NOT NULL DEFAULT 0,
    penalty        smallint NOT NULL DEFAULT 0,
    is_legal       boolean NOT NULL,
    is_four        boolean NOT NULL,
    is_six         boolean NOT NULL,
    is_wicket      boolean NOT NULL,
    has_review     boolean NOT NULL,
    UNIQUE (innings_id, over_no, ball_seq),
    CHECK (runs_total = runs_batter + runs_extras),
    CHECK (runs_extras = wides + noballs + byes + legbyes + penalty)
);

CREATE TABLE wickets (
    delivery_id           bigint NOT NULL REFERENCES deliveries (delivery_id),
    wicket_no             smallint NOT NULL,         -- 2 only when two players are out on one ball
    player_out_id         integer NOT NULL REFERENCES players (player_id),
    kind                  text NOT NULL,
    bowler_credited       boolean NOT NULL,
    fielder_id            integer REFERENCES players (player_id),
    fielder2_id           integer REFERENCES players (player_id),
    fielder_is_substitute boolean,
    PRIMARY KEY (delivery_id, wicket_no)
);

-- 1:1 with deliveries (design decision D2). 'measured' rows come from ESPNcricinfo via cricreadR;
-- 'from_text' rows will come from the commentary extractor (model_version_id then points to model_versions).
CREATE TABLE ball_locations (
    delivery_id      bigint PRIMARY KEY REFERENCES deliveries (delivery_id),
    source           text NOT NULL CHECK (source IN ('measured', 'from_text')),
    pitch_line       text,
    pitch_length     text,
    shot_type        text,
    shot_control     smallint,
    wagon_x          smallint,
    wagon_y          smallint,
    wagon_zone       smallint CHECK (wagon_zone BETWEEN 0 AND 8),
    confidence       real NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    model_version_id smallint,                       -- FK to model_versions (app schema)
    source_ball_id   bigint
);

CREATE TABLE commentary (
    delivery_id bigint PRIMARY KEY REFERENCES deliveries (delivery_id),
    title       text,                                -- 'Bumrah to Kohli'
    body        text NOT NULL,
    source      text NOT NULL
);

-- Indexes for the foreign keys that Ask and the pages filter on most.
CREATE INDEX ix_deliveries_batter      ON deliveries (batter_id);
CREATE INDEX ix_deliveries_bowler      ON deliveries (bowler_id);
CREATE INDEX ix_deliveries_match       ON deliveries (match_id);
CREATE INDEX ix_deliveries_comp_season ON deliveries (competition_id, season);
CREATE INDEX ix_deliveries_venue       ON deliveries (venue_id);
CREATE INDEX ix_matches_comp_season    ON matches (competition_id, season);
CREATE INDEX ix_matches_date           ON matches (match_date);
CREATE INDEX ix_match_players_player   ON match_players (player_id);
CREATE INDEX ix_wickets_player_out     ON wickets (player_out_id);
CREATE INDEX ix_players_name_trgm      ON players USING gin (full_name gin_trgm_ops);

-- =====================================================================================
-- App tables for Phase 1 (5). Guests have no account; users and admins sign in.
-- =====================================================================================

CREATE TABLE users (
    user_id       integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email         text NOT NULL UNIQUE,
    password_hash text NOT NULL,                    -- argon2id; never the password
    role          text NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
    created_at    timestamptz NOT NULL DEFAULT now(),
    last_login_at timestamptz
);

CREATE TABLE question_texts (
    question_text_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    body             text NOT NULL,
    body_hash        text NOT NULL UNIQUE,          -- sha256 of the normalized text: one row per distinct question
    first_asked_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE query_log (
    query_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    question_text_id integer NOT NULL REFERENCES question_texts (question_text_id),
    visitor_hash     text NOT NULL,                 -- salted hash of the browser session; no personal data
    user_id          integer REFERENCES users (user_id),  -- empty for a guest
    route            text NOT NULL CHECK (route IN ('saved', 'template', 'model')),  -- 'model' = a new question sent to the LLM
    mode             text NOT NULL DEFAULT 'stats' CHECK (mode IN ('stats')),
    sql_text         text,
    status           text NOT NULL CHECK (status IN ('ok', 'no_rows', 'failed', 'time_limit', 'refused')),
    error_text       text,
    rows_returned    integer,
    latency_ms       integer,
    flagged_wrong    boolean NOT NULL DEFAULT false,  -- someone pressed "Wrong answer? Tell us"
    review_status    text NOT NULL DEFAULT 'open' CHECK (review_status IN ('open', 'fixed', 'dismissed')),
    reviewed_by      integer REFERENCES users (user_id),
    created_at       timestamptz NOT NULL DEFAULT now(),
    CHECK (route <> 'model' OR user_id IS NOT NULL)   -- guests cannot send new questions to the model
);

CREATE TABLE nl_sql_examples (
    example_id      integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    question        text NOT NULL,
    sql_text        text NOT NULL,
    source_query_id bigint REFERENCES query_log (query_id),   -- the guest question it came from, if any
    approved_by     integer NOT NULL REFERENCES users (user_id),
    approved_at     timestamptz NOT NULL DEFAULT now(),
    is_active       boolean NOT NULL DEFAULT true
);

CREATE TABLE pipeline_runs (
    run_id             integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    started_by         integer REFERENCES users (user_id),    -- empty for a scheduled run
    source             text NOT NULL,               -- 'cricsheet+cricreadr'
    started_at         timestamptz NOT NULL DEFAULT now(),
    finished_at        timestamptz,
    matches_added      integer,
    deliveries_added   integer,
    checks_passed      smallint,
    checks_total       smallint,
    status             text NOT NULL CHECK (status IN ('running', 'pass', 'fail')),
    log_text           text
);

CREATE INDEX ix_query_log_review ON query_log (review_status, created_at) WHERE status <> 'ok' OR flagged_wrong;
CREATE INDEX ix_query_log_question ON query_log (question_text_id);
CREATE INDEX ix_query_log_quota ON query_log (user_id, created_at) WHERE route = 'model';  -- 10 new questions a day per user

-- =====================================================================================
-- Roles. The app connects as crease_app; Ask runs its SQL as ask_reader; the ETL as crease_loader.
-- =====================================================================================
DO $$ BEGIN
  CREATE ROLE ask_reader NOLOGIN;  CREATE ROLE crease_app NOLOGIN;  CREATE ROLE crease_loader NOLOGIN;
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- ask_reader: SELECT on the 13 cricket tables only, short time limit
GRANT SELECT ON competitions, teams, venues, venue_aliases, bowling_styles, players, matches, match_players,
                innings, deliveries, wickets, ball_locations, commentary TO ask_reader;
ALTER ROLE ask_reader SET statement_timeout = '5s';
ALTER ROLE ask_reader SET default_transaction_read_only = on;

-- crease_app: reads cricket data, logs guest questions, admin work (review, approve)
GRANT ask_reader TO crease_app;
GRANT SELECT, INSERT, UPDATE ON query_log, question_texts TO crease_app;
GRANT SELECT, INSERT, UPDATE ON nl_sql_examples TO crease_app;
GRANT SELECT, INSERT, UPDATE (last_login_at) ON users TO crease_app;
GRANT SELECT ON pipeline_runs TO crease_app;

-- crease_loader: the data load writes the cricket tables and its own run log
GRANT SELECT, INSERT, UPDATE, DELETE ON competitions, teams, venues, venue_aliases, bowling_styles, players, matches,
      match_players, innings, deliveries, wickets, ball_locations, commentary TO crease_loader;
GRANT SELECT, INSERT, UPDATE ON pipeline_runs TO crease_loader;
