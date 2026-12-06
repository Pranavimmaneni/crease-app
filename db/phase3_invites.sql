-- Crease · invite codes (plan v3 W-24 and W-24b, decision 14: single-use, named, revocable codes to 18 Dec 2026).
-- Run as the owner with db/migrate.py (it runs phase3_app.sql, then this file, in one transaction).
-- Every step can run again. It adds one table, one index and grants. It deletes no rows.
-- The code itself is never stored: only the SHA-256 of the normalized code (api/app/accounts.py, by P).
-- An admin sees the code once, when it is made. One open code per person (name).

CREATE TABLE IF NOT EXISTS invite_codes (
    invite_id   integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code_hash   text NOT NULL UNIQUE,          -- sha256 of the normalized code; never the code
    name        text NOT NULL,                 -- the person the code is for
    created_by  integer REFERENCES users (user_id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    used_by     integer REFERENCES users (user_id),
    used_at     timestamptz,
    revoked_at  timestamptz,
    revoked_by  integer REFERENCES users (user_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_invite_codes_open_name ON invite_codes (lower(name)) WHERE revoked_at IS NULL;

-- The API (crease_app) makes, lists, uses and revokes codes. It never deletes one.
GRANT SELECT, INSERT, UPDATE ON invite_codes TO crease_app;
