-- Crease · Phase 3 app tables (PRD v2 sections 3, 4.5 and 4.7). Run once as the owner (DATABASE_URL_ADMIN):
--   python db/migrate.py            (shows what it will do)
--   python db/migrate.py --execute  (runs this file in one transaction)
-- Every step can run again: it adds tables, columns and wider checks, and it deletes no rows.

-- 1. Four user types: Guest (no row), User, Analyst, Admin.
ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check;
ALTER TABLE users ADD CONSTRAINT users_role_check CHECK (role IN ('user', 'analyst', 'admin'));
GRANT UPDATE (role) ON users TO crease_app;  -- an admin upgrades a user to analyst

-- 2. Modes. The guest check is dropped; since 26 Nov 2026 the API keeps guests off the model in code.
ALTER TABLE query_log DROP CONSTRAINT IF EXISTS query_log_mode_check;
ALTER TABLE query_log ADD CONSTRAINT query_log_mode_check
    CHECK (mode IN ('stats', 'text', 'rules', 'conditions', 'auction', 'game_plan', 'fixtures', 'mixed'));
ALTER TABLE query_log DROP CONSTRAINT IF EXISTS query_log_check;  -- was: route 'model' needs a user
CREATE INDEX IF NOT EXISTS ix_query_log_visitor_quota ON query_log (visitor_hash, created_at) WHERE route = 'model';

-- 3. Agent calls and eval results (sql/schema.sql, Phase 3 additions).
CREATE TABLE IF NOT EXISTS app_agent_runs (
    run_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    query_id          bigint REFERENCES query_log (query_id),
    agent             text NOT NULL,
    model             text NOT NULL,
    effort            text,
    input_tokens      integer,
    output_tokens     integer,
    cache_read_tokens integer,
    cost_usd          numeric(8,5),
    tool_calls        jsonb,
    stop_reason       text,
    latency_ms        integer,
    created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_agent_runs_day ON app_agent_runs (created_at);

CREATE TABLE IF NOT EXISTS app_eval_results (
    eval_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    suite     text NOT NULL,
    case_id   text NOT NULL,
    model     text,
    passed    boolean NOT NULL,
    detail    jsonb,
    run_at    timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT ON app_agent_runs, app_eval_results TO crease_app;

-- 4. Settings an admin can change with no redeploy: quotas and the daily spend cap.
CREATE TABLE IF NOT EXISTS app_settings (
    key        text PRIMARY KEY,
    value      jsonb NOT NULL,
    updated_by integer REFERENCES users (user_id),
    updated_at timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE ON app_settings TO crease_app;

-- 5. Mock IPL 2027 auction. Pool versions (admin upload), team plans (reviewed by a teammate), saved runs.
CREATE TABLE IF NOT EXISTS auction_pools (
    pool_version integer PRIMARY KEY,
    label        text NOT NULL,
    source       text NOT NULL,                 -- 'derived' (built from the warehouse) or 'upload'
    players      jsonb NOT NULL,                -- the pool as served to the browser (no private text)
    model_card   jsonb,                         -- price model test numbers for this pool
    is_active    boolean NOT NULL DEFAULT false,
    created_by   integer REFERENCES users (user_id),
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_auction_pools_active ON auction_pools (is_active) WHERE is_active;

CREATE TABLE IF NOT EXISTS auction_team_plans (
    pool_version integer NOT NULL REFERENCES auction_pools (pool_version),
    team         text NOT NULL,
    plan         jsonb NOT NULL,
    source       text NOT NULL CHECK (source IN ('rules', 'model', 'manual')),
    generated_at timestamptz NOT NULL DEFAULT now(),
    reviewed_by  integer REFERENCES users (user_id),
    reviewed_at  timestamptz,
    PRIMARY KEY (pool_version, team)
);

CREATE TABLE IF NOT EXISTS auction_runs (
    run_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id      integer NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    pool_version integer NOT NULL,
    team         text NOT NULL,
    seed         bigint NOT NULL,
    summary      jsonb NOT NULL,                -- squads, spend, sold and unsold counts; no private text
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_auction_runs_user ON auction_runs (user_id, created_at);

GRANT SELECT, INSERT, UPDATE ON auction_pools, auction_team_plans TO crease_app;
GRANT SELECT, INSERT, DELETE ON auction_runs TO crease_app;

-- 6. Plan chat (plan v4 X-5; same text as app/auction/plan_chat.py TABLES_SQL). One row for each version of a user's AI auction plan, and one for each chat turn.
CREATE TABLE IF NOT EXISTS auction_plan_versions (
    plan_id      text NOT NULL,
    version      integer NOT NULL,
    parent       integer,
    user_id      integer NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    team         text NOT NULL,
    pool_version integer NOT NULL,
    source       text NOT NULL CHECK (source IN ('assistant', 'chat')),
    plan         jsonb NOT NULL,                -- the plan as the page and the engine read it
    checks       jsonb NOT NULL,                -- the checks result: clean, problems, dropped picks
    created_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (plan_id, version)
);
CREATE INDEX IF NOT EXISTS ix_auction_plan_versions_user ON auction_plan_versions (user_id, created_at);

CREATE TABLE IF NOT EXISTS auction_plan_chat (
    plan_id    text NOT NULL,
    turn       integer NOT NULL,
    user_id    integer NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    message    text NOT NULL,
    status     text NOT NULL,                   -- running, answer, change, refused, failed
    version    integer,                         -- the version a change made
    cached     boolean NOT NULL DEFAULT false,
    cost_usd   numeric(8,5),
    result     jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (plan_id, turn)
);
CREATE INDEX IF NOT EXISTS ix_auction_plan_chat_user ON auction_plan_chat (user_id, created_at);

GRANT SELECT, INSERT, DELETE ON auction_plan_versions TO crease_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON auction_plan_chat TO crease_app;
