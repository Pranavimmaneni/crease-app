-- Crease · Phase 1 schema additions (approved in docs/PRD.md, "Schema additions").
-- Run after db/schema.sql, as the owner role.

-- 1. Player nicknames for search ("SKY", "King Kohli"). Filled in M2.
CREATE TABLE player_aliases (
    alias     text PRIMARY KEY,
    player_id integer NOT NULL REFERENCES players (player_id)
);
CREATE INDEX ix_player_aliases_trgm ON player_aliases USING gin (alias gin_trgm_ops);

-- 2. Saved answers. Ask looks here first, so a repeat question costs nothing.
CREATE TABLE ask_cache (
    body_hash       text PRIMARY KEY,                -- sha256 of the normalized question (as in question_texts)
    sql_text        text NOT NULL,
    answer_template text,
    result_shape    jsonb,                           -- column names and big-number column; never data rows
    source          text NOT NULL CHECK (source IN ('model', 'template', 'admin')),
    hits            integer NOT NULL DEFAULT 0,
    created_at      timestamptz NOT NULL DEFAULT now()
);

-- 3. Server-side sessions. 30-day expiry; the row is deleted on sign-out.
CREATE TABLE sessions (
    token_hash text PRIMARY KEY,                     -- sha256 of the cookie token; never the token
    user_id    integer NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL DEFAULT now() + interval '30 days'
);
CREATE INDEX ix_sessions_user ON sessions (user_id);

-- 4. Trigram indexes for search (players.full_name already has one in schema.sql).
CREATE INDEX ix_players_scorecard_trgm ON players USING gin (scorecard_name gin_trgm_ops);
CREATE INDEX ix_players_unique_trgm    ON players USING gin (unique_name gin_trgm_ops);
CREATE INDEX ix_teams_name_trgm        ON teams USING gin (name gin_trgm_ops);
CREATE INDEX ix_venue_aliases_trgm     ON venue_aliases USING gin (alias gin_trgm_ops);

-- 5. Bowling groups (required by CLAUDE.md, "Bowling groups").
-- Maps each of the 28 bowling_styles to one group by its primary (first) style.
-- A player with no style_id is in the 'Unknown' group; the views add that bucket.
CREATE TABLE bowling_groups (
    style_id      smallint PRIMARY KEY REFERENCES bowling_styles (style_id),
    bowling_group text NOT NULL CHECK (bowling_group IN ('Right-arm pace', 'Left-arm pace', 'Off-spin', 'Leg-spin',
                                                         'Left-arm orthodox', 'Left-arm wrist-spin'))
);
-- The 28 rows are seeded at the top of db/views.sql, after the data load (they need bowling_styles).
