-- Crease · login roles and grants (docs/PRD.md, "Schema additions" item 5).
-- Run as the owner after db/schema.sql and db/schema_additions.sql.
-- schema.sql already makes the group roles ask_reader, crease_app and crease_loader.
-- Passwords are never in this file. db/load.py sets them from .env.

-- The API connects as crease_api. Ask runs model SQL as crease_ask.
DO $$ BEGIN CREATE ROLE crease_api LOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE ROLE crease_ask LOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
GRANT crease_app TO crease_api;
GRANT ask_reader TO crease_ask;

-- Role settings are not inherited from ask_reader, so set them on crease_ask itself.
ALTER ROLE crease_ask SET statement_timeout = '5s';
ALTER ROLE crease_ask SET default_transaction_read_only = on;

-- Grants on the tables from schema_additions.sql.
-- bowling_groups is cricket reference data, so Ask may read it. (The views are granted in views.sql.)
GRANT SELECT ON bowling_groups TO ask_reader;
GRANT SELECT ON player_aliases TO crease_app;
GRANT SELECT, INSERT, UPDATE ON ask_cache TO crease_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON sessions TO crease_app;
-- An admin can reset a password (PRD F8). schema.sql only lets the app update last_login_at.
GRANT UPDATE (password_hash) ON users TO crease_app;
